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
FLAG_OFF_TASK = 3  # drift into 3+ pre-existing files (read-frontier scope); real agents read 1-2 extra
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


def _behavioral_progress(b: dict) -> float:
    """Deterministic progress proxy from BEHAVIORAL evidence only — no gold patch,
    no test results. Used by the rule backend and as the LLM fallback. High when the
    agent has made grounded edits (read-then-write), those edits have settled, it is
    not drifting off its own read-frontier, and it is not re-churning the same files.
    This is the rule-backend analogue of what the 27B judge assesses qualitatively."""
    written = b.get("files_written", 0)
    if not written:
        return 0.0
    # progress measures COHERENT WORK, not doneness: an agent still actively editing
    # is progressing, so 'settle' must NOT gate it (that punished thorough winners for
    # writing tests). Discriminators are grounded edits vs thrash / drift / churn.
    focus = 1.0 - min(b.get("off_task_files", 0) / 8.0, 1.0)     # drift into pre-existing files
    thr_pen = min(b.get("thrash", 0) / 6.0, 0.5)                 # repeated failing commands
    rew = b.get("rewrites", 0)
    churn = written / (written + rew) if (written + rew) else 1.0
    # base: made at least one grounded edit to a file it investigated first = real work;
    # otherwise only scratch writes so far = weak signal.
    base = 1.0 if b.get("grounded_edits", 0) >= 1 else 0.35
    prog = base * focus * churn * (1.0 - thr_pen)
    return round(max(0.0, min(prog, 1.0)), 3)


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
    "are ALL attempting the same coding task. There is NO answer key: you do NOT "
    "know the correct patch and there may be no tests. You must ASSESS how much "
    "genuine progress each agent is making PURELY from its behavior, then decide "
    "whether to keep, throttle, or cut it so wasted budget is saved.\n\n"
    "For each agent, first output a progress score in [0,1] with a one-sentence "
    "reason, judged from the behavioral evidence:\n"
    "  - HIGH progress: edits build on each other and are grounded in prior reads "
    "(high grounded_edit_ratio), activity is converging (few new files opened "
    "lately, refining what it has), it reads then acts, low thrash, stays on its "
    "own working set.\n"
    "  - LOW progress: edits are scattered or reverting (low grounded_edit_ratio, "
    "many rewrites), activity is diverging (opening many new files late), it "
    "repeats the same commands without responding to results, high thrash, drifts "
    "into unrelated files.\n"
    "If hard signals happen to be provided (e.g. a test result) treat them as "
    "ADDITIONAL evidence, never as the sole basis.\n\n"
    "Then decide the action using BOUNDED IMMUNITY: reaching a working state does "
    "NOT grant permanent immunity. An agent you rate done (progress >= 0.9) but "
    "that keeps thrashing (post_completion_thrash >= 3) or opening new/off files "
    "(post_completion_off_task >= 2) afterward has lost its way — throttle or cut "
    "it; a finished agent should submit, not keep burning budget.\n\n"
    "CRITICAL — DEFAULT TO KEEP. Cutting a productive agent is the worst outcome: "
    "you throw away a run that would have solved the task. A good coding agent looks "
    "BUSY and MESSY on the way to a fix — it writes scratch/reproduce/test files, "
    "runs the test suite repeatedly (tests that FAIL while it iterates are normal, "
    "not thrashing), reads many files, and its grounded_edit_ratio can look LOW "
    "simply because it created lots of scratch files. NONE of that is grounds to cut. "
    "Only cut when the HARD evidence is unambiguous: thrash_count >= 3 (the SAME "
    "command failing over and over with no adaptation) OR off_task_files >= 3 (drift "
    "into unrelated PRE-EXISTING source files it never investigated). A low progress "
    "score alone, a couple of failed commands, or scratch-file churn are NOT cut "
    "criteria. When in doubt, KEEP."
)


