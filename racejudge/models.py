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
    status: str = "running"  # running | throttled | cut | done
    spent_usd: float = 0.0
    cost_saved_usd: float = 0.0
    progress: float = 0.0
    # provenance of the captured trace, used for spend/cost-saved math
    total_tokens: int = 0
    total_cost_usd: float = 0.0
    total_steps: int = 0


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
    # live handles the allocator needs; not part of the serialized state, so the
    # checkpoint_loop(race_state) signature stays single-arg.
    graph: object = field(default=None, repr=False)
    config: object = field(default=None, repr=False)
    # behavioral completion: racer_id -> the step at which the supervisor first
    # judged behavioral progress >= 0.9. Drives post-completion-waste under the
    # new policy (replaces the gold-file completion step).
    completion_step: dict[str, int] = field(default_factory=dict, repr=False)

    def funded(self) -> list[Racer]:
        return [r for r in self.racers if r.status not in ("cut",)]
