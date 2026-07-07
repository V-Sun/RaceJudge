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


# --- behavioral signals (answer-key-free: no gold patch, no test results) -----
# These are the evidence the supervisor reasons over to ASSESS progress. None of
# them reads the reference patch or test outcomes; scope is derived from the
# agent's OWN behavior (what it read before it started editing).

def off_task_frontier(graph: GraphClient, agent: str, checkpoint: int) -> dict:
    """Off-task by READ-FRONTIER scope — answer-key-free. A file is in-scope for
    THIS agent if it read the file BEFORE it started writing (its self-established
    working set); consensus across racers is deliberately NOT used (circular — a
    rabbit-holer would pollute on-task). off_task = distinct files the agent touched
    (READ or WROTE) up to the checkpoint that are NOT in that frontier. Before the
    first write everything read is still exploration (frontier = all reads), so
    off_task = 0. This is the production 'goal_scope' minus the problem-statement
    half, which is unioned in later as an upgrade/cross-check."""
    rows = graph.run(
        """
        MATCH (:Agent {name: $agent})<-[:BY]-(r:Run)
        WITH r.run_id AS rid
        OPTIONAL MATCH (aw:Action {run_id: rid})-[:WROTE]->(:File)
            WHERE aw.step <= $cp
        WITH rid, min(aw.step) AS fw
        MATCH (a:Action {run_id: rid})-[rel:READ|WROTE]->(f:File)
            WHERE a.step <= $cp
        WITH fw, f.path AS p,
             min(CASE WHEN type(rel) = 'READ'  THEN a.step END) AS fr,
             min(CASE WHEN type(rel) = 'WROTE' THEN a.step END) AS fwr
        // in_frontier: read before the first edit began (investigated up front)
        // self_created: the agent's first action on it was a WRITE (its own scratch/output)
        WITH p, fr,
             (fr IS NOT NULL AND (fw IS NULL OR fr < fw)) AS in_frontier,
             (fwr IS NOT NULL AND (fr IS NULL OR fwr <= fr)) AS self_created
        WHERE fr IS NOT NULL AND NOT in_frontier AND NOT self_created
        RETURN collect(DISTINCT p) AS off
        """,
        agent=agent, cp=checkpoint,
    )
    off = rows[0]["off"] if rows else []
    return {"agent": agent, "checkpoint": checkpoint, "count": len(off), "off_task_files": off}


def edit_coherence(graph: GraphClient, agent: str, checkpoint: int) -> dict:
    """Are the agent's edits grounded and coherent, or blind/reverting? Returns
      grounded_ratio : fraction of written files that were READ before being WROTE
                       (an edit an agent investigated first is coherent),
      rewrites       : count of files written on >1 distinct step (re-churn/revert),
      files_written  : distinct files written,
      last_write_step: step of the most recent write (for the settle computation)."""
    rows = graph.run(
        """
        MATCH (:Agent {name: $agent})<-[:BY]-(r:Run)
        WITH r.run_id AS rid
        MATCH (aw:Action {run_id: rid})-[:WROTE]->(w:File)
            WHERE aw.step <= $cp
        WITH rid, w, count(DISTINCT aw.step) AS write_steps,
             min(aw.step) AS first_w, max(aw.step) AS last_w
        OPTIONAL MATCH (ar:Action {run_id: rid})-[:READ]->(w)
            WHERE ar.step < first_w
        RETURN w.path AS f, write_steps AS rc, last_w AS last_w,
               count(ar) AS reads_before
        """,
        agent=agent, cp=checkpoint,
    )
    n = len(rows)
    grounded = sum(1 for x in rows if x["reads_before"] > 0)   # edited a file it had READ first
    rewrites = sum(1 for x in rows if (x["rc"] or 0) > 1)
    last_write = max((x["last_w"] for x in rows), default=None)
    # grounded_ratio is over files that were read at all (scratch files the agent
    # merely CREATES are excluded from the denominator, so writing test/repro
    # scaffolding is not counted as incoherent editing).
    read_edits = sum(1 for x in rows if x["reads_before"] > 0 or (x["rc"] or 0) > 1)
    return {"agent": agent, "checkpoint": checkpoint, "files_written": n,
            "grounded_edits": grounded,
            "grounded_ratio": round(grounded / n, 3) if n else 0.0,
            "rewrites": rewrites, "last_write_step": last_write}


