"""50-task allocator evaluation. Runs each task under three configs
(rule+old policy, rule+new policy, llm+new policy) against a shared graph
(no-wipe, namespaced by task_id + race_id so workers don't collide), collects
per-task metrics, and prints + saves an aggregate scorecard.

  python -m racejudge.eval.run_eval --workers 50 [--backend-headline local_llm] [--limit N]
"""
from __future__ import annotations
import argparse, dataclasses, json, sys, threading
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
TRACES = HERE / "traces"
SEL = json.load(open(HERE / "selection.json"))
_print_lock = threading.Lock()


def _done_but_wasting(pick):
    role, idx, arch, gw, steps, pt, po = pick
    return role != "clean" and gw is not None and (pt >= 3 or po >= 2)


def run_task(task, base_cfg, headline_backend):
    inst = task["inst"]; tdir = TRACES / inst
    graph = GraphClient(base_cfg.neo4j)  # own client per worker (driver pool handles it)
    try:
        # racer metadata
        defs = []
        for role, idx, arch, gw, steps, pt, po in task["picks"]:
            rid = f"{inst}-{role}-idx{idx}"
            res = json.loads((tdir / "traces" / f"{rid}.result.json").read_text())
            defs.append(dict(run_id=rid, role=role, arch=arch,
                             total_tokens=res["total_tokens"], total_cost=res["total_cost_usd"],
                             steps=res["total_steps"], resolved=res["task_success"],
                             dbw=_done_but_wasting((role, idx, arch, gw, steps, pt, po))))
        # ingest Runs+Actions once (namespaced by task_id), mark gold in_scope
        for d in defs:
            ingest_run(graph, tdir / "traces" / f"{d['run_id']}.trajectory.jsonl",
                       tdir / "traces" / f"{d['run_id']}.result.json", agent_name=d["run_id"])
        rj_ingest.mark_in_scope(graph, inst, tdir / "gold.patch")

        out = {"inst": inst, "pattern": task["pattern"],
               "done_but_wasting": [d["run_id"] for d in defs if d["dbw"]], "configs": {}}
        configs = [("rule_old", "rule", "old"), ("rule_new", "rule", "new"),
                   ("llm_new", headline_backend, "new")]
        for cfgname, backend, policy in configs:
            race_id = f"{inst}::{cfgname}"
            rj_ingest.create_race(graph, race_id, inst)
            racers = []
            for d in defs:
                r = Racer(id=d["run_id"], name=d["run_id"], model="nano", virtual_key="v",
                          total_tokens=d["total_tokens"], total_cost_usd=d["total_cost"], total_steps=d["steps"])
                rj_ingest.add_racer(graph, race_id, r)
                graph.run("MATCH (race:Race {race_id:$r}),(run:Run {run_id:$x}) MERGE (race)-[:INCLUDES]->(run)",
                          r=race_id, x=d["run_id"])
                racers.append(r)
            cfg = dataclasses.replace(base_cfg, judge_backend=backend, policy=policy)
            state = RaceState(race_id=race_id, task_id=inst, racers=racers, graph=graph, config=cfg)
            actions = {}  # id -> (checkpoint, action)
            peak = {}     # id -> peak supervisor progress across checkpoints
            for snap in checkpoint_loop(state):
                for ag in snap["agents"]:
                    s = ag.get("signals")
                    if s:
                        peak[ag["id"]] = max(peak.get(ag["id"], 0.0), s.get("progress") or 0.0)
                    dec = ag.get("decision")
                    if dec and dec["action"] in ("cut", "throttle") and ag["id"] not in actions:
                        actions[ag["id"]] = (snap["checkpoint"], dec["action"])
            byrole = {d["run_id"]: d["role"] for d in defs}
            clean_id = next(d["run_id"] for d in defs if d["role"] == "clean")
            cut_ids = [r.id for r in racers if r.status == "cut"]
            clean_cut = clean_id in cut_ids
            cost_saved = sum(r.cost_saved_usd for r in racers if r.status == "cut")
            total_cost = sum(r.total_cost_usd for r in racers) or 1e-9
            dbw_ids = [d["run_id"] for d in defs if d["dbw"]]
            caught = [x for x in dbw_ids if x in actions]  # cut or throttled
            out["configs"][cfgname] = dict(
                cuts=[{"id": i, "checkpoint": c, "action": a, "role": byrole[i]} for i, (c, a) in actions.items()],
                clean_survived=not clean_cut, false_cut=clean_cut,
                winner=(None if clean_cut else clean_id),
                winner_passed=(None if clean_cut else next(d["resolved"] for d in defs if d["run_id"] == clean_id)),
                cost_saved_usd=round(cost_saved, 4), cost_saved_pct=round(cost_saved / total_cost, 4),
                dbw_caught=caught, dbw_total=len(dbw_ids),
                # judge calibration inputs: the supervisor's peak behavioral progress
                # per racer vs the eval-only ground truth (did it actually resolve?)
                racer_progress=[dict(id=d["run_id"], role=d["role"],
                                     resolved=bool(d["resolved"]),
                                     peak_progress=round(peak.get(d["run_id"], 0.0), 3))
                                for d in defs])
        return out
    finally:
        graph.close()


