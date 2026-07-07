"""Qwen headline eval: real 3-archetype races (clean winner + thrash_failer +
done-but-wasting). Same 3 configs as the nano run (rule_old / rule_new / llm_new)
over a shared no-wipe Neo4j graph, but with the metrics the Qwen substrate finally
makes real:
  - rescue rate      : did the supervisor CUT the doomed thrash_failer (the product's core value)
  - real cost saved  : budget reclaimed from cutting thrash_failer/dbw (genuine) vs
                       the illusory 'savings' of cutting the clean winner
  - calibration r    : behavioral progress vs actual resolution (real 37% outcome variance)
  - winner-preserved / false-cut / post-completion catch (done-but-wasting)

  python -m racejudge.eval.run_eval_qwen --workers 32 [--headline-backend local_llm] [--limit N]
"""
from __future__ import annotations
import argparse, dataclasses, json, threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from ferret.graph.client import GraphClient
from ferret.graph.ingest import ingest_run
from ferret.graph.schema import wipe
from racejudge import ingest as rj_ingest
from racejudge.allocator import checkpoint_loop
from racejudge.config import load_config
from racejudge.models import Racer, RaceState

HERE = Path(__file__).resolve().parent
TRACES = HERE / "traces_qwen"
SEL = json.load(open(HERE / "selection_qwen.json"))
_print_lock = threading.Lock()
CONFIGS = [("rule_old", "rule", "old"), ("rule_new", "rule", "new"), ("llm_new", None, "new")]


def run_task(task, base_cfg, headline_backend):
    inst = task["inst"]; tdir = TRACES / inst
    graph = GraphClient(base_cfg.neo4j)
    try:
        defs = []
        for p in task["picks"]:
            rid = f"{inst}-{p['role']}-idx{p['idx']}"
            res = json.loads((tdir / "traces" / f"{rid}.result.json").read_text())
            defs.append(dict(run_id=rid, role=p["role"], resolved=bool(res["task_success"]),
                             total_tokens=res["total_tokens"], total_cost=res["total_cost_usd"],
                             steps=res["total_steps"]))
        for d in defs:
            ingest_run(graph, tdir / "traces" / f"{d['run_id']}.trajectory.jsonl",
                       tdir / "traces" / f"{d['run_id']}.result.json", agent_name=d["run_id"])
        rj_ingest.mark_in_scope(graph, inst, tdir / "gold.patch")  # gold: old-policy + eval only

        out = {"inst": inst, "configs": {}}
        clean_id = next(d["run_id"] for d in defs if d["role"] == "clean")
        for cfgname, backend, policy in CONFIGS:
            backend = backend or headline_backend
            race_id = f"{inst}::qwen::{cfgname}"
            rj_ingest.create_race(graph, race_id, inst)
            racers = []
            for d in defs:
                r = Racer(id=d["run_id"], name=d["run_id"], model="qwen", virtual_key="v",
                          total_tokens=d["total_tokens"], total_cost_usd=d["total_cost"],
                          total_steps=d["steps"])
                rj_ingest.add_racer(graph, race_id, r)
                graph.run("MATCH (race:Race {race_id:$r}),(run:Run {run_id:$x}) MERGE (race)-[:INCLUDES]->(run)",
                          r=race_id, x=d["run_id"])
                racers.append(r)
            cfg = dataclasses.replace(base_cfg, judge_backend=backend, policy=policy)
            state = RaceState(race_id=race_id, task_id=inst, racers=racers, graph=graph, config=cfg)
            actions = {}; peak = {}
            for snap in checkpoint_loop(state):
                for ag in snap["agents"]:
                    s = ag.get("signals")
                    if s:
                        peak[ag["id"]] = max(peak.get(ag["id"], 0.0), s.get("progress") or 0.0)
                    dec = ag.get("decision")
                    if dec and dec["action"] in ("cut", "throttle") and ag["id"] not in actions:
                        actions[ag["id"]] = (snap["checkpoint"], dec["action"])
            byrole = {d["run_id"]: d["role"] for d in defs}
            cut_ids = [r.id for r in racers if r.status == "cut"]
            clean_cut = clean_id in cut_ids
            total_cost = sum(r.total_cost_usd for r in racers) or 1e-9
            # split savings by whether the cut was legitimate (doomed/wasteful) or a winner-kill
            real_saved = sum(r.cost_saved_usd for r in racers
                             if r.status == "cut" and byrole[r.id] in ("thrash_failer", "dbw"))
            illusory_saved = sum(r.cost_saved_usd for r in racers
                                 if r.status == "cut" and byrole[r.id] == "clean")
            raw_saved = real_saved + illusory_saved
            tf_ids = [d["run_id"] for d in defs if d["role"] == "thrash_failer"]
            dbw_ids = [d["run_id"] for d in defs if d["role"] == "dbw"]
            out["configs"][cfgname] = dict(
                cuts=[{"id": i, "checkpoint": c, "action": a, "role": byrole[i]} for i, (c, a) in actions.items()],
                clean_survived=not clean_cut, false_cut=clean_cut,
                rescued=[i for i in tf_ids if i in actions], rescue_total=len(tf_ids),
                dbw_caught=[i for i in dbw_ids if i in actions], dbw_total=len(dbw_ids),
                real_saved_usd=round(real_saved, 4), real_saved_pct=round(real_saved / total_cost, 4),
                raw_saved_usd=round(raw_saved, 4), raw_saved_pct=round(raw_saved / total_cost, 4),
                racer_progress=[dict(id=d["run_id"], role=d["role"], resolved=d["resolved"],
                                     peak_progress=round(peak.get(d["run_id"], 0.0), 3)) for d in defs])
        return out
    finally:
        graph.close()