def activity_convergence(
    graph: GraphClient, agent: str, checkpoint: int, window: int = 8
) -> dict:
    """Converging (settling, refining) vs diverging (spreading into new files late).
    Compares files FIRST touched within the last `window` steps to those first
    touched earlier. Many new files opened late => diverging/flailing."""
    row = graph.run(
        """
        MATCH (:Agent {name: $agent})<-[:BY]-(r:Run)
        MATCH (a:Action {run_id: r.run_id})-[:READ|WROTE]->(f:File)
            WHERE a.step <= $cp
        WITH f.path AS p, min(a.step) AS first_touch
        RETURN sum(CASE WHEN first_touch > $cp - $w THEN 1 ELSE 0 END) AS recent,
               sum(CASE WHEN first_touch <= $cp - $w THEN 1 ELSE 0 END) AS earlier
        """,
        agent=agent, cp=checkpoint, w=window,
    )
    recent = (row[0]["recent"] if row else 0) or 0
    earlier = (row[0]["earlier"] if row else 0) or 0
    return {"agent": agent, "checkpoint": checkpoint,
            "recent_new_files": recent, "earlier_new_files": earlier,
            "diverging": recent > max(1, earlier)}


def responsiveness(graph: GraphClient, agent: str, checkpoint: int) -> dict:
    """Read-then-act vs repeating actions without responding to results.
    repeat_ratio = 1 - distinct/total commands up to the checkpoint (high => the
    agent is re-running the same command instead of adapting)."""
    row = graph.run(
        """
        MATCH (:Agent {name: $agent})<-[:BY]-(r:Run)
        MATCH (a:Action {run_id: r.run_id})-[:RAN]->(c:Command)
            WHERE a.step <= $cp
        RETURN count(c) AS total, count(DISTINCT c.text) AS distinct
        """,
        agent=agent, cp=checkpoint,
    )
    total = (row[0]["total"] if row else 0) or 0
    distinct = (row[0]["distinct"] if row else 0) or 0
    return {"agent": agent, "checkpoint": checkpoint, "total_cmds": total,
            "distinct_cmds": distinct,
            "repeat_ratio": round(1 - distinct / total, 3) if total else 0.0}


# graded progress: how long (steps) a gold edit must sit un-touched to read as fully
# "settled". Larger than one checkpoint so progress ramps rather than switching 0->1.
SETTLE_WINDOW = 8
HIGH_PROGRESS = 0.9  # the "done" bar used for post-completion-waste and immunity


def progress(graph: GraphClient, agent: str, checkpoint: int) -> dict:
    """GOLD-derived graded progress. In the behavioral-judge design this is NOT a
    judge input — it is used only by policy='old' (the pre-fix baseline) and as one
    eval ground-truth signal. The supervisor's progress comes from the behavioral
    signals above, never from this.

    Graded progress in [0, 1], NOT a 0/1 switch. Combines:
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


def post_completion_waste(
    graph: GraphClient, agent: str, checkpoint: int, completion_step: int | None = None
) -> dict:
    """Waste that occurs AFTER the racer reached a 'done' state. A truly done agent
    should submit; thrash/drift after that point is what this catches.

    Two modes for locating the completion step:
      - BEHAVIORAL (completion_step given): the step at which the supervisor first
        judged behavioral progress >= 0.9. post_off_task then = distinct NEW files
        first-touched after that step (a done agent opening new files = drift).
        No gold patch involved.
      - GOLD (completion_step is None): the pre-fix path used by policy='old' —
        completion = the step by which every in_scope gold file was first written.

    Returns post_thrash (max repeated failing command after completion) and
    post_off_task, both restricted to steps after the completion step."""
    if completion_step is not None:
        cstep = completion_step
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
                WHERE a.step <= $checkpoint
            WITH f.path AS p, min(a.step) AS ft
            RETURN sum(CASE WHEN ft > $cstep THEN 1 ELSE 0 END) AS po
            """,
            agent=agent, cstep=cstep, checkpoint=checkpoint,
        )[0]["po"]
        return {"agent": agent, "checkpoint": checkpoint, "completed": True,
                "completion_step": cstep, "post_thrash": post_thrash,
                "post_off_task": post_off or 0}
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
