"""Checkpoint allocator: the RaceJudge decision engine.

Every ``RJ_CHECKPOINT_EVERY`` steps it gathers per-racer signals from the
behavior graph, gets a keep/throttle/cut verdict (RocketRide endpoint, with an
identical local rule as fallback so the demo never hard-depends on the network),
applies cuts to the RaceState, writes an Allocation node for every decision, and
yields a snapshot. ``checkpoint_loop`` is a generator.
"""

from __future__ import annotations

import json

import httpx

from . import signals

# a racer is "flagged" (eligible to be cut) when it trips either behavior flag
FLAG_THRASH = 3
FLAG_OFF_TASK = 2


# --- verdict: one interface, two backends ------------------------------------

def _progress_per_dollar(b: dict) -> float:
    return b["progress"] / max(b["spent_usd"], 0.001)


def decide_locally(bundle: list[dict]) -> dict:
    """Cut the lowest progress-per-dollar racer ONLY if it also trips a flag
    (thrash >= 3 OR off_task_files >= 2); otherwise keep all. Ties in
    progress-per-dollar break toward the higher spend / more-flagged racer."""
    if not bundle:
        return {"decisions": []}
    worst = sorted(
        bundle,
        key=lambda b: (_progress_per_dollar(b), -b["spent_usd"],
                       -(b["thrash"] + b["off_task_files"])),
    )[0]
    flagged = worst["thrash"] >= FLAG_THRASH or worst["off_task_files"] >= FLAG_OFF_TASK
    decisions = []
    for b in bundle:
        cut = b["id"] == worst["id"] and flagged
        decisions.append({
            "id": b["id"],
            "action": "cut" if cut else "keep",
            "evidence": {
                "rule": "lowest progress-per-dollar and flagged" if cut else "kept",
                "progress_per_dollar": round(_progress_per_dollar(b), 4),
                "progress": round(b["progress"], 3),
                "spent_usd": round(b["spent_usd"], 4),
                "thrash": b["thrash"],
                "off_task_files": b["off_task_files"],
            },
        })
    return {"decisions": decisions}


def get_verdict(bundle: list[dict], config) -> tuple[dict, str]:
    """POST the bundle to the RocketRide endpoint; fall back to the identical
    local rule if it is unconfigured or unreachable. Returns (verdict, source)."""
    uri = getattr(config.rocketride, "uri", "") or ""
    if uri:
        try:
            headers = {"Authorization": config.rocketride.auth} if config.rocketride.auth else {}
            resp = httpx.post(uri, json={"agents": bundle}, headers=headers, timeout=5.0)
            resp.raise_for_status()
            return resp.json(), "rocketride"
        except (httpx.HTTPError, ValueError):
            pass  # degrade to local; the demo must not depend on the network
    return decide_locally(bundle), "local"


# --- graph write -------------------------------------------------------------

def _write_allocation(graph, race_id, agent_id, checkpoint, action, evidence, cost_saved):
    graph.run(
        """
        MATCH (race:Race {race_id: $race_id})
        MATCH (race)-[:HAS_RACER]->(a:Agent {racer_id: $agent_id})
        MERGE (al:Allocation {key: $race_id + '::' + toString($cp) + '::' + $agent_id})
        SET al.checkpoint = $cp, al.action = $action, al.evidence = $evidence,
            al.cost_saved_usd = $cost_saved
        MERGE (race)-[:DECIDED]->(al)
        MERGE (al)-[:FOR]->(a)
        MERGE (al)-[:AT_CHECKPOINT]->(:Checkpoint {key: $race_id + '::' + toString($cp)})
        """,
        race_id=race_id, agent_id=agent_id, cp=checkpoint, action=action,
        evidence=json.dumps(evidence), cost_saved=cost_saved,
    )


# --- the loop ----------------------------------------------------------------

def _gather(graph, racer, checkpoint):
    """All checkpoint signals for one racer, filtered to step <= checkpoint."""
    thrash = signals.thrash_count(graph, racer.name, checkpoint)["thrash_count"]
    off_task = signals.off_task_files(graph, racer.name, checkpoint)["count"]
    tokens = signals.spend_so_far(graph, racer.name, checkpoint)["tokens"]
    prog = signals.progress(graph, racer.name, checkpoint)["progress"]
    # tokens -> USD via this trace's own recorded cost; cost_saved = remaining spend
    frac = (tokens / racer.total_tokens) if racer.total_tokens else 0.0
    spent_usd = racer.total_cost_usd * frac
    cost_saved_if_cut = max(racer.total_cost_usd - spent_usd, 0.0)
    return {
        "id": racer.id, "spent_usd": spent_usd, "progress": prog,
        "thrash": thrash, "off_task_files": off_task,
        "_cost_saved_if_cut": cost_saved_if_cut,
    }


def checkpoint_loop(race_state):
    """Generator. Advance the race checkpoint by checkpoint, yielding a snapshot
    per checkpoint. Requires race_state.graph and race_state.config to be set."""
    graph, config = race_state.graph, race_state.config
    every = config.checkpoint_every
    last_step = max((r.total_steps for r in race_state.racers), default=0)

    cp = every
    while cp <= last_step + every:
        funded = [r for r in race_state.funded() if r.status != "cut"]
        if len(funded) <= 1:
            break  # a winner has emerged; nothing left to allocate

        # (a) gather signals
        bundles = {r.id: _gather(graph, r, cp) for r in funded}
        for r in funded:
            b = bundles[r.id]
            r.spent_usd, r.progress = b["spent_usd"], b["progress"]

        # (b) verdict (RocketRide -> local fallback)
        post_bundle = [{k: b[k] for k in ("id", "spent_usd", "progress", "thrash", "off_task_files")}
                       for b in bundles.values()]
        verdict, source = get_verdict(post_bundle, config)

        # (c)+(d) apply and persist every decision
        cp_decisions = []
        for dec in verdict["decisions"]:
            rid = dec["id"]
            racer = next(r for r in race_state.racers if r.id == rid)
            action = dec["action"]
            evidence = dict(dec.get("evidence") or {}, verdict_source=source)
            cost_saved = 0.0
            if action == "cut":
                racer.status = "cut"
                cost_saved = bundles[rid]["_cost_saved_if_cut"]
                racer.cost_saved_usd = cost_saved
            elif action == "throttle":
                racer.status = "throttled"
            _write_allocation(graph, race_state.race_id, rid, cp, action, evidence, cost_saved)
            cp_decisions.append({"id": rid, "action": action, "evidence": evidence,
                                 "cost_saved_usd": round(cost_saved, 4)})

        race_state.checkpoint.index = cp

        # (e) yield snapshot
        yield {
            "checkpoint": cp,
            "verdict_source": source,
            "racers": [{
                "id": r.id, "status": r.status,
                "spent_usd": round(r.spent_usd, 4),
                "progress": round(r.progress, 3),
                "cost_saved_usd": round(r.cost_saved_usd, 4),
            } for r in race_state.racers],
            "decisions": cp_decisions,
        }
        cp += every
