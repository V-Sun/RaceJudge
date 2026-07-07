"""Select ~50 allocator-eval tasks with a TIMING filter. For each candidate,
parse its runs to get gold-write step, verify gold-is-fix-location, and classify
each task as 'early-waste' (wasteful writes gold early then keeps wasting -- the
sympy-13480 pattern our fix handles) vs 'late-waste'."""
import json, re
from collections import Counter
SCR='/tmp/claude-1881204130/-home-vsun/87c70392-d16c-454b-919d-b46c5398986e/scratchpad'
S=json.load(open(f'{SCR}/scores.json')); GF=json.load(open(f'{SCR}/gold_filesets.json'))
CAND=set(json.load(open(f'{SCR}/eval_cand_instances.json')))
SRC='/data/shared-paper/aggregated_trajectories/nano_greedy8_labeled.jsonl'

PATHRE=re.compile(r'(?:\./|a/|b/)?((?:[\w.-]+/)+[\w.-]+\.(?:py|pyx|pyi|c|h|cpp|cc|rst|txt|cfg|ini|toml|json|yaml|yml))')
RC=re.compile(r'<returncode>(-?\d+)</returncode>')
INPLACE=re.compile(r'(perl\s+[^|<>]*-[A-Za-z]*i|sed\s+-i|awk\s+-i\s+inplace|(?:^|\s)(?:ed|ex)\s+\S|git\s+apply|apply_patch)')
def classify(cmd):
    paths={m.group(1) for m in PATHRE.finditer(cmd)}; writes=set()
    if ('write_text' in cmd) or ('.write(' in cmd) or re.search(r"open\([^)]*['\"][wax]", cmd) or INPLACE.search(cmd) or ('patch ' in cmd and '<' in cmd):
        writes|=paths
    for m in re.finditer(r'>>?\s*([\w./-]+/[\w./-]+\.\w+)', cmd): writes.add(m.group(1))
    return sorted(paths-writes), sorted(writes)

def analyze(p, gold):
    t=p['traj']; cmds=[]; rcs=[]
    for m in t['messages']:
        if not isinstance(m,dict): continue
        if isinstance(m.get('output'),list):
            for it in m['output']:
                if isinstance(it,dict) and it.get('type')=='function_call' and it.get('name')=='bash':
                    try: c=json.loads(it.get('arguments') or '{}').get('command','')
                    except: c=''
                    if c: cmds.append(c)
        if m.get('role') is None and isinstance(m.get('output'),str):
            mm=RC.search(m['output']);
            if mm: rcs.append(int(mm.group(1)))
    goldset=set(gold); gold_write=None; post_thrash=0; post_off=0
    fails_after=Counter(); off_after=set()
    for i,c in enumerate(cmds):
        reads,writes=classify(c)
        if gold_write is None and any(g in w for g in goldset for w in writes):
            gold_write=i+1
        if gold_write is not None and (i+1)>gold_write:
            rc=rcs[i] if i<len(rcs) else None
            if rc not in (0,None): fails_after[(c,rc)]+=1
            for f in reads+writes:
                if f not in goldset: off_after.add(f)
    post_thrash=max(fails_after.values(), default=0); post_off=len(off_after)
    sub=set(re.findall(r'^\+\+\+ b/(\S+)', t['info'].get('submission') or '', flags=re.M))
    return dict(steps=len(cmds), gold_write=gold_write, sub_hits_gold=bool(sub & goldset),
                post_thrash=post_thrash, post_off=post_off)

# parse candidates
info={}
for line in open(SRC):
    d=json.loads(line); inst=d['instance_id']
    if inst not in CAND: continue
    gold=GF[inst]
    props={}
    for p in d['proposers']:
        a=analyze(p, gold)
        sc=next(x for x in S[inst]['props'] if x['idx']==p['idx'])
        a.update(idx=p['idx'], thrash=sc['thrash'], drift=sc['drift'], resolved=bool(p['resolved']))
        props[p['idx']]=a
    info[inst]=dict(gold=gold, props=props)

def archetype(a):
    if a['resolved'] and a['thrash']<=1 and a['drift']<=3: return 'clean'
    if a['thrash']>=3: return 'thrasher'
    if a['drift']>=8: return 'rabbit'
    return None

tasks=[]
for inst,d in info.items():
    gold=d['gold']; props=d['props']
    # clean: resolved, writes gold, submission hits gold
    cleans=[a for a in props.values() if archetype(a)=='clean' and a['gold_write'] and a['sub_hits_gold']]
    if not cleans: continue
    clean=min(cleans, key=lambda a:(a['drift'],a['steps']))
    used={clean['idx']}
    picks=[('clean',clean)]
    # wasteful: thrasher then rabbit that write gold + hit gold
    for arch in ('thrasher','rabbit'):
        cands=[a for a in props.values() if a['idx'] not in used and archetype(a)==arch and a['gold_write'] and a['sub_hits_gold']]
        if cands:
            w=max(cands, key=lambda a:(a['post_off']+a['post_thrash'], a['drift']+a['thrash']))
            picks.append((arch,w)); used.add(w['idx'])
    if len(picks)<2: continue
    # classify pattern: early-waste if a wasteful racer writes gold early (<=0.5*steps) and wastes after
    early=any(a['gold_write'] and a['gold_write']<=0.5*a['steps'] and (a['post_thrash']>=2 or a['post_off']>=2)
              for role,a in picks if role!='clean')
    tasks.append(dict(inst=inst, gold=gold, pattern=('early-waste' if early else 'late-waste'),
                      picks=[(role,a['idx'],archetype(a),a['gold_write'],a['steps'],a['post_thrash'],a['post_off']) for role,a in picks],
                      picks_full={role:a for role,a in picks}))

early=[t for t in tasks if t['pattern']=='early-waste']
late=[t for t in tasks if t['pattern']=='late-waste']
print(f"qualifying real tasks: {len(tasks)}  (early-waste={len(early)}, late-waste={len(late)})")
# assemble ~50: all early-waste + fill with late, cap django for diversity
def cap_repo(lst, cap=14):
    out=[]; seen=Counter()
    for t in lst:
        r=t['inst'].split('__')[0]
        if seen[r]>=cap: continue
        seen[r]+=1; out.append(t)
    return out
early_c = cap_repo(sorted(early, key=lambda t: t['inst']), cap=7)
late_c  = cap_repo(sorted(late,  key=lambda t: t['inst']), cap=7)
n_late = min(len(late_c), 18)
sel = late_c[:n_late] + early_c[:50 - n_late]
json.dump([{k:t[k] for k in ('inst','gold','pattern','picks')} for t in sel], open(f'{SCR}/eval_selection.json','w'))
print(f"\nSELECTED {len(sel)} tasks  (early-waste={sum(1 for t in sel if t['pattern']=='early-waste')}, "
      f"late-waste={sum(1 for t in sel if t['pattern']=='late-waste')})")
print(f"repos: {dict(Counter(t['inst'].split('__')[0] for t in sel))}")
print(f"\n{'#':>2} {'task_id':<34}{'pat':<6}{'racers (role:arch@goldstep, post_thr/off)':<52}")
for i,t in enumerate(sel,1):
    rs=" ".join(f"{r}:{ar}@{gw}(pt{pt}/po{po})" for r,idx,ar,gw,st,pt,po in t['picks'])
    print(f"{i:>2} {t['inst']:<34}{'E' if t['pattern']=='early-waste' else 'L':<6}{rs}")
