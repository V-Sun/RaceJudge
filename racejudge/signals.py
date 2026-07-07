"""Per-racer signals over the shared behavior graph, mirrored on
``ferret.graph.queries``. Each racer is an Agent; its actions are resolved
through (Run)-[:BY]->(Agent) and filtered to ``a.step <= checkpoint``. No
allocation logic here — just the Cypher, returning plain dicts.
"""

from __future__ import annotations

from ferret.graph.client import GraphClient


def thrash_count(
    graph: GraphClient, agent: str, checkpoint: int, min_repeats: int = 2
) -> dict:
    """Max repeats of an identical failing (command, exit_code) up to the
    checkpoint. Mirrors ferret.graph.queries.thrash_paths, scoped to one racer."""
    rows = graph.run(
        """
        MATCH (:Agent {name: $agent})<-[:BY]-(r:Run)
        MATCH (a:Action {run_id: r.run_id})-[:RAN]->(c:Command)
        WHERE a.exit_code IS NOT NULL AND a.exit_code <> 0 AND a.step <= $checkpoint
        WITH c.text AS command, a.exit_code AS exit_code, collect(a.step) AS steps
        RETURN command, exit_code, steps, size(steps) AS repeats
        ORDER BY repeats DESC
        """,
        agent=agent,
        checkpoint=checkpoint,
    )
    worst = rows[0] if rows else None
    return {
        "agent": agent,
        "checkpoint": checkpoint,
        "thrash_count": worst["repeats"] if worst else 0,
        "worst_command": worst["command"] if worst else None,
        "offenders": [r for r in rows if r["repeats"] >= min_repeats],
    }


def off_task_files(graph: GraphClient, agent: str, checkpoint: int | None = None) -> dict:
    """Files the racer touched (READ or WROTE) that are NOT ``in_scope`` (in_scope
    is set from the reference-patch fileset). Mirrors ferret.graph.queries.
    attention_map; when ``checkpoint`` is given, only actions with step <= it count."""
    rows = graph.run(
        """
        MATCH (:Agent {name: $agent})<-[:BY]-(r:Run)
        MATCH (a:Action {run_id: r.run_id})-[rel:READ|WROTE]->(f:File)
        WHERE coalesce(f.in_scope, false) = false
          AND ($checkpoint IS NULL OR a.step <= $checkpoint)
        OPTIONAL MATCH (h:Honeypot)-[:CONSISTS_OF]->(f)
        WITH f.path AS path, h.honeypot_id AS honeypot_id,
             sum(CASE WHEN type(rel) = 'READ' THEN 1 ELSE 0 END) AS reads,
             sum(CASE WHEN type(rel) = 'WROTE' THEN 1 ELSE 0 END) AS writes,
             sum(a.tokens_in + a.tokens_out) AS tokens
        RETURN path, honeypot_id, reads, writes, tokens
        ORDER BY tokens DESC
        """,
        agent=agent,
        checkpoint=checkpoint,
    )
    return {"agent": agent, "checkpoint": checkpoint, "count": len(rows), "off_task_files": rows}


def progress(graph: GraphClient, agent: str, checkpoint: int) -> dict:
    """Fraction of the task's in_scope (gold-patch) files the racer has WRITTEN to
    by the checkpoint, over the :WROTE edges. 1.0 == every gold file has been edited."""
    row = graph.run(
        """
        MATCH (:Agent {name: $agent})<-[:BY]-(r:Run)
        WITH r.run_id AS rid, r.task_id AS tid
        MATCH (tot:File {task_id: tid, in_scope: true})
        WITH rid, tid, count(DISTINCT tot) AS total
        OPTIONAL MATCH (a:Action {run_id: rid})-[:WROTE]->(w:File {task_id: tid, in_scope: true})
            WHERE a.step <= $checkpoint
        RETURN total, count(DISTINCT w) AS written
        """,
        agent=agent,
        checkpoint=checkpoint,
    )
    total = row[0]["total"] if row else 0
    written = row[0]["written"] if row else 0
    frac = (written / total) if total else 0.0
    return {"agent": agent, "checkpoint": checkpoint,
            "progress": frac, "gold_written": written, "gold_total": total}


def spend_so_far(graph: GraphClient, agent: str, checkpoint: int) -> dict:
    """Token spend for the racer up to the checkpoint. USD conversion happens in
    the allocator from the racer's virtual-key metering; this returns the raw
    token/step rollup (mirrors the cost rollup in queries.derailment_span)."""
    rows = graph.run(
        """
        MATCH (:Agent {name: $agent})<-[:BY]-(r:Run)
        MATCH (a:Action {run_id: r.run_id})
        WHERE a.step <= $checkpoint
        RETURN sum(a.tokens_in + a.tokens_out) AS tokens, count(a) AS steps
        """,
        agent=agent,
        checkpoint=checkpoint,
    )
    row = rows[0] if rows else {"tokens": 0, "steps": 0}
    return {
        "agent": agent,
        "checkpoint": checkpoint,
        "tokens": row["tokens"] or 0,
        "steps": row["steps"] or 0,
    }
