"""Checkpoint allocator (STUB).

Runs every ``RJ_CHECKPOINT_EVERY`` steps and reallocates budget across racers
from graph-derived signals. The body is intentionally unimplemented — only the
five-step structure is sketched below. Do not fill this in yet.
"""

from __future__ import annotations

from .models import RaceState


def checkpoint_loop(race_state: RaceState) -> None:
    """Advance the race by one checkpoint. NOT YET IMPLEMENTED."""
    # TODO(1): gather signals per racer at race_state.checkpoint —
    #          signals.thrash_count / off_task_files / spend_so_far.
    # TODO(2): call RocketRide with the signal bundle -> list[AllocationDecision].
    # TODO(3): apply decisions to race_state.racers (pause/boost/kill; update spent_usd).
    # TODO(4): write an Allocation node per decision, linked to Race + Agent +
    #          checkpoint (ingest.RACE_CONSTRAINTS defines the label).
    # TODO(5): emit a race-state update for the eventual stream/UI.
    raise NotImplementedError("allocator body not implemented yet")
