# RaceJudge

Budget-allocated agent races over RabbitHoleBench tasks. N candidate agents
("racers") attempt one task; their traces are ingested into the shared Ferret
behavior graph as one **Race**, and budget is reallocated at fixed step
checkpoints from graph-derived signals.

## Data model (extends Ferret's graph — does not fork it)

Reuses the existing model verbatim — `(Run)-[:BY]->(Agent)`,
`(Run)-[:FIRST]->(Action)-[:NEXT]->…`, `(Action)-[:READ|WROTE]->(File)`,
`(Action)-[:RAN]->(Command)` — and adds two labels on top:

- **Race** — `(Race)-[:OF_TASK]->(Task)`, `(Race)-[:HAS_RACER]->(Agent)`,
  `(Race)-[:INCLUDES]->(Run)`.
- **Allocation** — one per checkpoint decision, linked to its Race, Agent, and
  checkpoint index.

`File.in_scope` is set from the task's deterministic reference-patch fileset;
any touched file outside that set is off-task by construction.

## Checkpoint loop (planned)

Every `RJ_CHECKPOINT_EVERY` steps the allocator gathers per-racer signals
(`signals.thrash_count`, `off_task_files`, `spend_so_far`), sends the bundle to
RocketRide for a reallocation verdict, applies the resulting `AllocationDecision`s
to each racer (pause / boost / kill, updating `spent_usd` against `RJ_BUDGET_USD`),
and writes an `Allocation` node per decision. The winner's final tree is verified
with RabbitHoleBench's pristine-test scorer (`check_task_success`). Only the
signal Cypher and ingestion are implemented today; the allocator and runner are
stubs.
