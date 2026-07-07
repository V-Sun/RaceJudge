"""Checkpoint allocator: the RaceJudge decision engine.

Every ``RJ_CHECKPOINT_EVERY`` steps it gathers per-racer signals from the
behavior graph, gets a keep/throttle/cut verdict from one of three backends
behind a single interface, applies cuts to the RaceState, writes an Allocation
node for every decision, and yields a snapshot. ``checkpoint_loop`` is a generator.

Verdict backends (RJ_JUDGE_BACKEND):
  rocketride  POST the bundle to the RocketRide verdict service
  local_llm   ask a local vLLM OpenAI-compatible model to judge the signals
  rule        the built-in decide_locally rule
``decide_locally`` is also the automatic fallback whenever a remote backend is
unreachable or returns unparseable output, so a run never breaks.
"""

from __future__ import annotations

import json
import re
import sys

import httpx

from . import signals

# a racer is "flagged" (eligible to be cut by the rule) when it trips a flag
FLAG_THRASH = 3
FLAG_OFF_TASK = 2


# --- backend 1: the built-in rule (also the universal fallback) ---------------

def _progress_per_dollar(b: dict) -> float:
    return b["progress"] / max(b["spent_usd"], 0.001)


def decide_locally(bundle: list[dict]) -> dict:
    """Cut the lowest progress-per-dollar racer ONLY if it also trips a flag
    (thrash >= 3 OR off_task_files >= 2); otherwise keep all. Ties break toward
    the higher spend / more-flagged racer."""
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


# --- backend 2: RocketRide HTTP verdict service -------------------------------

def _decide_rocketride(bundle: list[dict], config) -> dict | None:
    uri = getattr(config.rocketride, "uri", "") or ""
    if not uri:
        return None
    try:
        headers = {"Authorization": config.rocketride.auth} if config.rocketride.auth else {}
        resp = httpx.post(uri, json={"agents": bundle}, headers=headers, timeout=5.0)
        resp.raise_for_status()
        return resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        print(f"[racejudge] RocketRide unreachable ({type(exc).__name__}); falling back to rule",
              file=sys.stderr)
        return None


# --- backend 3: local vLLM model as the allocator's judge ---------------------

_JUDGE_SYSTEM = (
    "You are a budget allocator supervising several competing coding agents that "
    "are ALL attempting the same coding task. Your job is to CUT agents that are "
    "thrashing or drifting off-task so their remaining budget is saved, while "
    "KEEPING agents that are making real progress toward the target files. Judge "
    "only from the signals provided."
)


def _judge_user_prompt(bundle: list[dict]) -> str:
    lines = ["Signals for each agent at this checkpoint:", ""]
    for b in bundle:
        lines += [
            f"- agent_id: {b['id']}",
            f"    progress: {round(b['progress'], 3)}            # fraction of the target files it has correctly edited (1.0 = all)",
            f"    thrash_count: {b['thrash']}          # repeated failing commands",
            f"    off_task_files: {b['off_task_files']}        # files touched outside the task scope",
            f"    spent_usd: {round(b['spent_usd'], 4)}",
            f"    cost_saved_if_cut_usd: {round(b['cost_saved_if_cut_usd'], 4)}   # budget saved if cut now",
            "",
        ]
    lines += [
        "Decide an action for EVERY agent. Rules:",
        "- 'Thrashing or drifting' means thrash_count >= 3 OR off_task_files >= 2. A single "
        "failed command or a single off-task file is normal exploration, NOT grounds to cut.",
        "- Cut an agent ONLY when it is BOTH behind on progress (progress < 1.0) AND thrashing "
        "or drifting by that threshold.",
        "- Early in a race EVERY agent may show progress 0.0 because none has finished editing "
        "yet; do NOT cut for low progress alone — the thrash/drift threshold must also be met.",
        "- NEVER cut an agent that is making progress, even if it is spending a lot.",
        "- Otherwise keep it (throttle only if genuinely uncertain).",
        "",
        "Return ONLY a JSON object, with no prose and no markdown fences:",
        '{"decisions":[{"id":"<agent_id>","action":"keep|throttle|cut",'
        '"evidence":"one sentence citing the specific signals"}]}',
    ]
    return "\n".join(lines)


def _extract_json(text: str) -> dict:
    """Robustly pull the JSON object out of a model reply: strip markdown fences
    and any leading/trailing prose, then parse the outermost {...}."""
    t = (text or "").strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", t, re.S)
    if fence:
        t = fence.group(1).strip()
    i, j = t.find("{"), t.rfind("}")
    if i != -1 and j > i:
        t = t[i:j + 1]
    return json.loads(t)


def _normalize_decisions(parsed: dict, bundle: list[dict]) -> list[dict] | None:
    """Coerce the model output into one decision per agent. Returns None if not a
    single decision maps to a known agent (treat as a parse failure -> fallback)."""
    ids = {b["id"] for b in bundle}
    by_id: dict[str, dict] = {}
    for d in (parsed.get("decisions") or []):
        did = d.get("id")
        if did not in ids:
            continue
        action = str(d.get("action", "keep")).lower().strip()
        if action not in ("keep", "throttle", "cut"):
            action = "keep"
        by_id[did] = {"id": did, "action": action, "evidence": str(d.get("evidence", "")).strip()}
    if not by_id:
        return None
    return [by_id.get(b["id"], {"id": b["id"], "action": "keep",
                                "evidence": "no verdict returned; kept by default"})
            for b in bundle]


