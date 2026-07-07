"""Plain dataclasses for one race: the racers, the checkpoint cursor, an
allocation decision, and the mutable state threaded through the loop."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class Racer:
    id: str
    name: str
    model: str
    virtual_key: str
    status: str = "running"  # running | paused | killed | done
    spent_usd: float = 0.0


@dataclass
class Checkpoint:
    index: int


@dataclass
class AllocationDecision:
    agent_id: str
    action: str  # continue | pause | boost | kill
    reason: str
    evidence: dict[str, Any] = field(default_factory=dict)


@dataclass
class RaceState:
    race_id: str
    task_id: str
    racers: list[Racer] = field(default_factory=list)
    checkpoint: Checkpoint = field(default_factory=lambda: Checkpoint(0))
    decisions: list[AllocationDecision] = field(default_factory=list)
