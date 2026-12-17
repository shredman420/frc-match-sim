"""FRC 3v3 match simulation, parameter sweep, and Monte Carlo rollout engine."""

from engine.models import (
    Alliance,
    MacroAction,
    MatchPhase,
    MatchState,
    RobotProfile,
    RobotRuntime,
)
from engine.rollouts import (
    RolloutSummary,
    attach_deltas,
    bonus_rate_delta,
    evaluate_macro_rollouts,
    evaluate_rollout,
    score_delta,
    score_diff,
    sweep_parameter,
    win_rate_delta,
)
from engine.rules import DEFAULT_RULES, GameRules
from engine.simulator import (
    PolicyFn,
    compute_defense_slowdown,
    compute_phase,
    create_initial_state,
    default_policy,
    simulate_match,
    step_match,
)

__all__ = [
    "Alliance",
    "DEFAULT_RULES",
    "GameRules",
    "MacroAction",
    "MatchPhase",
    "MatchState",
    "PolicyFn",
    "RobotProfile",
    "RobotRuntime",
    "RolloutSummary",
    "attach_deltas",
    "bonus_rate_delta",
    "compute_defense_slowdown",
    "compute_phase",
    "create_initial_state",
    "default_policy",
    "evaluate_macro_rollouts",
    "evaluate_rollout",
    "score_delta",
    "score_diff",
    "simulate_match",
    "step_match",
    "sweep_parameter",
    "win_rate_delta",
]
