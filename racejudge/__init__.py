"""RaceJudge: budget-allocated agent races over RabbitHoleBench tasks.

Runs N candidate agents ("racers") on one task, ingests their traces into the
shared Ferret behavior graph as one Race, and reallocates budget at fixed
step checkpoints from graph-derived signals. Reuses Ferret's Neo4j client,
schema, and ingestion and RabbitHoleBench's task format and pristine scorer —
this package adds only the Race/Allocation layer.
"""

from __future__ import annotations

__version__ = "0.1.0"
