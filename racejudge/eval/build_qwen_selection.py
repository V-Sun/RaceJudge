"""Scan the full Qwen proposer file and select ~50 real 3-archetype races:
clean (resolved, tidy) + thrash_failer (unresolved, thrashing) + done-but-wasting
(resolved, wasteful). Writes selection_qwen.json and prints the inventory."""
import json, re, sys
from collections import Counter
SRC="/data/shared-paper/aggregated_trajectories/qwen_8_labeled.jsonl"
OUT="selection_qwen.json"
RC=re.compile(r'<returncode>(-?\d+)</returncode>')
TARGET=55

def profile(p):
    cmds=[]; rcs=[]
    for m in p['traj'].get('messages',[]):
        if not isinstance(m,dict): continue
        if m.get('role')=='assistant':
            for tc in (m.get('tool_calls') or ([m['function_call']] if m.get('function_call') else [])):
                fn=(tc.get('function') or tc) if isinstance(tc,dict) else {}
                a=fn.get('arguments') if isinstance(fn,dict) else None
                c=''
                if a:
                    try: c=json.loads(a).get('command','') if isinstance(a,str) else a.get('command','')
                    except Exception: c=''
                cmds.append(c)
        elif m.get('role')=='tool':
            mm=RC.search(m.get('content') or ''); rcs.append(int(mm.group(1)) if mm else None)
    fails=[(cmds[i],rcs[i]) for i in range(min(len(cmds),len(rcs))) if rcs[i] not in (0,None)]
    thr=max(Counter(fails).values(),default=0)
    fr=len(fails)/max(len(cmds),1)
    return len(cmds),thr,round(fr,2)

def role_of(p,steps,thr,fr):
    r=bool(p.get('resolved'))
    if steps<4: return None
    if r and thr<=1 and fr<0.15: return "clean"
    if (not r) and (thr>=3 or fr>=0.4): return "thrash_failer"
    if r and (thr>=2 or fr>=0.2): return "dbw"
    return None

sel=[]; scanned=0
with open(SRC) as f:
    for line in f:
        if len(sel)>=TARGET: break
        d=json.loads(line); scanned+=1
        inst=d['instance_id']
        cand={"clean":[], "thrash_failer":[], "dbw":[]}
        for p in d['proposers']:
            steps,thr,fr=profile(p)
            role=role_of(p,steps,thr,fr)
            if role: cand[role].append((p['idx'],steps,thr,fr,bool(p.get('resolved'))))
        if cand["clean"] and cand["thrash_failer"]:
            picks=[]
            c=cand["clean"][0]; picks.append(dict(role="clean",idx=c[0],steps=c[1],thrash=c[2],failrate=c[3],resolved=True))
            t=sorted(cand["thrash_failer"],key=lambda x:-x[2])[0]  # worst thrasher
            picks.append(dict(role="thrash_failer",idx=t[0],steps=t[1],thrash=t[2],failrate=t[3],resolved=False))
            if cand["dbw"]:
                w=cand["dbw"][0]; picks.append(dict(role="dbw",idx=w[0],steps=w[1],thrash=w[2],failrate=w[3],resolved=True))
            sel.append(dict(inst=inst, picks=picks))
json.dump(sel, open(OUT,"w"), indent=1)

# inventory
print(f"scanned {scanned} instances -> selected {len(sel)} tasks (all REAL Qwen traces)")
three=sum(1 for t in sel if len(t['picks'])==3)
print(f"  with all 3 archetypes (clean+thrash_failer+dbw): {three}")
print(f"  clean+thrash_failer only: {len(sel)-three}")
tot=Counter(p['role'] for t in sel for p in t['picks'])
print(f"  racers: {dict(tot)}  total={sum(tot.values())}")
repo=Counter(t['inst'].split('__')[0] for t in sel)
print("  repos:", dict(sorted(repo.items(),key=lambda x:-x[1])))
print("\n  sample thrash_failer strength (task, idx, steps, thrash, failrate):")
tf=[(t['inst'].split('__')[-1],p['idx'],p['steps'],p['thrash'],p['failrate'])
    for t in sel for p in t['picks'] if p['role']=='thrash_failer']
for e in sorted(tf,key=lambda x:-x[3])[:10]: print("   ",e)