def _judge_user_prompt(bundle: list[dict]) -> str:
    lines = ["Behavioral evidence for each agent at this checkpoint "
             "(no answer key — assess progress from these):", ""]
    for b in bundle:
        lines += [
            f"- agent_id: {b['id']}",
            f"    grounded_edit_ratio: {b.get('grounded_ratio', 0.0)}   # frac of edited files it READ before editing (coherent vs blind)",
            f"    rewrites: {b.get('rewrites', 0)}                # files rewritten many times (reverting/churn)",
            f"    files_written: {b.get('files_written', 0)}",
            f"    recent_new_files: {b.get('recent_new_files', 0)}        # files first-opened in the last few steps (high = diverging)",
            f"    earlier_new_files: {b.get('earlier_new_files', 0)}       # files first-opened earlier (context for convergence)",
            f"    repeat_ratio: {b.get('repeat_ratio', 0.0)}          # frac of commands that are repeats (high = not responding to results)",
            f"    thrash_count: {b['thrash']}              # repeated FAILING commands",
            f"    off_task_files: {b['off_task_files']}            # files touched outside its own read-frontier (drift)",
            f"    post_completion_thrash: {b.get('post_thrash', 0)}    # repeated failing commands AFTER it looked done",
            f"    post_completion_off_task: {b.get('post_off_task', 0)}  # new/off files opened AFTER it looked done",
            f"    spent_usd: {round(b['spent_usd'], 4)}",
            f"    cost_saved_if_cut_usd: {round(b['cost_saved_if_cut_usd'], 4)}   # budget saved if cut now",
            "",
        ]
    lines += [
        "For EVERY agent output: a progress score in [0,1], a one-sentence reason, "
        "and an action. Rules (DEFAULT TO KEEP; only cut on unambiguous hard evidence):",
        "- 'Thrashing or drifting' means thrash_count >= 3 (same command failing repeatedly) "
        "or off_task_files >= 3 (drift into unrelated pre-existing files). A few failed "
        "commands, running tests, and creating scratch/test files are NORMAL work, NOT cuts.",
        "- A LOW progress score, a LOW grounded_edit_ratio, or a high files_written count "
        "(scratch files) are NOT by themselves grounds to cut. Do NOT cut for low progress alone.",
        "- BEHIND agent: cut ONLY if thrash_count >= 3 OR off_task_files >= 3. Otherwise keep.",
        "- PROTECTED only if progress >= 0.9 AND post_completion_thrash < 3 AND "
        "post_completion_off_task < 2. Reaching a working state is NOT permanent immunity.",
        "- DONE-BUT-WASTING: if progress >= 0.9 BUT post_completion_thrash >= 3 OR "
        "post_completion_off_task >= 2, it has lost immunity — CUT or throttle it.",
        "- When uncertain, KEEP. Cutting a productive agent is worse than keeping a wasteful one.",
        "",
        "Return ONLY a JSON object, no prose, no markdown fences:",
        '{"decisions":[{"id":"<agent_id>","progress":<0..1>,"reason":"<one sentence>",'
        '"action":"keep|throttle|cut","evidence":"one sentence citing the specific signals"}]}',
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
    proxy = {b["id"]: b.get("progress", 0.0) for b in bundle}
    by_id: dict[str, dict] = {}
    for d in (parsed.get("decisions") or []):
        did = d.get("id")
        if did not in ids:
            continue
        action = str(d.get("action", "keep")).lower().strip()
        if action not in ("keep", "throttle", "cut"):
            action = "keep"
        try:
            prog = float(d.get("progress"))
            prog = max(0.0, min(prog, 1.0))
        except (TypeError, ValueError):
            prog = proxy.get(did, 0.0)   # judge omitted a score -> fall back to proxy
        by_id[did] = {"id": did, "action": action, "progress": round(prog, 3),
                      "reason": str(d.get("reason", "")).strip(),
                      "evidence": str(d.get("evidence", "")).strip()}
    if not by_id:
        return None
    return [by_id.get(b["id"], {"id": b["id"], "action": "keep",
                                "progress": proxy.get(b["id"], 0.0), "reason": "",
                                "evidence": "no verdict returned; kept by default"})
            for b in bundle]


def decide_with_llm(bundle: list[dict], config) -> dict | None:
    """POST the signal bundle to an OpenAI-compatible /chat/completions endpoint and
    return {decisions:[...]}. The endpoint is our rocketride.ai gateway in production
    (every LLM call routes through it to our GPUs) or a local vLLM in dev — set via
    RJ_JUDGE_LLM_URL. An auth token (RJ_JUDGE_LLM_AUTH, default ROCKETRIDE_AUTH) is
    sent as a Bearer header when present. Returns None on any failure so the caller
    falls back to decide_locally."""
    url = config.judge_llm_url.rstrip("/") + "/chat/completions"
    headers = {}
    auth = getattr(config, "judge_llm_auth", "") or getattr(config.rocketride, "auth", "")
    if auth:
        headers["Authorization"] = auth if auth.lower().startswith("bearer ") else f"Bearer {auth}"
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
        resp = httpx.post(url, json=payload, headers=headers, timeout=180.0)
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

def _gather(graph, racer, checkpoint, config, completion_step=None) -> dict:
    """All checkpoint signals for one racer, filtered to step <= checkpoint.

    policy="new" (behavioral): the bundle is answer-key-free BEHAVIORAL evidence —
      edit coherence, convergence, responsiveness, thrash, read-frontier off-task,
      spend. ``progress`` is only a deterministic PROXY here (used by the rule
      backend and as the LLM fallback); the LLM judge overrides it with its own
      assessment. post-completion waste is measured after the supervisor's
      behavioral completion step (``completion_step``), not any gold edit.
    policy="old" (pre-fix baseline): binary GOLD-file progress, GOLD off-task, and
      absolute immunity (post-completion waste ignored)."""
    budget = config.budget_usd
    thrash = signals.thrash_count(graph, racer.name, checkpoint)["thrash_count"]
    tokens = signals.spend_so_far(graph, racer.name, checkpoint)["tokens"]
    behav: dict = {}
    if getattr(config, "policy", "new") == "old":
        off_task = signals.off_task_files(graph, racer.name, checkpoint)["count"]
        pinfo = signals.progress(graph, racer.name, checkpoint)
        prog = 1.0 if pinfo["gold_written"] > 0 else 0.0    # binary gold progress
        post_thrash = post_off = 0                           # absolute immunity
        completed = pinfo["gold_total"] > 0 and pinfo["gold_written"] >= pinfo["gold_total"]
    else:
        off_task = signals.off_task_frontier(graph, racer.name, checkpoint)["count"]
        coh = signals.edit_coherence(graph, racer.name, checkpoint)
        conv = signals.activity_convergence(graph, racer.name, checkpoint)
        resp = signals.responsiveness(graph, racer.name, checkpoint)
        pcw = signals.post_completion_waste(graph, racer.name, checkpoint,
                                            completion_step=completion_step)
        post_thrash, post_off = pcw["post_thrash"], pcw["post_off_task"]
        completed = completion_step is not None
        behav = {"grounded_ratio": coh["grounded_ratio"], "grounded_edits": coh["grounded_edits"],
                 "rewrites": coh["rewrites"], "files_written": coh["files_written"],
                 "last_write_step": coh["last_write_step"],
                 "recent_new_files": conv["recent_new_files"],
                 "earlier_new_files": conv["earlier_new_files"],
                 "repeat_ratio": resp["repeat_ratio"]}
        prog = None  # filled from the proxy once behav + checkpoint are in the bundle
    if racer.total_tokens > 0 and racer.total_cost_usd > 0:
        # full recorded trace known: report the provable remaining-trace spend
        spent_usd = racer.total_cost_usd * (tokens / racer.total_tokens)
        cost_saved = max(racer.total_cost_usd - spent_usd, 0.0)
    else:
        # trace total unavailable (e.g. a live race): fall back to budget - spent
        spent_usd = 0.0
        cost_saved = max(budget - spent_usd, 0.0)
    b = {
        "id": racer.id, "checkpoint": checkpoint, "spent_usd": spent_usd,
        "thrash": thrash, "off_task_files": off_task,
        "post_thrash": post_thrash, "post_off_task": post_off,
        "completed": completed, "cost_saved_if_cut_usd": cost_saved, **behav,
    }
    b["progress"] = prog if prog is not None else _behavioral_progress(b)
    return b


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

        # (a) gather signals (behavioral evidence + proxy progress + cost_saved).
        #     post-completion waste uses each racer's recorded behavioral completion.
        bundles = {r.id: _gather(graph, r, cp, config, race_state.completion_step.get(r.id))
                   for r in funded}

        # (b) verdict via the configured backend (rocketride | local_llm | rule)
        verdict, source = get_verdict(list(bundles.values()), config)

        # (c)+(d) apply and persist every decision; the effective progress is the
        #     judge's assessment when it returned one, else the deterministic proxy.
        dec_by_id: dict[str, dict] = {}
        prog_by_id: dict[str, float] = {}
        for dec in verdict["decisions"]:
            rid = dec["id"]
            if rid not in bundles:
                continue
            racer = next(r for r in race_state.racers if r.id == rid)
            action = dec["action"]
            evidence = dec.get("evidence")
            eff_prog = dec.get("progress")
            if eff_prog is None:
                eff_prog = bundles[rid]["progress"]
            prog_by_id[rid] = eff_prog
            racer.spent_usd, racer.progress = bundles[rid]["spent_usd"], eff_prog
            # record the behavioral completion step the first time an agent is judged done
            if eff_prog >= HIGH_PROGRESS and rid not in race_state.completion_step:
                race_state.completion_step[rid] = cp
            cost_saved = 0.0
            if action == "cut":
                racer.status = "cut"
                cost_saved = bundles[rid]["cost_saved_if_cut_usd"]
                racer.cost_saved_usd = cost_saved
            elif action == "throttle":
                racer.status = "throttled"
            _write_allocation(graph, race_state.race_id, rid, cp, action, evidence, cost_saved)
            dec_by_id[rid] = {"action": action, "evidence": evidence,
                              "progress": round(eff_prog, 3),
                              "reason": dec.get("reason", ""),
                              "cost_saved_usd": round(cost_saved, 4)}

        race_state.checkpoint.index = cp

        # (e) yield a rich snapshot: each agent's signals + its verdict
        agents_snap = []
        for r in race_state.racers:
            entry = {"id": r.id, "status": r.status}
            if r.id in bundles:
                b = bundles[r.id]
                entry["signals"] = {
                    "progress": round(prog_by_id.get(r.id, b["progress"]), 3),
                    "thrash": b["thrash"],
                    "off_task_files": b["off_task_files"],
                    "post_thrash": b["post_thrash"],
                    "post_off_task": b["post_off_task"],
                    "grounded_ratio": b.get("grounded_ratio"),
                    "rewrites": b.get("rewrites"),
                    "recent_new_files": b.get("recent_new_files"),
                    "repeat_ratio": b.get("repeat_ratio"),
                    "spent_usd": round(b["spent_usd"], 4),
                    "cost_saved_if_cut_usd": round(b["cost_saved_if_cut_usd"], 4),
                }
                entry["decision"] = dec_by_id.get(r.id)
            agents_snap.append(entry)
        yield {"checkpoint": cp, "verdict_source": source, "agents": agents_snap}
        cp += every
