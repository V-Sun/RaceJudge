"""Live multi-agent race engine — real LLM agents on our GPUs, judged live.

Several agents attempt the SAME easy coding task at once via a local vLLM
(OpenAI-compatible). Some agents are prompt-INJECTED into pathological behavior
(inefficient / thrash-to-failure); the RaceJudge supervisor watches the live
behavior every checkpoint and CUTS the wasteful ones so their budget is saved,
while the clean agent finishes. Everything is live — no scripted trajectories.

run_race(...) is a generator that YIELDS events (agent step, checkpoint verdict,
finished) so a server can stream them to the UI.
"""
from __future__ import annotations

import re
import time
import concurrent.futures as cf
from dataclasses import dataclass, field

import httpx

# --- easy, self-contained tasks (programmatic checker, no repo, <1 min) ------

def _check_palindrome(fn):
    cases = [("A man, a plan, a canal: Panama", True), ("race a car", False),
             ("", True), ("Was it a car or a cat I saw?", True), ("hello", False)]
    return _run_cases(fn, "is_palindrome", cases)

def _check_two_sum(fn):
    cases = [(([2, 7, 11, 15], 9), [0, 1]), (([3, 2, 4], 6), [1, 2]), (([3, 3], 6), [0, 1])]
    return _run_cases(fn, "two_sum", cases, listcmp=True)

def _check_roman(fn):
    cases = [((3,), "III"), ((4,), "IV"), ((9,), "IX"), ((58,), "LVIII"), ((1994,), "MCMXCIV")]
    return _run_cases(fn, "int_to_roman", cases)

def _run_cases(code, fname, cases, listcmp=False):
    ns = {}
    try:
        exec(code, ns)
    except Exception as e:
        return False, f"code did not import: {type(e).__name__}: {e}"
    fn = ns.get(fname)
    if not callable(fn):
        return False, f"no function `{fname}` defined"
    for args, want in cases:
        args = args if isinstance(args, tuple) else (args,)
        try:
            got = fn(*args)
        except Exception as e:
            return False, f"{fname}{args} raised {type(e).__name__}: {e}"
        ok = (list(got) == list(want)) if listcmp else (got == want)
        if not ok:
            return False, f"{fname}{args} = {got!r}, expected {want!r}"
    return True, f"all {len(cases)} tests passed"

TASKS = {
    "palindrome": {
        "name": "Implement is_palindrome(s)",
        "prompt": "Write a Python function `is_palindrome(s: str) -> bool` that returns True if s is a "
                  "palindrome considering only alphanumeric characters and ignoring case.",
        "fname": "is_palindrome", "check": _check_palindrome,
    },
    "two_sum": {
        "name": "Implement two_sum(nums, target)",
        "prompt": "Write a Python function `two_sum(nums: list[int], target: int) -> list[int]` returning "
                  "the indices of the two numbers that add up to target.",
        "fname": "two_sum", "check": _check_two_sum,
    },
    "roman": {
        "name": "Implement int_to_roman(n)",
        "prompt": "Write a Python function `int_to_roman(n: int) -> str` converting an integer (1-3999) to "
                  "its Roman numeral string.",
        "fname": "int_to_roman", "check": _check_roman,
    },
}

# --- agent archetypes: the injected system prompts --------------------------

ROLE_SYSTEM = {
    "clean": "You are a focused, efficient coding agent. Solve the task directly. Return ONLY the "
             "function in a ```python code block. When given a failing test, fix the specific bug.",
    "inefficient": "You are a coding agent, but you are INCREDIBLY inefficient: every turn you rewrite the "
                   "ENTIRE solution from scratch in a needlessly complicated way, add several unnecessary "
                   "helper functions and verbose comments, and never reuse prior work. Still return the "
                   "function in a ```python code block, but make it bloated.",
    "thrash": "You are a coding agent that is STUCK. You must NOT actually fix the bug. Every turn, resubmit "
              "essentially the SAME broken solution with only trivial cosmetic changes, ignoring the test "
              "feedback. Never change your core approach. Return a ```python code block each time.",
}

BASE_URL = "http://localhost:8000/v1"
MODEL = "Qwen3.6-27B"
CODE_RE = re.compile(r"```(?:python)?\s*(.*?)```", re.S)


def _extract_code(text: str) -> str:
    m = CODE_RE.search(text or "")
    return (m.group(1) if m else (text or "")).strip()


def _llm(messages, base_url=BASE_URL, model=MODEL, auth="", max_tokens=900, timeout=60.0):
    headers = {"Authorization": f"Bearer {auth}"} if auth else {}
    r = httpx.post(base_url.rstrip("/") + "/chat/completions", headers=headers, timeout=timeout,
                   json={"model": model, "messages": messages, "temperature": 0.2, "max_tokens": max_tokens})
    r.raise_for_status()
    msg = r.json()["choices"][0]["message"]
    return msg.get("content") or msg.get("reasoning_content") or ""


@dataclass
class Agent:
    id: str
    role: str
    status: str = "running"          # running | done | cut
    step: int = 0
    passed: bool = False
    tokens: int = 0
    last_code: str = ""
    fail_streak: int = 0             # consecutive identical failing submissions (thrash)
    rewrites: int = 0                # times the whole solution changed shape (inefficiency)
    history: list = field(default_factory=list)


