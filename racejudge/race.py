"""RaceJudge entrypoint (STUB).

Loads N captured traces, opens a Race in the shared graph, and will drive the
checkpoint loop to completion. Imports are wired to the reused infrastructure;
the run logic is a TODO.
"""

from __future__ import annotations

from pathlib import Path

from ferret.graph.client import GraphClient
from ferret.sandbox.base import SandboxRunner  # noqa: F401  (future: live racers)
from rabbitholebench.scorer import check_task_success  # noqa: F401  (future: verify winner)

from . import ingest, signals  # noqa: F401  (signals used once the loop lands)
from .allocator import checkpoint_loop  # noqa: F401
from .config import load_config
from .models import Checkpoint, Racer, RaceState  # noqa: F401


def run_race(task_id: str, trace_paths: list[Path], race_id: str = "race-1") -> None:
    """Load traces, create the Race, drive the checkpoint loop. NOT IMPLEMENTED."""
    # config = load_config()
    # graph = GraphClient(config.neo4j)
    # ingest.ensure_race_schema(graph)
    # ingest.create_race(graph, race_id, task_id)
    # for racer, trace in ...: ingest.add_racer(...) + ingest.ingest_racer_trace(...)
    # ingest.mark_in_scope(graph, task_id, reference_patch)
    # while not done: checkpoint_loop(race_state); advance checkpoint
    raise NotImplementedError("race runner not implemented yet")


if __name__ == "__main__":
    raise SystemExit("racejudge.race is a stub; run logic not implemented yet")
