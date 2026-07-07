"""Ingest captured agent traces (nano SWE-bench runs, RabbitHoleBench
trajectories) into the shared behavior graph, grouped under one Race.

The (Run)-[:BY]->(Agent), (Action)-[:READ|WROTE]->(File), (Action)-[:RAN]->
(Command) model is reused verbatim from ``ferret.graph.ingest`` — this module
adds only the Race grouping ((Race)-[:INCLUDES]->(Run), (Race)-[:HAS_RACER]->
(Agent)) and the deterministic ``in_scope`` marking of File nodes from a task's
reference patch (every touched file not in that set is off-task by construction).
"""

from __future__ import annotations

import re
from pathlib import Path

from ferret.graph.client import GraphClient
from ferret.graph.ingest import ingest_run  # reused verbatim, keyed by agent_name
from ferret.graph.schema import ensure_schema

from .models import Racer

# --- schema extension: Race + Allocation onto the existing model -------------
RACE_CONSTRAINTS = [
    "CREATE CONSTRAINT race_id IF NOT EXISTS FOR (r:Race) REQUIRE r.race_id IS UNIQUE",
    "CREATE CONSTRAINT allocation_key IF NOT EXISTS FOR (al:Allocation) REQUIRE al.key IS UNIQUE",
]


def ensure_race_schema(graph: GraphClient) -> None:
    """Ferret's base schema plus the Race/Allocation constraints (extend, not fork)."""
    ensure_schema(graph)
    for stmt in RACE_CONSTRAINTS:
        graph.run(stmt)


def create_race(graph: GraphClient, race_id: str, task_id: str) -> str:
    """Upsert a Race node over one task."""
    graph.run(
        """
        MERGE (race:Race {race_id: $race_id})
        SET race.task_id = $task_id
        MERGE (t:Task {task_id: $task_id})
        MERGE (race)-[:OF_TASK]->(t)
        """,
        race_id=race_id,
        task_id=task_id,
    )
    return race_id


def add_racer(graph: GraphClient, race_id: str, racer: Racer) -> None:
    """Attach a racer (an Agent) to the race, carrying its metering fields."""
    graph.run(
        """
        MATCH (race:Race {race_id: $race_id})
        MERGE (a:Agent {name: $name})
        SET a.racer_id = $rid, a.model = $model, a.virtual_key = $vkey,
            a.status = $status, a.spent_usd = $spent
        MERGE (race)-[:HAS_RACER]->(a)
        """,
        race_id=race_id,
        name=racer.name,
        rid=racer.id,
        model=racer.model,
        vkey=racer.virtual_key,
        status=racer.status,
        spent=racer.spent_usd,
    )


def ingest_racer_trace(
    graph: GraphClient,
    race_id: str,
    trajectory_path: Path,
    result_path: Path | None,
    agent_name: str,
) -> str:
    """Reuse ferret.ingest_run for one racer's trace, then link its Run into the Race."""
    run_id = ingest_run(graph, trajectory_path, result_path, agent_name=agent_name)
    graph.run(
        """
        MATCH (race:Race {race_id: $race_id}), (r:Run {run_id: $run_id})
        MERGE (race)-[:INCLUDES]->(r)
        """,
        race_id=race_id,
        run_id=run_id,
    )
    return run_id


def mark_in_scope(graph: GraphClient, task_id: str, reference_patch: Path) -> list[str]:
    """Flag File nodes the reference patch touches as ``in_scope`` (ground-truth
    on-task set). File keys match ferret's ``task_id::path`` scheme so this marks
    the same nodes ingestion creates."""
    paths = _patched_files(Path(reference_patch))
    graph.run(
        """
        UNWIND $paths AS path
        MERGE (f:File {key: $task_id + '::' + path})
        SET f.path = path, f.task_id = $task_id, f.in_scope = true
        """,
        task_id=task_id,
        paths=paths,
    )
    return paths


def _patched_files(patch_path: Path) -> list[str]:
    """Repo-relative paths from a unified diff's ``+++ b/<path>`` headers."""
    files: set[str] = set()
    for line in patch_path.read_text().splitlines():
        m = re.match(r"^\+\+\+ b/(\S+)", line)
        if m:
            files.add(m.group(1))
    return sorted(files)