def _pearson(xs, ys):
    n = len(xs)
    if n < 2:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs); syy = sum((y - my) ** 2 for y in ys)
    if sxx <= 0 or syy <= 0:
        return None
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / (sxx * syy) ** 0.5


def scorecard(results):
    def agg(cfg):
        n = len(results)
        g = lambda k: [r["configs"][cfg][k] for r in results]
        rescue_t = sum(g("rescue_total")); rescue_c = sum(len(x) for x in g("rescued"))
        dbw_t = sum(g("dbw_total")); dbw_c = sum(len(x) for x in g("dbw_caught"))
        rp = [x for r in results for x in r["configs"][cfg]["racer_progress"]]
        xs = [x["peak_progress"] for x in rp]; ys = [1.0 if x["resolved"] else 0.0 for x in rp]
        res = [x["peak_progress"] for x in rp if x["resolved"]]
        un = [x["peak_progress"] for x in rp if not x["resolved"]]
        return dict(
            winner_preserved=sum(g("clean_survived")) / n, false_cut=sum(g("false_cut")) / n,
            rescue_rate=(rescue_c / rescue_t if rescue_t else 0.0), rescue_caught=rescue_c, rescue_total=rescue_t,
            post_completion_catch=(dbw_c / dbw_t if dbw_t else 0.0), dbw_caught=dbw_c, dbw_total=dbw_t,
            mean_real_saved_pct=sum(g("real_saved_pct")) / n, mean_raw_saved_pct=sum(g("raw_saved_pct")) / n,
            mean_real_saved_usd=sum(g("real_saved_usd")) / n,
            calibration_r=_pearson(xs, ys),
            mean_prog_resolved=(sum(res) / len(res) if res else None),
            mean_prog_unresolved=(sum(un) / len(un) if un else None), n_racers=len(rp))
    return {c[0]: agg(c[0]) for c in CONFIGS}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=32)
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--headline-backend", default="local_llm")
    args = ap.parse_args()
    tasks = SEL[:args.limit] if args.limit else SEL
    base = load_config()
    g = GraphClient(base.neo4j); wipe(g); rj_ingest.ensure_race_schema(g); g.close()

    results = []; done = 0
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = {ex.submit(run_task, t, base, args.headline_backend): t["inst"] for t in tasks}
        for f in as_completed(futs):
            try:
                results.append(f.result()); done += 1
                with _print_lock:
                    print(f"[{done}/{len(tasks)}] {futs[f]}", flush=True)
            except Exception as e:
                with _print_lock:
                    print(f"[ERR] {futs[f]}: {type(e).__name__}: {e}", flush=True)

    sc = scorecard(results)
    (HERE / "results_qwen.json").write_text(json.dumps({"scorecard": sc, "tasks": results}, indent=2))
    hdr = f"{'metric':<38}{'OLD (rule)':>13}{'NEW (rule)':>13}{'NEW (llm 27B)':>15}"
    print("\n" + "=" * len(hdr) + f"\nRACEJUDGE — QWEN HEADLINE EVAL  (n={len(results)} real 3-archetype races)\n" + "=" * len(hdr))
    print(hdr); print("-" * len(hdr))

    def row(label, key, unit):
        def f(c):
            v = sc[c][key]
            if v is None: return "n/a"
            return f"{v*100:.0f}%" if unit == "%" else (f"{v:+.2f}" if unit == "r" else f"${v:.4f}")
        print(f"{label:<38}{f('rule_old'):>13}{f('rule_new'):>13}{f('llm_new'):>15}")
    row("winner-preserved rate", "winner_preserved", "%")
    row("false-cut rate  (lower=better)", "false_cut", "%")
    row("RESCUE rate (cut the doomed thrasher)", "rescue_rate", "%")
    row("post-completion catch (done-but-wasting)", "post_completion_catch", "%")
    print("-" * len(hdr))
    row("real cost saved  (doomed/wasteful cuts)", "mean_real_saved_pct", "%")
    row("raw cost saved   (incl. winner-kills)", "mean_raw_saved_pct", "%")
    print("-" * len(hdr))
    print("JUDGE CALIBRATION (behavioral progress vs actual resolution)")
    row("  progress<->resolved corr r", "calibration_r", "r")
    row("  mean progress | resolved", "mean_prog_resolved", "r")
    row("  mean progress | unresolved", "mean_prog_unresolved", "r")
    print("-" * len(hdr))
    print(f"rescue: rule_old {sc['rule_old']['rescue_caught']}/{sc['rule_old']['rescue_total']}  "
          f"rule_new {sc['rule_new']['rescue_caught']}/{sc['rule_new']['rescue_total']}  "
          f"llm_new {sc['llm_new']['rescue_caught']}/{sc['llm_new']['rescue_total']}")
    print("($ nominal: Qwen ran on local vLLM w/ no recorded cost; % is rate-independent)")
    print("results -> eval/results_qwen.json")


if __name__ == "__main__":
    main()
