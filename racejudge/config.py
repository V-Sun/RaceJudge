"""RaceJudge settings — environment variables only, composed from the
subsystems it reuses so there is a single source of truth for each.

  - Neo4j and RocketRide come straight from ``ferret.config`` (one connection
    pattern, no fork).
  - The racers' model / endpoint / key come from RabbitHoleBench's ``RHB_*``
    vars via ``rabbitholebench.config``.
  - Only the RaceJudge-specific knobs (``RJ_*``) and the LiteLLM gateway url are
    defined here. Nothing endpoint-specific is hardcoded anywhere else.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

from ferret.config import Neo4jConfig, RocketRideConfig
from rabbitholebench.config import Config as RHBConfig
from rabbitholebench.config import load_config as load_rhb_config


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


@dataclass(frozen=True)
class RaceJudgeConfig:
    # reused subsystem configs — single source of truth, no second pattern
    neo4j: Neo4jConfig = field(default_factory=Neo4jConfig)
    rocketride: RocketRideConfig = field(default_factory=RocketRideConfig)
    rhb: RHBConfig = field(default_factory=load_rhb_config)

    # racejudge-specific knobs
    checkpoint_every: int = field(
        default_factory=lambda: int(_env("RJ_CHECKPOINT_EVERY", "5"))
    )
    budget_usd: float = field(
        default_factory=lambda: float(_env("RJ_BUDGET_USD", "0.50"))
    )
    litellm_base_url: str = field(
        default_factory=lambda: _env("RJ_LITELLM_BASE_URL", "")
    )


def load_config() -> RaceJudgeConfig:
    return RaceJudgeConfig()
