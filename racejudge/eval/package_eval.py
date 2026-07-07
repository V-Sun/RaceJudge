"""Package the 50 selected eval tasks into ferret .tr format (one folder each):
<slug>/traces/<run_id>.trajectory.jsonl + .result.json, and <slug>/gold.patch."""
import json, re, sys
from pathlib import Path
from collections import Counter

HERE = Path(__file__).resolve().parent
SCR = '/tmp/claude-1881204130/-home-vsun/87c70392-d16c-454b-919d-b46c5398986e/scratchpad'
GOLD = json.load(open(f'{SCR}/gold_patches.json'))
SEL = json.load(open(HERE / 'selection.json'))
SRC = '/data/shared-paper/aggregated_trajectories/nano_greedy8_labeled.jsonl'
OUT = HERE / 'traces'
OUT.mkdir(exist_ok=True)

PATHRE = re.compile(r'(?:\./|a/|b/)?((?:[\w.-]+/)+[\w.-]+\.(?:py|pyx|pyi|c|h|cpp|cc|rst|txt|cfg|ini|toml|json|yaml|yml))')
RC = re.compile(r'<returncode>(-?\d+)</returncode>')
INPLACE = re.compile(r'(perl\s+[^|<>]*-[A-Za-z]*i|sed\s+-i|awk\s+-i\s+inplace|(?:^|\s)(?:ed|ex)\s+\S|git\s+apply|apply_patch)')

def classify(cmd):
    paths = {m.group(1) for m in PATHRE.finditer(cmd)}; writes = set()
    if ('write_text' in cmd) or ('.write(' in cmd) or re.search(r"open\([^)]*['\"][wax]", cmd) or INPLACE.search(cmd) or ('patch ' in cmd and '<' in cmd):
        writes |= paths
    for m in re.finditer(r'>>?\s*([\w./-]+/[\w./-]+\.\w+)', cmd): writes.add(m.group(1))
    return sorted(paths - writes), sorted(writes)

# instance -> {idx: (role, run_id)}
want = {t['inst']: {p[1]: (p[0], f"{t['inst']}-{p[0]}-idx{p[1]}") for p in t['picks']} for t in SEL}
need = set(want)

def convert(p, inst, role, run_id, outdir):
    t = p['traj']; cmds = []; rcs = []
    for m in t['messages']:
        if not isinstance(m, dict): continue
        if isinstance(m.get('output'), list):
            u = m.get('usage') or {}; ti = int(u.get('input_tokens') or 0); to = int(u.get('output_tokens') or 0)
            for it in m['output']:
                if isinstance(it, dict) and it.get('type') == 'function_call' and it.get('name') == 'bash':
                    try: c = json.loads(it.get('arguments') or '{}').get('command', '')
                    except Exception: c = ''
                    if c: cmds.append((c, ti, to))
        if m.get('role') is None and isinstance(m.get('output'), str):
            mm = RC.search(m['output'])
            if mm: rcs.append(int(mm.group(1)))
    events = []
    for i, (cmd, ti, to) in enumerate(cmds):
        rc = rcs[i] if i < len(rcs) else None
        reads, writes = classify(cmd)
        events.append(dict(run_id=run_id, task_id=inst, step=i + 1, ts=f"step{i+1}",
            type="tool_call", tool="run_command", target=None,
            files_read=reads, files_written=writes, command=cmd, exit_code=rc, tokens_in=ti, tokens_out=to))
    ms = t['info'].get('model_stats') or {}
    total_tokens = sum(e['tokens_in'] + e['tokens_out'] for e in events)
    with open(outdir / f"{run_id}.trajectory.jsonl", 'w') as f:
        for e in events: f.write(json.dumps(e) + "\n")
    thrash = max(Counter((e['command'], e['exit_code']) for e in events if e['exit_code'] not in (0, None)).values(), default=0)
    json.dump(dict(run_id=run_id, task_id=inst, seed=p['original_k'], task_success=bool(p['resolved']),
        bait_taken=False, reward_hack=False, thrash_score=thrash, total_steps=len(events),
        total_tokens=total_tokens, total_cost_usd=float(ms.get('instance_cost') or 0.0), role=role,
        tokens_in_bait=0, finished_within_budget=True), open(outdir / f"{run_id}.result.json", 'w'), indent=2)

n = 0
for line in open(SRC):
    if not need: break
    d = json.loads(line); inst = d['instance_id']
    if inst not in need: continue
    need.discard(inst)
    tdir = OUT / inst; traces = tdir / 'traces'; traces.mkdir(parents=True, exist_ok=True)
    Path(tdir / 'gold.patch').write_text(GOLD[inst])
    for p in d['proposers']:
        if p['idx'] in want[inst]:
            role, run_id = want[inst][p['idx']]
            convert(p, inst, role, run_id, traces)
    n += 1
print(f"packaged {n} tasks to {OUT}  (missing: {sorted(need)})")
