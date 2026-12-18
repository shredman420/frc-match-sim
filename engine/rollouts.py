"""Monte Carlo rollout evaluator, parameter sweep, and impact delta helpers."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from enum import Enum
from typing import Any

from engine.models import Alliance, MacroAction, MatchState, RobotProfile, RobotRuntime
from engine.rules import DEFAULT_RULES, GameRules
from engine.simulator import PolicyFn, default_policy, simulate_match


class OptimizationMode(str, Enum):
    """Strategic ranking lens for lever impact and verdicts.

    - ``balanced``: Blended early-season weighting (win rate, points, bonus RP).
    - ``quals_rp``: Optimizes Qualification Ranking Points (2 RP/win + 1 RP/scoring
      bonus + 1 RP/endgame bonus). Penalizes strategies that win matches by
      sacrificing bonus RPs.
    - ``elims_win``: Optimizes Elimination/Playoff match wins and score margin
      (bonus RPs are ignored since they do not apply in playoffs).
    """

    BALANCED = "balanced"
    QUALS_RP = "quals_rp"
    ELIMS_WIN = "elims_win"

    @classmethod
    def from_str(cls, value: str) -> OptimizationMode:
        """Parse a case-insensitive optimization mode string."""
        normalized = value.strip().lower().replace("-", "_").replace(" ", "_")
        aliases = {
            "balanced": cls.BALANCED,
            "default": cls.BALANCED,
            "quals": cls.QUALS_RP,
            "quals_rp": cls.QUALS_RP,
            "qual_rp": cls.QUALS_RP,
            "rp": cls.QUALS_RP,
            "elims": cls.ELIMS_WIN,
            "elims_win": cls.ELIMS_WIN,
            "playoffs": cls.ELIMS_WIN,
            "win": cls.ELIMS_WIN,
        }
        if normalized not in aliases:
            valid = ", ".join(m.value for m in cls)
            raise ValueError(f"Unknown optimization mode {value!r}; expected one of: {valid}")
        return aliases[normalized]


@dataclass(frozen=True)
class RolloutSummary:
    """Aggregated statistics across a Monte Carlo batch of simulated matches."""

    label: str
    experiment_type: str
    parameter_name: str
    parameter_value: Any
    n_matches: int
    base_seed: int
    red_win_rate: float
    blue_win_rate: float
    tie_rate: float
    avg_red_score: float
    avg_blue_score: float
    avg_score_diff: float
    red_scoring_bonus_rate: float
    red_endgame_bonus_rate: float
    red_bonus_rate: float
    win_rate_delta: float = 0.0
    score_delta: float = 0.0
    bonus_rate_delta: float = 0.0
    score_diff_delta: float = 0.0
    endgame_bonus_rate_delta: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        """Serialize summary fields into a flat dictionary for CSV/Sheets export."""
        return asdict(self)


def score_diff(red_score: float, blue_score: float) -> float:
    """Return alliance score margin (``red_score - blue_score``)."""
    return red_score - blue_score


def win_rate_delta(candidate: RolloutSummary, baseline: RolloutSummary) -> float:
    """Return change in Red win rate relative to ``baseline``."""
    return candidate.red_win_rate - baseline.red_win_rate


def score_delta(candidate: RolloutSummary, baseline: RolloutSummary) -> float:
    """Return change in average Red score relative to ``baseline``."""
    return candidate.avg_red_score - baseline.avg_red_score


def bonus_rate_delta(candidate: RolloutSummary, baseline: RolloutSummary) -> float:
    """Return change in Red primary bonus rate relative to ``baseline``."""
    return candidate.red_bonus_rate - baseline.red_bonus_rate


def expected_rp_delta(summary: RolloutSummary) -> float:
    """Estimate expected Qualification Ranking Point delta per match.

    Standard FRC qualification RP model:
    - +2.0 RP for a match win
    - +1.0 RP for the scoring bonus threshold
    - +1.0 RP for the endgame bonus threshold
    """
    return (
        (2.0 * summary.win_rate_delta)
        + summary.bonus_rate_delta
        + summary.endgame_bonus_rate_delta
    )


def compute_impact_score(
    summary: RolloutSummary,
    mode: OptimizationMode | str = OptimizationMode.BALANCED,
) -> float:
    """Compute a lever impact score under the requested strategic lens.

    - ``balanced``: ``100 * dWin + 1.0 * dPts + 40 * dBon``
    - ``quals_rp``: ``50 * expected_rp_delta + 0.5 * dPts`` (heavily rewards
      scoring/endgame RP preservation alongside wins)
    - ``elims_win``: ``150 * dWin + 1.5 * dScoreDiff`` (pure win probability and
      match margin; ignores qualification RP thresholds)
    """
    active_mode = OptimizationMode.from_str(mode) if isinstance(mode, str) else mode

    if active_mode == OptimizationMode.QUALS_RP:
        rp_gain = expected_rp_delta(summary)
        return round((rp_gain * 50.0) + (summary.score_delta * 0.5), 3)

    if active_mode == OptimizationMode.ELIMS_WIN:
        return round((summary.win_rate_delta * 150.0) + (summary.score_diff_delta * 1.5), 3)

    return round(
        (summary.win_rate_delta * 100.0)
        + summary.score_delta
        + (summary.bonus_rate_delta * 40.0),
        3,
    )


def classify_verdict(
    summary: RolloutSummary,
    mode: OptimizationMode | str = OptimizationMode.BALANCED,
) -> str:
    """Assign a human-readable priority verdict under ``mode``."""
    active_mode = OptimizationMode.from_str(mode) if isinstance(mode, str) else mode

    if active_mode == OptimizationMode.QUALS_RP:
        rp_gain = expected_rp_delta(summary)
        if rp_gain >= 0.30 or (summary.win_rate_delta >= 0.10 and summary.bonus_rate_delta >= 0.0):
            return "HIGH PRIORITY"
        if rp_gain >= 0.10:
            return "MODERATE LEVER"
        if rp_gain <= -0.20:
            return "AVOID / REGRESSION"
        return "NEUTRAL / MONITOR"

    if active_mode == OptimizationMode.ELIMS_WIN:
        if summary.win_rate_delta >= 0.10 or summary.score_diff_delta >= 12.0:
            return "HIGH PRIORITY"
        if summary.win_rate_delta >= 0.04 or summary.score_diff_delta >= 5.0:
            return "MODERATE LEVER"
        if summary.win_rate_delta <= -0.05 or summary.score_diff_delta <= -8.0:
            return "AVOID / REGRESSION"
        return "NEUTRAL / MONITOR"

    if (
        summary.win_rate_delta >= 0.08
        or summary.score_delta >= 12.0
        or summary.bonus_rate_delta >= 0.15
    ):
        return "HIGH PRIORITY"
    if (
        summary.win_rate_delta >= 0.03
        or summary.score_delta >= 5.0
        or summary.bonus_rate_delta >= 0.05
    ):
        return "MODERATE LEVER"
    if summary.win_rate_delta <= -0.05 or summary.score_delta <= -8.0:
        return "AVOID / REGRESSION"
    return "NEUTRAL / MONITOR"


def attach_deltas(
    results: Sequence[RolloutSummary],
    baseline: RolloutSummary,
) -> list[RolloutSummary]:
    """Return copies of ``results`` with delta fields populated against ``baseline``."""
    enriched: list[RolloutSummary] = []
    for item in results:
        enriched.append(
            replace(
                item,
                win_rate_delta=win_rate_delta(item, baseline),
                score_delta=score_delta(item, baseline),
                bonus_rate_delta=bonus_rate_delta(item, baseline),
                score_diff_delta=item.avg_score_diff - baseline.avg_score_diff,
                endgame_bonus_rate_delta=(
                    item.red_endgame_bonus_rate - baseline.red_endgame_bonus_rate
                ),
            )
        )
    return enriched


def evaluate_rollout(
    red_profiles: Sequence[RobotProfile],
    blue_profiles: Sequence[RobotProfile],
    *,
    label: str,
    experiment_type: str = "rollout",
    parameter_name: str = "",
    parameter_value: Any = "",
    n_matches: int = 200,
    base_seed: int = 1000,
    rules: GameRules | None = None,
    red_policy: PolicyFn | None = None,
    blue_policy: PolicyFn | None = None,
) -> RolloutSummary:
    """Run ``n_matches`` seeded matches and aggregate alliance performance metrics."""
    if n_matches <= 0:
        raise ValueError(f"n_matches must be > 0, got {n_matches}")

    red_wins = 0
    blue_wins = 0
    ties = 0
    total_red_score = 0.0
    total_blue_score = 0.0
    total_diff = 0.0
    red_scoring_bonuses = 0
    red_endgame_bonuses = 0

    for idx in range(n_matches):
        final_state = simulate_match(
            red_profiles=red_profiles,
            blue_profiles=blue_profiles,
            seed=base_seed + idx,
            rules=rules,
            red_policy=red_policy,
            blue_policy=blue_policy,
        )
        winner = final_state.winner
        if winner == Alliance.RED.value:
            red_wins += 1
        elif winner == Alliance.BLUE.value:
            blue_wins += 1
        else:
            ties += 1

        total_red_score += final_state.red_score
        total_blue_score += final_state.blue_score
        total_diff += score_diff(final_state.red_score, final_state.blue_score)
        if final_state.red_scoring_bonus:
            red_scoring_bonuses += 1
        if final_state.red_endgame_bonus:
            red_endgame_bonuses += 1

    inv_n = 1.0 / n_matches
    scoring_bonus_rate = red_scoring_bonuses * inv_n
    endgame_bonus_rate = red_endgame_bonuses * inv_n

    return RolloutSummary(
        label=label,
        experiment_type=experiment_type,
        parameter_name=parameter_name,
        parameter_value=parameter_value,
        n_matches=n_matches,
        base_seed=base_seed,
        red_win_rate=red_wins * inv_n,
        blue_win_rate=blue_wins * inv_n,
        tie_rate=ties * inv_n,
        avg_red_score=total_red_score * inv_n,
        avg_blue_score=total_blue_score * inv_n,
        avg_score_diff=total_diff * inv_n,
        red_scoring_bonus_rate=scoring_bonus_rate,
        red_endgame_bonus_rate=endgame_bonus_rate,
        red_bonus_rate=scoring_bonus_rate,
    )


def _policy_from_macros(macros: Sequence[MacroAction]) -> PolicyFn:
    """Create a policy overriding each robot's default macro by alliance slot index."""

    def _slot_policy(state: MatchState, robot: RobotRuntime) -> MacroAction:
        slot_index = next(
            (i for i, r in enumerate(state.red_robots) if r is robot),
            None,
        )
        if slot_index is None or slot_index >= len(macros):
            return default_policy(state, robot)

        override_macro = macros[slot_index]
        # Respect endgame & done transitions unless the override is IDLE.
        if override_macro == MacroAction.IDLE:
            return MacroAction.IDLE
        base_action = default_policy(state, robot)
        if base_action in (MacroAction.START_ENDGAME, MacroAction.IDLE):
            return base_action
        if (
            state.phase.value == "auto"
            and override_macro == MacroAction.PLAY_DEFENSE
            and not state.rules.defense_auto_allowed
        ):
            return MacroAction.CYCLE_SCORE
        return override_macro

    return _slot_policy