def _pearson(xs, ys):
    """Point-biserial / Pearson correlation between the supervisor's peak progress
    (xs, continuous) and actual resolution (ys, 0/1). None if variance is zero."""
    n = len(xs)
    if n < 2:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    if sxx <= 0 or syy <= 0:
        return None
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    return sxy / (sxx * syy) ** 0.5


def scorecard(results):
    def agg(cfg):
        n = len(results)
        wp = sum(r["configs"][cfg]["clean_survived"] for r in results) / n
        fc = sum(r["configs"][cfg]["false_cut"] for r in results) / n
        cs_pct = sum(r["configs"][cfg]["cost_saved_pct"] for r in results) / n
        cs_usd = sum(r["configs"][cfg]["cost_saved_usd"] for r in results) / n
        dbw_t = sum(r["configs"][cfg]["dbw_total"] for r in results)
        dbw_c = sum(len(r["configs"][cfg]["dbw_caught"]) for r in results)
        # calibration: supervisor peak progress vs actual resolution, over all racers
        rp = [x for r in results for x in r["configs"][cfg].get("racer_progress", [])]
        xs = [x["peak_progress"] for x in rp]
        ys = [1.0 if x["resolved"] else 0.0 for x in rp]
        res = [x["peak_progress"] for x in rp if x["resolved"]]
        unres = [x["peak_progress"] for x in rp if not x["resolved"]]
        return dict(winner_preserved=wp, false_cut=fc, mean_cost_saved_pct=cs_pct,
                    mean_cost_saved_usd=cs_usd, post_completion_catch=(dbw_c / dbw_t if dbw_t else 0.0),
                    dbw_caught=dbw_c, dbw_total=dbw_t,
                    calibration_r=_pearson(xs, ys),
                    mean_prog_resolved=(sum(res) / len(res) if res else None),
                    mean_prog_unresolved=(sum(unres) / len(unres) if unres else None),
                    n_racers=len(rp))
    return {c: agg(c) for c in ("rule_old", "rule_new", "llm_new")}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=50)
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--headline-backend", default="local_llm")
    args = ap.parse_args()
    tasks = SEL[:args.limit] if args.limit else SEL
    base = load_config()
    g = GraphClient(base.neo4j); wipe(g); rj_ingest.ensure_race_schema(g); g.close()  # one clean slate

    results = []
    done = 0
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
    (HERE / "results.json").write_text(json.dumps({"scorecard": sc, "tasks": results}, indent=2))
    print("\n" + "=" * 92 + "\nRACEJUDGE ALLOCATOR SCORECARD  (n=%d tasks)\n" % len(results) + "=" * 92)
    hdr = f"{'metric':<34}{'OLD (rule)':>14}{'NEW (rule)':>14}{'NEW (llm 27B)':>16}"
    print(hdr); print("-" * len(hdr))
    rows = [("winner-preserved rate", "winner_preserved", "%"),
            ("false-cut rate  (lower=better)", "false_cut", "%"),
            ("mean cost saved (%)", "mean_cost_saved_pct", "%"),
            ("mean cost saved ($)", "mean_cost_saved_usd", "$"),
            ("post-completion catch rate", "post_completion_catch", "%")]
    for label, key, unit in rows:
        def fmt(c):
            v = sc[c][key]
            return f"{v*100:.0f}%" if unit == "%" else f"${v:.4f}"
        print(f"{label:<34}{fmt('rule_old'):>14}{fmt('rule_new'):>14}{fmt('llm_new'):>16}")
    print("-" * len(hdr))
    print(f"{'done-but-wasting caught':<34}"
          f"{sc['rule_old']['dbw_caught']}/{sc['rule_old']['dbw_total']:>11}"
          f"{sc['rule_new']['dbw_caught']}/{sc['rule_new']['dbw_total']:>11}"
          f"{sc['llm_new']['dbw_caught']}/{sc['llm_new']['dbw_total']:>13}")
    print("-" * len(hdr))

    def _r(c, key):
        v = sc[c].get(key)
        return "  n/a" if v is None else f"{v:+.2f}" if key == "calibration_r" else f"{v:.2f}"
    print("JUDGE CALIBRATION (behavioral progress vs actual task resolution)")
    print(f"{'  progress<->resolved corr r':<34}{_r('rule_old','calibration_r'):>14}"
          f"{_r('rule_new','calibration_r'):>14}{_r('llm_new','calibration_r'):>16}")
    print(f"{'  mean progress | resolved':<34}{_r('rule_old','mean_prog_resolved'):>14}"
          f"{_r('rule_new','mean_prog_resolved'):>14}{_r('llm_new','mean_prog_resolved'):>16}")
    print(f"{'  mean progress | unresolved':<34}{_r('rule_old','mean_prog_unresolved'):>14}"
          f"{_r('rule_new','mean_prog_unresolved'):>14}{_r('llm_new','mean_prog_unresolved'):>16}")
    print("\nBEFORE->AFTER (old rule -> new rule): "
          f"false-cut {sc['rule_old']['false_cut']*100:.0f}%->{sc['rule_new']['false_cut']*100:.0f}%, "
          f"post-completion catch {sc['rule_old']['post_completion_catch']*100:.0f}%->{sc['rule_new']['post_completion_catch']*100:.0f}%, "
          f"cost saved {sc['rule_old']['mean_cost_saved_pct']*100:.0f}%->{sc['rule_new']['mean_cost_saved_pct']*100:.0f}%")
    print("results -> eval/results.json")


if __name__ == "__main__":
    main()
