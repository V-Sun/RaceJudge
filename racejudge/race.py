"""RaceJudge entrypoint: drive one full race end to end.

Ingest N captured traces into the shared graph as one Race, run the checkpoint
allocator to completion, verify the surviving racer, and summarize.

    python -m racejudge.race --traces <dir> --patch <gold.patch>
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from ferret.graph.client import GraphClient
from ferret.graph.schema import wipe
from rabbitholebench.scorer import check_task_success  # RHB verification path

from . import ingest
from .allocator import checkpoint_loop
from .config import load_config
from .models import Racer, RaceState


def _fmt_evidence(ev) -> str:
    """Render the rule backend's dict evidence as a short sentence (the LLM
    backend already returns a plain sentence)."""
    if isinstance(ev, dict):
        return ", ".join(f"{k}={v}" for k, v in ev.items())
    return str(ev)


def _load_racers(traces_dir: Path) -> list[tuple[Racer, Path, Path, dict]]:
    """One racer per <run_id>.trajectory.jsonl (+ .result.json) in the dir."""
    out = []
    for traj in sorted(traces_dir.glob("*.trajectory.jsonl")):
        result_path = traj.with_name(traj.name.replace(".trajectory.jsonl", ".result.json"))
        result = json.loads(result_path.read_text()) if result_path.exists() else {}
        run_id = result.get("run_id") or traj.name.split(".")[0]
        racer = Racer(
            id=run_id, name=run_id,
            model=result.get("model", "azure/gpt-5.4-nano"),
            virtual_key=f"vk-{run_id}",
            total_tokens=int(result.get("total_tokens") or 0),
            total_cost_usd=float(result.get("total_cost_usd") or 0.0),
            total_steps=int(result.get("total_steps") or 0),
        )
        out.append((racer, traj, result_path, result))
    return out


def verify_winner(result: dict, rhb_task_dir: Path | None) -> tuple[bool, str]:
    """Confirm the winner solved the task. For a real RabbitHoleBench task this
    re-runs the pristine tests via rabbitholebench.scorer.check_task_success; for
    a SWE-bench trace (no RHB Task / working tree) it uses the recorded resolution."""
    if rhb_task_dir and rhb_task_dir.is_dir():
        from rabbitholebench.schema import Task
        task = Task.load(rhb_task_dir)
        return check_task_success(task, rhb_task_dir / "repo"), "rabbitholebench.check_task_success"
    return bool(result.get("task_success")), \
        "SWE-bench eval label (check_task_success N/A: SWE-bench trace has no RHB task/workdir)"


def run_race(traces_dir: Path, patch: Path, race_id: str = "race-1",
             rhb_task_dir: Path | None = None) -> None:
    cfg = load_config()
    graph = GraphClient(cfg.neo4j)
    wipe(graph)                                   # clean slate so the demo re-runs
    ingest.ensure_race_schema(graph)

    racers = _load_racers(traces_dir)
    if not racers:
        raise SystemExit(f"no *.trajectory.jsonl traces in {traces_dir}")
    task_id = racers[0][3].get("task_id") or "unknown"

    ingest.create_race(graph, race_id, task_id)
    for racer, traj, result_path, _ in racers:
        ingest.add_racer(graph, race_id, racer)
        ingest.ingest_racer_trace(graph, race_id, traj, result_path, agent_name=racer.name)
    in_scope = ingest.mark_in_scope(graph, task_id, patch)

    print(f"\nRace {race_id} over {task_id}")
    print(f"  in_scope (gold) files: {in_scope}")
    print(f"  racers: {[r.id for r, *_ in racers]}")
    print(f"  checkpoint every {cfg.checkpoint_every} steps, budget ${cfg.budget_usd:.2f}/racer\n")

    state = RaceState(race_id=race_id, task_id=task_id,
                      racers=[r for r, *_ in racers], graph=graph, config=cfg)

    print("=" * 78)
    cut_at: dict[str, int] = {}
    for snap in checkpoint_loop(state):
        print(f"checkpoint {snap['checkpoint']:>3}   verdict backend: {snap['verdict_source']}")
        for ag in snap["agents"]:
            mark = {"running": "· ", "throttled": "~ ", "cut": "✂ ", "done": "✓ "}.get(ag["status"], "  ")
            if "signals" not in ag:  # already cut at an earlier checkpoint
                print(f"  {mark}{ag['id']:<26} (cut earlier)")
                continue
            s = ag["signals"]
            print(f"  {mark}{ag['id']:<26} progress={s['progress']:<5} thrash={s['thrash']} "
                  f"off_task={s['off_task_files']} post_thr={s.get('post_thrash',0)} "
                  f"post_off={s.get('post_off_task',0)} spent=${s['spent_usd']:<7} "
                  f"save_if_cut=${s['cost_saved_if_cut_usd']}")
            dec = ag.get("decision")
            if dec:
                if dec["action"] == "cut":
                    cut_at[ag["id"]] = snap["checkpoint"]
                ev = dec["evidence"]
                ev_str = ev if isinstance(ev, str) else _fmt_evidence(ev)
                extra = f"   [saved ${dec['cost_saved_usd']}]" if dec["action"] == "cut" else ""
                print(f"       └─ verdict: {dec['action'].upper():<8} — {ev_str}{extra}")
        print("-" * 78)

    # winner = the racer that was never cut
    survivors = [r for r in state.racers if r.status != "cut"]
    result_by_id = {r.id: res for r, _, _, res in racers}
    total_saved = sum(r.cost_saved_usd for r in state.racers if r.status == "cut")

    total_all = sum(r.total_cost_usd for r in state.racers) or 1.0
    winner = survivors[0] if len(survivors) == 1 else None
    passed = how = None
    print("\n" + "=" * 78 + "\nFINAL SUMMARY\n" + "=" * 78)
    if winner is not None:
        passed, how = verify_winner(result_by_id[winner.id], rhb_task_dir)
        print(f"  winner:      {winner.id}")
        print(f"  winner spent ${winner.spent_usd:.4f} of its ${winner.total_cost_usd:.4f} trace")
        print(f"  cut:         {[r.id for r in state.racers if r.status=='cut']}")
        print(f"  cost saved:  ${total_saved:.4f}  ({total_saved / total_all:.0%} of total race spend avoided)")
        print(f"  winner passed: {passed}   [{how}]")
    else:
        print(f"  no single winner; survivors={[r.id for r in survivors]} "
              f"cost saved so far ${total_saved:.4f}")
    graph.close()

    return {
        "task_id": task_id,
        "winner": winner.id if winner else None,
        "winner_passed": passed,
        "cut": [{"id": r.id, "checkpoint": cut_at.get(r.id)}
                for r in state.racers if r.status == "cut"],
        "cost_saved_usd": total_saved,
        "cost_saved_pct": total_saved / total_all,
    }


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Run one RaceJudge race end to end.")
    ap.add_argument("--traces", type=Path, required=True, help="dir of *.trajectory.jsonl (+ .result.json)")
    ap.add_argument("--patch", type=Path, required=True, help="gold/reference patch for the task")
    ap.add_argument("--race-id", default="race-1")
    ap.add_argument("--rhb-task-dir", type=Path, default=None,
                    help="optional RabbitHoleBench task dir to verify via pristine tests")
    args = ap.parse_args(argv)
    run_race(args.traces, args.patch, race_id=args.race_id, rhb_task_dir=args.rhb_task_dir)


if __name__ == "__main__":
    main()
