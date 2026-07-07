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

    # allocator judge backend: rocketride (HTTP verdict service) | local_llm
    # (a local vLLM OpenAI-compatible model) | rule (the built-in decide_locally).
    judge_backend: str = field(
        default_factory=lambda: _env("RJ_JUDGE_BACKEND", "rocketride")
    )
    judge_llm_url: str = field(
        default_factory=lambda: _env("RJ_JUDGE_LLM_URL", "http://localhost:8000/v1")
    )
    # Bearer token for the OpenAI-compatible judge gateway. In production this is the
    # rocketride.ai gateway key so every LLM call routes through our GPUs; defaults to
    # ROCKETRIDE_AUTH so pointing RJ_JUDGE_LLM_URL at rocketride.ai just works.
    judge_llm_auth: str = field(
        default_factory=lambda: _env("RJ_JUDGE_LLM_AUTH", _env("ROCKETRIDE_AUTH", ""))
    )
    judge_model: str = field(
        default_factory=lambda: _env("RJ_JUDGE_MODEL", "")
    )

    # allocator policy: "new" = graded progress + bounded immunity (post-completion
    # waste can lose immunity); "old" = binary progress + absolute progress immunity
    # (the pre-fix behavior, kept for A/B evaluation).
    policy: str = field(default_factory=lambda: _env("RJ_POLICY", "new"))


def load_config() -> RaceJudgeConfig:
    return RaceJudgeConfig()
