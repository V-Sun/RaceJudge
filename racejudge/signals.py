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


# graded progress: how long (steps) a gold edit must sit un-touched to read as fully
# "settled". Larger than one checkpoint so progress ramps rather than switching 0->1.
SETTLE_WINDOW = 8
HIGH_PROGRESS = 0.9  # the "done" bar used for post-completion-waste and immunity


def progress(graph: GraphClient, agent: str, checkpoint: int) -> dict:
    """Graded progress in [0, 1], NOT a 0/1 switch. Combines:
      - frac_written : fraction of in_scope gold files the racer has WRITTEN to,
      - churn_factor : written / distinct-gold-write-steps (a file rewritten many
                       times is not "done" -> < 1),
      - stability    : edit stability, ramping 0->1 over SETTLE_WINDOW steps since
                       the last gold write (a just-made or actively re-churned edit
                       is not yet settled).
    progress = frac_written * churn_factor * stability."""
    row = graph.run(
        """
        MATCH (:Agent {name: $agent})<-[:BY]-(r:Run)
        WITH r.run_id AS rid, r.task_id AS tid
        MATCH (tot:File {task_id: tid, in_scope: true})
        WITH rid, tid, count(DISTINCT tot) AS total
        OPTIONAL MATCH (a:Action {run_id: rid})-[:WROTE]->(w:File {task_id: tid, in_scope: true})
            WHERE a.step <= $checkpoint
        RETURN total, count(DISTINCT w) AS written,
               max(a.step) AS last_write, count(DISTINCT a.step) AS write_steps
        """,
        agent=agent,
        checkpoint=checkpoint,
    )
    total = row[0]["total"] if row else 0
    written = row[0]["written"] if row else 0
    last_write = row[0]["last_write"] if row else None
    write_steps = row[0]["write_steps"] if row else 0
    frac = (written / total) if total else 0.0
    if written == 0 or last_write is None:
        churn_factor = stability = 0.0
    else:
        churn_factor = written / max(write_steps, written)          # 1.0 == no re-churn
        stability = min((checkpoint - last_write) / SETTLE_WINDOW, 1.0)
    prog = round(frac * churn_factor * stability, 3)
    return {"agent": agent, "checkpoint": checkpoint, "progress": prog,
            "frac_written": round(frac, 3), "gold_written": written, "gold_total": total,
            "churn_factor": round(churn_factor, 3), "stability": round(stability, 3),
            "last_gold_write_step": last_write}


def post_completion_waste(graph: GraphClient, agent: str, checkpoint: int) -> dict:
    """Waste that occurs AFTER the racer has completed the gold edit. Completion =
    the step by which every in_scope gold file has first been written (frac == 1).
    A truly done agent should submit; thrash/drift after that point is what this
    catches. Returns post_thrash (max repeated failing command) and post_off_task
    (distinct off-scope files touched) restricted to steps after completion."""
    firsts = graph.run(
        """
        MATCH (:Agent {name: $agent})<-[:BY]-(r:Run)
        WITH r.run_id AS rid, r.task_id AS tid
        MATCH (g:File {task_id: tid, in_scope: true})
        OPTIONAL MATCH (a:Action {run_id: rid})-[:WROTE]->(g)
            WHERE a.step <= $checkpoint
        WITH g, min(a.step) AS first_write
        RETURN collect(first_write) AS firsts
        """,
        agent=agent, checkpoint=checkpoint,
    )[0]["firsts"]
    if not firsts or any(f is None for f in firsts):
        return {"agent": agent, "checkpoint": checkpoint, "completed": False,
                "completion_step": None, "post_thrash": 0, "post_off_task": 0}
    cstep = max(firsts)
    post_thrash = graph.run(
        """
        MATCH (:Agent {name: $agent})<-[:BY]-(r:Run)
        MATCH (a:Action {run_id: r.run_id})-[:RAN]->(c:Command)
        WHERE a.exit_code IS NOT NULL AND a.exit_code <> 0
          AND a.step > $cstep AND a.step <= $checkpoint
        WITH c.text AS cmd, a.exit_code AS ec, count(*) AS n
        RETURN coalesce(max(n), 0) AS pt
        """,
        agent=agent, cstep=cstep, checkpoint=checkpoint,
    )[0]["pt"]
    post_off = graph.run(
        """
        MATCH (:Agent {name: $agent})<-[:BY]-(r:Run)
        MATCH (a:Action {run_id: r.run_id})-[:READ|WROTE]->(f:File)
        WHERE coalesce(f.in_scope, false) = false
          AND a.step > $cstep AND a.step <= $checkpoint
        RETURN count(DISTINCT f) AS po
        """,
        agent=agent, cstep=cstep, checkpoint=checkpoint,
    )[0]["po"]
    return {"agent": agent, "checkpoint": checkpoint, "completed": True,
            "completion_step": cstep, "post_thrash": post_thrash, "post_off_task": post_off}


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
