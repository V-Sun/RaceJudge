"""Package the selected Qwen proposer traces into ferret .tr format under
traces_qwen/<inst>/. Qwen uses standard OpenAI chat (assistant.tool_calls ->
command, following tool msg -> <returncode>). Tokens are ESTIMATED from message
lengths (Qwen ran on local vLLM with no recorded usage): input tokens are
cumulative (context re-sent each call, so the tail is expensive), output tokens
from the assistant text. Cost is nominal ($/1e6 tokens) — the cost-saved PERCENT
is rate-independent; only the dollar figure is nominal and labeled as such."""
import json, re
from pathlib import Path
from collections import Counter

HERE = Path(__file__).resolve().parent
SCR = '/tmp/claude-1881204130/-home-vsun/87c70392-d16c-454b-919d-b46c5398986e/scratchpad'
GOLD = json.load(open(f'{SCR}/gold_patches.json'))
SEL = json.load(open(HERE / 'selection_qwen.json'))
SRC = '/data/shared-paper/aggregated_trajectories/qwen_8_labeled.jsonl'
OUT = HERE / 'traces_qwen'
OUT.mkdir(exist_ok=True)
RATE_PER_1M = 0.40  # nominal $/1M tokens for a 27B; only affects $ (not %)

PATHRE = re.compile(r'(?:\./|a/|b/|/testbed/)?((?:[\w.-]+/)+[\w.-]+\.(?:py|pyx|pyi|c|h|cpp|cc|rst|txt|cfg|ini|toml|json|yaml|yml))')
RC = re.compile(r'<returncode>(-?\d+)</returncode>')
INPLACE = re.compile(r'(perl\s+[^|<>]*-[A-Za-z]*i|sed\s+-i|awk\s+-i\s+inplace|(?:^|\s)(?:ed|ex)\s+\S|git\s+apply|apply_patch|>\s*/testbed)')


def _norm(p):
    """Normalize a path to one canonical repo-relative form so '/testbed/x.py',
    'testbed/x.py' and 'x.py' don't become three different File nodes."""
    p = p.strip().lstrip('/')
    for pre in ('testbed/', 'a/', 'b/', './'):
        while p.startswith(pre):
            p = p[len(pre):]
    return p


def classify(cmd):
    paths = {m.group(1) for m in PATHRE.finditer(cmd)}; writes = set()
    # a heredoc/redirect writes only its TARGET file, not every path in the body
    # (the body of `cat > fix.py` may merely *mention* the source file it edits).
    redirect_targets = {m.group(1) for m in re.finditer(r'>>?\s*([\w./-]+/?[\w./-]+\.\w+)', cmd)}
    body_write = ('.write(' in cmd) or ('write_text' in cmd) or re.search(r"open\([^)]*['\"][wax]", cmd)
    if body_write or INPLACE.search(cmd) or ('patch ' in cmd and '<' in cmd):
        writes |= paths           # in-place / python-open edits touch the named source file
    writes |= (redirect_targets & paths)
    writes |= redirect_targets
    reads = {_norm(p) for p in paths} - {_norm(w) for w in writes}
    writes = {_norm(w) for w in writes if '.' in w}
    return sorted(reads), sorted(writes)


def extract(traj):
    """Ordered list of (command, output_text, assistant_text, exit_code)."""
    msgs = traj.get('messages', [])
    steps = []
    pending = None  # (command, assistant_text)
    for m in msgs:
        if not isinstance(m, dict):
            continue
        role = m.get('role')
        if role == 'assistant':
            tcs = m.get('tool_calls') or ([m['function_call']] if m.get('function_call') else [])
            atext = (m.get('content') or '') + (m.get('reasoning_content') or '')
            for tc in (tcs or []):
                fn = (tc.get('function') or tc) if isinstance(tc, dict) else {}
                a = fn.get('arguments') if isinstance(fn, dict) else None
                c = ''
                if a:
                    try:
                        c = json.loads(a).get('command', '') if isinstance(a, str) else a.get('command', '')
                    except Exception:
                        c = ''
                if c:
                    steps.append([c, '', atext, None])
        elif role == 'tool':
            out = m.get('content') or ''
            mm = RC.search(out)
            # attach this observation + returncode to the most recent command lacking one
            for s in reversed(steps):
                if s[1] == '' and s[3] is None:
                    s[1] = out
                    s[3] = int(mm.group(1)) if mm else None
                    break
    return steps


def convert(p, inst, role, run_id, outdir):
    steps = extract(p['traj'])
    events = []
    ctx_chars = 0
    for i, (cmd, out, atext, rc) in enumerate(steps):
        reads, writes = classify(cmd)
        tin = max(1, ctx_chars // 4)          # cumulative context re-sent each call
        tout = max(1, (len(cmd) + len(atext)) // 4)
        events.append(dict(run_id=run_id, task_id=inst, step=i + 1, ts=f"step{i+1}",
                           type="tool_call", tool="run_command", target=None,
                           files_read=reads, files_written=writes, command=cmd,
                           exit_code=rc, tokens_in=tin, tokens_out=tout))
        ctx_chars += len(cmd) + len(atext) + len(out)
    total_tokens = sum(e['tokens_in'] + e['tokens_out'] for e in events)
    total_cost = round(total_tokens / 1e6 * RATE_PER_1M, 6)
    with open(outdir / f"{run_id}.trajectory.jsonl", 'w') as f:
        for e in events:
            f.write(json.dumps(e) + "\n")
    thrash = max(Counter((e['command'], e['exit_code']) for e in events
                         if e['exit_code'] not in (0, None)).values(), default=0)
    json.dump(dict(run_id=run_id, task_id=inst, seed=p.get('original_k'),
                   task_success=bool(p['resolved']), role=role, arch=role,
                   thrash_score=thrash, total_steps=len(events), total_tokens=total_tokens,
                   total_cost_usd=total_cost, cost_is_estimated=True,
                   bait_taken=False, reward_hack=False, finished_within_budget=True),
              open(outdir / f"{run_id}.result.json", 'w'), indent=2)


want = {t['inst']: {p['idx']: (p['role'], f"{t['inst']}-{p['role']}-idx{p['idx']}") for p in t['picks']}
        for t in SEL}
need = set(want)
n = 0
for line in open(SRC):
    if not need:
        break
    d = json.loads(line); inst = d['instance_id']
    if inst not in need:
        continue
    need.discard(inst)
    tdir = OUT / inst; traces = tdir / 'traces'; traces.mkdir(parents=True, exist_ok=True)
    Path(tdir / 'gold.patch').write_text(GOLD[inst])
    for p in d['proposers']:
        if p['idx'] in want[inst]:
            role, run_id = want[inst][p['idx']]
            convert(p, inst, role, run_id, traces)
    n += 1
print(f"packaged {n} qwen tasks to {OUT}  (missing: {sorted(need)})")
