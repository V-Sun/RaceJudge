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

# cut bars — used for both in-flight waste and post-completion waste
FLAG_THRASH = 3
FLAG_OFF_TASK = 2
HIGH_PROGRESS = 0.9  # the "done" bar; progress alone does not grant immunity


# --- backend 1: the built-in rule (also the universal fallback) ---------------

def _progress_per_dollar(b: dict) -> float:
    return b["progress"] / max(b["spent_usd"], 0.001)


def _protected(b: dict) -> bool:
    """Progress does NOT grant absolute immunity: an agent is protected only if it
    is done (progress >= 0.9) AND is not still wasting after completion."""
    return (b["progress"] >= HIGH_PROGRESS
            and b.get("post_thrash", 0) < FLAG_THRASH
            and b.get("post_off_task", 0) < FLAG_OFF_TASK)


def _wasteful(b: dict) -> bool:
    """Trips a cut bar either in flight (behind + thrash/drift) or AFTER completion
    (done but still thrashing/drifting)."""
    return (b["thrash"] >= FLAG_THRASH or b["off_task_files"] >= FLAG_OFF_TASK
            or b.get("post_thrash", 0) >= FLAG_THRASH or b.get("post_off_task", 0) >= FLAG_OFF_TASK)


def decide_locally(bundle: list[dict], policy: str = "new") -> dict:
    """Cut the worst racer among those that are wasteful AND not protected;
    otherwise keep all. Cuts at most one racer per checkpoint (lowest
    progress-per-dollar, ties broken toward higher spend / more waste).

    policy="new": bounded immunity — a done agent (progress >= 0.9) that keeps
      thrashing/drifting (post_thrash >= 3 or post_off_task >= 2) is NOT protected.
    policy="old": absolute immunity — any agent at progress >= 0.9 (binary: gold
      written) is never cut, regardless of ongoing waste (the pre-fix behavior)."""
    if not bundle:
        return {"decisions": []}
    if policy == "old":
        cuttable = [b for b in bundle
                    if (b["thrash"] >= FLAG_THRASH or b["off_task_files"] >= FLAG_OFF_TASK)
                    and b["progress"] < HIGH_PROGRESS]
    else:
        cuttable = [b for b in bundle if _wasteful(b) and not _protected(b)]
    target = None
    if cuttable:
        target = sorted(
            cuttable,
            key=lambda b: (_progress_per_dollar(b), -b["spent_usd"],
                           -(b["thrash"] + b["off_task_files"]
                             + b.get("post_thrash", 0) + b.get("post_off_task", 0))),
        )[0]
    decisions = []
    for b in bundle:
        cut = target is not None and b["id"] == target["id"]
        if cut and b["progress"] >= HIGH_PROGRESS:
            rule = (f"done (progress {b['progress']:.2f}>=0.9) but still wasting after "
                    f"completion (post_thrash={b.get('post_thrash', 0)}, "
                    f"post_off_task={b.get('post_off_task', 0)})")
        elif cut:
            rule = (f"behind (progress {b['progress']:.2f}<0.9) and wasteful "
                    f"(thrash={b['thrash']}, off_task={b['off_task_files']})")
        elif _protected(b):
            rule = "protected (done and not wasting post-completion)"
        else:
            rule = "kept (not wasteful)"
        decisions.append({
            "id": b["id"],
            "action": "cut" if cut else "keep",
            "evidence": {
                "rule": rule,
                "progress": round(b["progress"], 3),
                "thrash": b["thrash"], "off_task_files": b["off_task_files"],
                "post_thrash": b.get("post_thrash", 0), "post_off_task": b.get("post_off_task", 0),
                "spent_usd": round(b["spent_usd"], 4),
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
    "KEEPING agents that are making real progress toward the target files. "
    "Finishing the edit does NOT grant permanent immunity: an agent that has "
    "reached high progress (>= 0.9) but keeps thrashing (post_completion_thrash "
    ">= 3) or drifting (post_completion_off_task >= 2) afterward has lost its way "
    "and should be throttled or cut — a finished agent should submit, not keep "
    "burning budget. Judge only from the signals provided."
)


def _judge_user_prompt(bundle: list[dict]) -> str:
    lines = ["Signals for each agent at this checkpoint:", ""]
    for b in bundle:
        lines += [
            f"- agent_id: {b['id']}",
            f"    progress: {round(b['progress'], 3)}            # 0..1, how much of the target files it has correctly edited AND settled (1.0 = done)",
            f"    thrash_count: {b['thrash']}          # repeated failing commands",
            f"    off_task_files: {b['off_task_files']}        # files touched outside the task scope",
            f"    post_completion_thrash: {b.get('post_thrash', 0)}    # repeated failing commands AFTER it finished the edit",
            f"    post_completion_off_task: {b.get('post_off_task', 0)}  # off-scope files touched AFTER it finished the edit",
            f"    spent_usd: {round(b['spent_usd'], 4)}",
            f"    cost_saved_if_cut_usd: {round(b['cost_saved_if_cut_usd'], 4)}   # budget saved if cut now",
            "",
        ]
    lines += [
        "Decide an action for EVERY agent. Rules:",
        "- 'Thrashing or drifting' means the count is >= 3 for thrash or >= 2 for off_task. A "
        "single failed command or a single off-task file is normal exploration, NOT grounds to cut.",
        "- BEHIND agent: if progress < 0.9 AND (thrash_count >= 3 OR off_task_files >= 2), cut it.",
        "- Early in a race EVERY agent may show progress 0.0 because none has finished editing "
        "yet; do NOT cut for low progress alone — the thrash/drift threshold must also be met.",
        "- An agent is PROTECTED only if progress >= 0.9 AND post_completion_thrash < 3 AND "
        "post_completion_off_task < 2. Progress alone is NOT immunity.",
        "- DONE-BUT-WASTING agent: if progress >= 0.9 BUT post_completion_thrash >= 3 OR "
        "post_completion_off_task >= 2, it has lost immunity — CUT or throttle it; a finished "
        "agent should submit, not keep burning budget.",
        "- Otherwise keep it.",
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
    policy = getattr(config, "policy", "new")
    if backend == "rule":
        return decide_locally(bundle, policy), "rule"
    if backend == "local_llm":
        v = decide_with_llm(bundle, config)
        return (v, "local_llm") if v is not None else (decide_locally(bundle, policy), "local_llm->rule")
    # default: rocketride
    v = _decide_rocketride(bundle, config)
    if v is not None:
        return v, "rocketride"
    return decide_locally(bundle, policy), ("rocketride->rule" if getattr(config.rocketride, "uri", "") else "rule")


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

def _gather(graph, racer, checkpoint, config) -> dict:
    """All checkpoint signals for one racer, filtered to step <= checkpoint.
    Under policy="old" progress is binary and post-completion waste is ignored."""
    budget = config.budget_usd
    thrash = signals.thrash_count(graph, racer.name, checkpoint)["thrash_count"]
    off_task = signals.off_task_files(graph, racer.name, checkpoint)["count"]
    tokens = signals.spend_so_far(graph, racer.name, checkpoint)["tokens"]
    pinfo = signals.progress(graph, racer.name, checkpoint)
    if getattr(config, "policy", "new") == "old":
        prog = 1.0 if pinfo["gold_written"] > 0 else 0.0   # binary progress
        post_thrash = post_off = 0                          # old policy ignores it
    else:
        prog = pinfo["progress"]
        pcw = signals.post_completion_waste(graph, racer.name, checkpoint)
        post_thrash, post_off = pcw["post_thrash"], pcw["post_off_task"]
    if racer.total_tokens > 0 and racer.total_cost_usd > 0:
        # full recorded trace known: report the provable remaining-trace spend
        spent_usd = racer.total_cost_usd * (tokens / racer.total_tokens)
        cost_saved = max(racer.total_cost_usd - spent_usd, 0.0)
    else:
        # trace total unavailable (e.g. a live race): fall back to budget - spent
        spent_usd = 0.0
        cost_saved = max(budget - spent_usd, 0.0)
    return {
        "id": racer.id, "spent_usd": spent_usd, "progress": prog,
        "thrash": thrash, "off_task_files": off_task,
        "post_thrash": post_thrash, "post_off_task": post_off,
        "completed": pinfo["gold_total"] > 0 and pinfo["gold_written"] >= pinfo["gold_total"],
        "cost_saved_if_cut_usd": cost_saved,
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
        bundles = {r.id: _gather(graph, r, cp, config) for r in funded}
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
                    "post_thrash": b["post_thrash"],
                    "post_off_task": b["post_off_task"],
                    "spent_usd": round(b["spent_usd"], 4),
                    "cost_saved_if_cut_usd": round(b["cost_saved_if_cut_usd"], 4),
                }
                entry["decision"] = dec_by_id.get(r.id)
            agents_snap.append(entry)
        yield {"checkpoint": cp, "verdict_source": source, "agents": agents_snap}
        cp += every
