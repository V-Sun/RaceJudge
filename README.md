# RaceJudge

Budget-allocated agent **races** over [RabbitHoleBench](https://github.com/V-Sun/rabbitholebench)
tasks, judged on [Ferret](https://github.com/V-Sun/ferret)'s behavior graph.

N candidate agents ("racers") attempt the **same** task; their traces are
ingested into the shared Ferret Neo4j behavior graph as one **Race**, and budget
is reallocated at fixed step checkpoints from graph-derived signals (thrash,
off-task drift, spend). RaceJudge reuses Ferret's Neo4j client / schema /
ingestion and RabbitHoleBench's task format and pristine-test scorer — it adds
only the Race/Allocation layer.

## Status

- **Implemented:** `config` (env only), `models`, `ingest` (reuses
  `ferret.graph.ingest.ingest_run`, adds the Race grouping and `in_scope`
  marking from the reference-patch fileset), `signals` (the checkpoint Cypher:
  `thrash_count`, `off_task_files`, `spend_so_far`).
- **Stubs:** `allocator.checkpoint_loop` (5-step structure only) and
  `race.run_race` (imports wired, run logic TODO). No RocketRide call, no UI yet.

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
(`signals.thrash_count` / `off_task_files` / `spend_so_far`), sends the bundle
to RocketRide for a reallocation verdict, applies the resulting
`AllocationDecision`s (pause / boost / kill, updating `spent_usd` against
`RJ_BUDGET_USD`), and writes an `Allocation` node per decision. The winner's
final tree is verified with RabbitHoleBench's pristine-test scorer
(`check_task_success`).

## Setup

RaceJudge depends on `ferret` and `rabbitholebench` as siblings (Ferret's
documented layout). One venv, three editable installs:

```bash
git clone https://github.com/V-Sun/ferret
git clone https://github.com/V-Sun/rabbitholebench
git clone https://github.com/V-Sun/RaceJudge     # this repo

cd RaceJudge
python -m venv .venv
.venv/bin/pip install -e ../rabbitholebench -e ../ferret -e .
.venv/bin/python -c "import racejudge.race"       # import check
```

## Configuration (environment variables only)

| var | default | meaning |
|---|---|---|
| `RJ_CHECKPOINT_EVERY` | `5` | steps between checkpoints |
| `RJ_BUDGET_USD` | `0.50` | per-race budget cap |
| `RJ_LITELLM_BASE_URL` | — | LiteLLM gateway base url |
| `NEO4J_URI` / `NEO4J_USER` / `NEO4J_PASSWORD` | (ferret) | reused from `ferret.config` |
| `ROCKETRIDE_URI` / `ROCKETRIDE_AUTH` | (ferret) | reused from `ferret.config` |
| `RHB_MODEL` / `RHB_BASE_URL` / `RHB_API_KEY` | (rabbitholebench) | racer model/endpoint |

## License

MIT.