def evaluate_macro_rollouts(
    red_profiles: Sequence[RobotProfile],
    blue_profiles: Sequence[RobotProfile],
    macro_scenarios: Mapping[str, PolicyFn | Sequence[MacroAction]],
    *,
    n_matches: int = 200,
    base_seed: int = 1000,
    rules: GameRules | None = None,
    baseline_label: str | None = None,
    blue_policy: PolicyFn | None = None,
) -> list[RolloutSummary]:
    """Compare Red alliance macro strategies over paired Monte Carlo seeds.

    Each scenario in ``macro_scenarios`` maps a strategy label to either a
    custom :data:`PolicyFn` or a sequence of :class:`MacroAction` values (one
    per Red robot slot). Every scenario uses the same ``base_seed`` sequence for
    variance reduction (common random numbers).
    """
    if not macro_scenarios:
        raise ValueError("macro_scenarios must contain at least one scenario.")

    raw_results: list[RolloutSummary] = []
    for label, spec in macro_scenarios.items():
        if callable(spec):
            policy: PolicyFn = spec
            param_val: Any = label
        else:
            policy = _policy_from_macros(spec)
            param_val = ",".join(m.value for m in spec)

        summary = evaluate_rollout(
            red_profiles=red_profiles,
            blue_profiles=blue_profiles,
            label=label,
            experiment_type="macro_rollout",
            parameter_name="macro_strategy",
            parameter_value=param_val,
            n_matches=n_matches,
            base_seed=base_seed,
            rules=rules,
            red_policy=policy,
            blue_policy=blue_policy,
        )
        raw_results.append(summary)

    baseline = raw_results[0]
    if baseline_label is not None:
        matched = [r for r in raw_results if r.label == baseline_label]
        if not matched:
            raise ValueError(f"baseline_label {baseline_label!r} not found in macro_scenarios.")
        baseline = matched[0]

    return attach_deltas(raw_results, baseline)