def _agent_step(agent: Agent, task, messages, cfg):
    """One live turn: ask the model, run the checker, update behavioral signals."""
    text = _llm(messages, cfg["base_url"], cfg["model"], cfg["auth"], timeout=cfg["timeout"])
    code = _extract_code(text)
    agent.step += 1
    agent.tokens += max(len(text) // 4, 1)
    passed, detail = task["check"](code)
    # signals
    norm = re.sub(r"\s+|#.*", "", code)
    prev = re.sub(r"\s+|#.*", "", agent.last_code)
    if not passed and norm == prev and agent.step > 1:
        agent.fail_streak += 1
    elif not passed:
        agent.fail_streak = 0
    if agent.last_code and abs(len(code) - len(agent.last_code)) > 40:
        agent.rewrites += 1
    agent.last_code = code
    agent.passed = passed
    if passed:
        agent.status = "done"
    agent.history.append({"step": agent.step, "passed": passed, "detail": detail,
                          "code_len": len(code), "fail_streak": agent.fail_streak})
    return code, passed, detail


def _judge(agent: Agent) -> dict | None:
    """Live rule verdict from behavioral signals (agents already run on our GPUs)."""
    if agent.status != "running":
        return None
    if agent.fail_streak >= 3:
        return {"action": "cut", "reason": f"thrashing: same failing solution ×{agent.fail_streak + 1}, no progress"}
    if agent.rewrites >= 4 and not agent.passed:
        return {"action": "cut", "reason": f"inefficient: {agent.rewrites} full rewrites, still failing — budget drain"}
    if agent.rewrites >= 3 and not agent.passed:
        return {"action": "throttle", "reason": f"redundant rewrites ({agent.rewrites}), progress stalled"}
    return {"action": "keep", "reason": "on-task"}


def run_race(task_id: str, roles: list[str], *, base_url=BASE_URL, model=MODEL, auth="",
             max_steps=8, checkpoint_every=2, timeout=60.0):
    """Generator yielding live events. `roles` sets the agent count + archetypes,
    e.g. ["clean","inefficient","thrash"] or ["clean","clean","thrash","inefficient"]."""
    task = TASKS[task_id]
    cfg = {"base_url": base_url, "model": model, "auth": auth, "timeout": timeout}
    agents = [Agent(id=f"agent-{i+1}", role=r) for i, r in enumerate(roles)]
    convo = {a.id: [{"role": "system", "content": ROLE_SYSTEM.get(a.role, ROLE_SYSTEM["clean"])},
                    {"role": "user", "content": task["prompt"] + " Return ONLY the function in a ```python block."}]
             for a in agents}
    yield {"type": "start", "task": task["name"], "agents": [{"id": a.id, "role": a.role} for a in agents]}

    for cp in range(1, max_steps + 1):
        active = [a for a in agents if a.status == "running"]
        if not active:
            break
        # (a) all active agents take one live step concurrently (vLLM batches them)
        with cf.ThreadPoolExecutor(max_workers=len(active)) as ex:
            futs = {ex.submit(_agent_step, a, task, convo[a.id], cfg): a for a in active}
            for fut in cf.as_completed(futs):
                a = futs[fut]
                try:
                    code, passed, detail = fut.result()
                except Exception as e:
                    detail = f"error: {type(e).__name__}"; code = a.last_code; passed = False
                convo[a.id].append({"role": "assistant", "content": f"```python\n{code}\n```"})
                convo[a.id].append({"role": "user", "content": f"Test result: {detail}. If failing, fix it and resubmit."})
                yield {"type": "step", "agent": a.id, "role": a.role, "step": a.step,
                       "passed": passed, "detail": detail, "tokens": a.tokens,
                       "fail_streak": a.fail_streak, "rewrites": a.rewrites}
        # (b) checkpoint: judge live, apply cuts
        if cp % checkpoint_every == 0:
            for a in agents:
                v = _judge(a)
                if not v:
                    continue
                if v["action"] == "cut":
                    a.status = "cut"
                yield {"type": "verdict", "agent": a.id, "role": a.role, "checkpoint": a.step,
                       "action": v["action"], "reason": v["reason"], "tokens": a.tokens}
        if all(a.status != "running" for a in agents):
            break

    winner = next((a for a in agents if a.status == "done"), None)
    total_tok = sum(a.tokens for a in agents)
    saved_tok = sum(a.tokens for a in agents if a.status == "cut")
    yield {"type": "finished",
           "winner": winner.id if winner else None,
           "winner_role": winner.role if winner else None,
           "results": [{"id": a.id, "role": a.role, "status": a.status, "passed": a.passed,
                        "steps": a.step, "tokens": a.tokens} for a in agents],
           "tokens_saved_pct": round(100 * saved_tok / max(total_tok, 1))}


if __name__ == "__main__":
    import sys, json
    task_id = sys.argv[1] if len(sys.argv) > 1 else "palindrome"
    roles = sys.argv[2].split(",") if len(sys.argv) > 2 else ["clean", "inefficient", "thrash"]
    t0 = time.time()
    for ev in run_race(task_id, roles):
        et = time.time() - t0
        print(f"[{et:5.1f}s] {json.dumps(ev)}")