def decide_with_llm(bundle: list[dict], config) -> dict | None:
    """POST the signal bundle to a local vLLM OpenAI-compatible /chat/completions
    endpoint and return {decisions:[...]}. Returns None on any failure (network,
    HTTP, unparseable JSON) so the caller falls back to decide_locally."""
    url = config.judge_llm_url.rstrip("/") + "/chat/completions"
    payload = {
        "model": config.judge_model or "default",
        "messages": [
            {"role": "system", "content": _JUDGE_SYSTEM},
            {"role": "user", "content": _judge_user_prompt(bundle)},
        ],
        "temperature": 0.2,
        "max_tokens": 4096,
    }
    try:
        resp = httpx.post(url, json=payload, timeout=180.0)
        resp.raise_for_status()
        content = resp.json()["choices"][0]["message"].get("content") or ""
        parsed = _extract_json(content)
        decisions = _normalize_decisions(parsed, bundle)
        if decisions is None:
            raise ValueError("no usable decisions in model output")
        return {"decisions": decisions}
    except (httpx.HTTPError, ValueError, KeyError, json.JSONDecodeError) as exc:
        print(f"[racejudge] LLM judge failed ({type(exc).__name__}: {exc}); "
              f"falling back to rule for this checkpoint", file=sys.stderr)
        return None


# --- one interface over the three backends -----------------------------------

def get_verdict(bundle: list[dict], config) -> tuple[dict, str]:
    """Route to the configured judge backend; fall back to the local rule if a
    remote backend is unavailable. Returns (verdict, source)."""
    backend = (config.judge_backend or "rocketride").lower()
    if backend == "rule":
        return decide_locally(bundle), "rule"
    if backend == "local_llm":
        v = decide_with_llm(bundle, config)
        return (v, "local_llm") if v is not None else (decide_locally(bundle), "local_llm->rule")
    # default: rocketride
    v = _decide_rocketride(bundle, config)
    if v is not None:
        return v, "rocketride"
    return decide_locally(bundle), ("rocketride->rule" if getattr(config.rocketride, "uri", "") else "rule")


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

def _gather(graph, racer, checkpoint) -> dict:
    """All checkpoint signals for one racer, filtered to step <= checkpoint."""
    thrash = signals.thrash_count(graph, racer.name, checkpoint)["thrash_count"]
    off_task = signals.off_task_files(graph, racer.name, checkpoint)["count"]
    tokens = signals.spend_so_far(graph, racer.name, checkpoint)["tokens"]
    prog = signals.progress(graph, racer.name, checkpoint)["progress"]
    frac = (tokens / racer.total_tokens) if racer.total_tokens else 0.0
    spent_usd = racer.total_cost_usd * frac
    return {
        "id": racer.id, "spent_usd": spent_usd, "progress": prog,
        "thrash": thrash, "off_task_files": off_task,
        "cost_saved_if_cut_usd": max(racer.total_cost_usd - spent_usd, 0.0),
    }


def checkpoint_loop(race_state):
    """Generator. Advance the race checkpoint by checkpoint, yielding a snapshot
    (per-agent signals + the verdict). Requires race_state.graph and .config set."""
    graph, config = race_state.graph, race_state.config
    every = config.checkpoint_every
    last_step = max((r.total_steps for r in race_state.racers), default=0)

    cp = every
    while cp <= last_step + every:
        funded = [r for r in race_state.funded() if r.status != "cut"]
        if len(funded) <= 1:
            break

        # (a) gather signals (includes cost_saved_if_cut_usd)
        bundles = {r.id: _gather(graph, r, cp) for r in funded}
        for r in funded:
            b = bundles[r.id]
            r.spent_usd, r.progress = b["spent_usd"], b["progress"]

        # (b) verdict via the configured backend (rocketride | local_llm | rule)
        verdict, source = get_verdict(list(bundles.values()), config)

        # (c)+(d) apply and persist every decision
        dec_by_id: dict[str, dict] = {}
        for dec in verdict["decisions"]:
            rid = dec["id"]
            if rid not in bundles:
                continue
            racer = next(r for r in race_state.racers if r.id == rid)
            action = dec["action"]
            evidence = dec.get("evidence")
            cost_saved = 0.0
            if action == "cut":
                racer.status = "cut"
                cost_saved = bundles[rid]["cost_saved_if_cut_usd"]
                racer.cost_saved_usd = cost_saved
            elif action == "throttle":
                racer.status = "throttled"
            _write_allocation(graph, race_state.race_id, rid, cp, action, evidence, cost_saved)
            dec_by_id[rid] = {"action": action, "evidence": evidence,
                              "cost_saved_usd": round(cost_saved, 4)}

        race_state.checkpoint.index = cp

        # (e) yield a rich snapshot: each agent's signals + its verdict
        agents_snap = []
        for r in race_state.racers:
            entry = {"id": r.id, "status": r.status}
            if r.id in bundles:
                b = bundles[r.id]
                entry["signals"] = {
                    "progress": round(b["progress"], 3),
                    "thrash": b["thrash"],
                    "off_task_files": b["off_task_files"],
                    "spent_usd": round(b["spent_usd"], 4),
                    "cost_saved_if_cut_usd": round(b["cost_saved_if_cut_usd"], 4),
                }
                entry["decision"] = dec_by_id.get(r.id)
            agents_snap.append(entry)
        yield {"checkpoint": cp, "verdict_source": source, "agents": agents_snap}
        cp += every