def sweep_parameter(
    red_profiles: Sequence[RobotProfile],
    blue_profiles: Sequence[RobotProfile],
    parameter_name: str,
    values: Sequence[Any],
    *,
    robot_indices: Sequence[int] = (0,),
    n_matches: int = 200,
    base_seed: int = 2000,
    rules: GameRules | None = None,
    baseline_value: Any | None = None,
    red_policy: PolicyFn | None = None,
    blue_policy: PolicyFn | None = None,
) -> list[RolloutSummary]:
    """Sweep a single :class:`RobotProfile` or ``rules.<field>`` parameter.

    Args:
        red_profiles: Baseline Red alliance robot profiles (never mutated).
        blue_profiles: Opponent Blue alliance robot profiles.
        parameter_name: Field name on :class:`RobotProfile` (e.g., ``"cycle_time"``)
            or ``"rules.<field>"`` for a :class:`GameRules` attribute.
        values: Ordered parameter values to evaluate.
        robot_indices: Indices of Red robots receiving the swept parameter value.
        n_matches: Monte Carlo matches per sweep point.
        base_seed: Starting RNG seed shared across sweep points (common random numbers).
        rules: Optional :class:`GameRules` instance.
        baseline_value: Value in ``values`` used as the reference for delta calculations
            (defaults to ``values[0]`` if not provided).
        red_policy: Optional custom Red policy.
        blue_policy: Optional custom Blue policy.

    Returns:
        List of :class:`RolloutSummary` objects with deltas populated relative to baseline.
    """
    if not values:
        raise ValueError("values must be non-empty.")

    active_rules = rules if rules is not None else DEFAULT_RULES
    is_rule_param = parameter_name.startswith("rules.")
    field_name = parameter_name.split(".", 1)[1] if is_rule_param else parameter_name

    if not is_rule_param:
        for idx in robot_indices:
            if idx < 0 or idx >= len(red_profiles):
                raise IndexError(f"robot index {idx} out of range for {len(red_profiles)} robots.")

    raw_results: list[RolloutSummary] = []
    for val in values:
        if is_rule_param:
            if not hasattr(active_rules, field_name):
                raise ValueError(f"Unknown GameRules field: {field_name!r}")
            run_rules = replace(active_rules, **{field_name: val})
            run_red = list(red_profiles)
        else:
            if not hasattr(red_profiles[0], field_name):
                raise ValueError(f"Unknown RobotProfile field: {field_name!r}")
            run_rules = active_rules
            run_red = [
                replace(profile, **{field_name: val}) if idx in robot_indices else profile
                for idx, profile in enumerate(red_profiles)
            ]

        label = f"{parameter_name}={val}"
        summary = evaluate_rollout(
            red_profiles=run_red,
            blue_profiles=blue_profiles,
            label=label,
            experiment_type="parameter_sweep",
            parameter_name=parameter_name,
            parameter_value=val,
            n_matches=n_matches,
            base_seed=base_seed,
            rules=run_rules,
            red_policy=red_policy,
            blue_policy=blue_policy,
        )
        raw_results.append(summary)

    baseline = raw_results[0]
    if baseline_value is not None:
        matched = [r for r in raw_results if r.parameter_value == baseline_value]
        if not matched:
            raise ValueError(f"baseline_value {baseline_value!r} not found in values.")
        baseline = matched[0]

    return attach_deltas(raw_results, baseline)
