"""Deterministic-with-seed 3v3 FRC match simulation step loop."""

from __future__ import annotations

import random
from collections.abc import Callable, Sequence

from engine.models import (
    Alliance,
    MacroAction,
    MatchPhase,
    MatchState,
    RobotProfile,
    RobotRuntime,
)
from engine.rules import DEFAULT_RULES, GameRules

PolicyFn = Callable[[MatchState, RobotRuntime], MacroAction]


def compute_phase(time_elapsed: float, rules: GameRules) -> MatchPhase:
    """Return the :class:`MatchPhase` corresponding to ``time_elapsed``."""
    if time_elapsed < 0:
        return MatchPhase.AUTO
    if time_elapsed < rules.auto_duration:
        return MatchPhase.AUTO
    if time_elapsed < rules.teleop_end_time:
        return MatchPhase.TELEOP
    if time_elapsed < rules.total_duration:
        return MatchPhase.ENDGAME
    return MatchPhase.DONE


def create_initial_state(
    red_profiles: Sequence[RobotProfile],
    blue_profiles: Sequence[RobotProfile],
    rules: GameRules | None = None,
) -> MatchState:
    """Construct a fresh :class:`MatchState` from Red and Blue robot profiles."""
    if not red_profiles or not blue_profiles:
        raise ValueError("Both red_profiles and blue_profiles must be non-empty.")

    active_rules = rules if rules is not None else DEFAULT_RULES
    red_robots = [
        RobotRuntime(profile=p, current_action=p.default_macro) for p in red_profiles
    ]
    blue_robots = [
        RobotRuntime(profile=p, current_action=p.default_macro) for p in blue_profiles
    ]
    initial_phase = compute_phase(0.0, active_rules)
    return MatchState(
        red_robots=red_robots,
        blue_robots=blue_robots,
        rules=active_rules,
        time_elapsed=0.0,
        phase=initial_phase,
    )


def default_policy(state: MatchState, robot: RobotRuntime) -> MacroAction:
    """Baseline robot macro policy driven by phase and :class:`RobotProfile`.

    - Transitions to :attr:`MacroAction.IDLE` when the match is done or after the
      robot finishes its endgame climb/park.
    - Transitions to :attr:`MacroAction.START_ENDGAME` during Endgame once
      ``state.time_remaining <= robot.profile.endgame_trigger_remaining``.
    - Prevents playing defense during Auto when ``rules.defense_auto_allowed`` is
      ``False`` (falls back to :attr:`MacroAction.CYCLE_SCORE`).
    """
    if state.phase == MatchPhase.DONE:
        return MacroAction.IDLE

    if robot.endgame_completed:
        return MacroAction.IDLE

    if (
        state.phase == MatchPhase.ENDGAME
        and robot.profile.endgame_points > 0
        and state.time_remaining <= robot.profile.endgame_trigger_remaining
    ):
        return MacroAction.START_ENDGAME

    if (
        state.phase == MatchPhase.AUTO
        and robot.profile.default_macro == MacroAction.PLAY_DEFENSE
        and not state.rules.defense_auto_allowed
    ):
        return MacroAction.CYCLE_SCORE

    return robot.profile.default_macro


def compute_defense_slowdown(
    defenders: Sequence[RobotRuntime],
    target: RobotRuntime,
    state: MatchState,
) -> float:
    """Compute fractional cycle-speed slowdown in ``[0, max_defense_slowdown]``.

    Active opposing defenders each contribute
    ``defender.profile.defense_rating * rules.defense_slowdown_per_defender``.
    The combined pressure is mitigated by ``target.profile.defense_resistance``
    and capped at ``rules.max_defense_slowdown`` so cycling never stalls to zero.
    """
    if state.phase == MatchPhase.AUTO and not state.rules.defense_auto_allowed:
        return 0.0

    total_defense_rating = sum(
        d.profile.defense_rating
        for d in defenders
        if d.current_action == MacroAction.PLAY_DEFENSE
    )
    if total_defense_rating <= 0.0:
        return 0.0

    raw_slowdown = total_defense_rating * state.rules.defense_slowdown_per_defender
    mitigated = raw_slowdown * (1.0 - target.profile.defense_resistance)
    return max(0.0, min(state.rules.max_defense_slowdown, mitigated))


def _sample_cycle_duration(
    robot: RobotRuntime,
    phase: MatchPhase,
    rules: GameRules,
    rng: random.Random,
) -> float:
    """Sample the next cycle duration using bounded uniform jitter."""
    base = (
        robot.profile.effective_auto_cycle_time
        if phase == MatchPhase.AUTO
        else robot.profile.cycle_time
    )
    if rules.cycle_time_jitter <= 0.0:
        return max(rules.min_cycle_time, base)
    factor = 1.0 + rng.uniform(-rules.cycle_time_jitter, rules.cycle_time_jitter)
    return max(rules.min_cycle_time, base * factor)


def _step_robot(
    robot: RobotRuntime,
    alliance: Alliance,
    opponents: Sequence[RobotRuntime],
    state: MatchState,
    step_dt: float,
    rng: random.Random,
) -> None:
    """Advance a single robot by ``step_dt`` seconds."""
    action = robot.current_action
    rules = state.rules

    if action == MacroAction.IDLE:
        return

    if action == MacroAction.PLAY_DEFENSE:
        robot.time_defending += step_dt
        return

    if action == MacroAction.START_ENDGAME:
        if robot.endgame_completed:
            return
        robot.endgame_progress += step_dt
        if robot.endgame_progress >= robot.profile.endgame_time:
            robot.endgame_attempted = True
            robot.endgame_completed = True
            if rng.random() <= robot.profile.endgame_reliability:
                robot.endgame_succeeded = True
                pts = max(0.0, robot.profile.endgame_points)
                robot.points_contributed += pts
                if alliance == Alliance.RED:
                    state.red_score += pts
                    state.red_endgame_score += pts
                else:
                    state.blue_score += pts
                    state.blue_endgame_score += pts
        return

    if action == MacroAction.CYCLE_SCORE:
        if robot.target_cycle_duration <= 0.0:
            robot.target_cycle_duration = _sample_cycle_duration(
                robot, state.phase, rules, rng
            )

        slowdown = compute_defense_slowdown(opponents, robot, state)
        effective_dt = step_dt * (1.0 - slowdown)
        robot.cycle_progress += effective_dt

        while robot.cycle_progress >= robot.target_cycle_duration:
            robot.cycle_progress -= robot.target_cycle_duration
            robot.cycles_completed += 1
            if rng.random() <= robot.profile.score_accuracy:
                robot.cycles_scored += 1
                pts = (
                    rules.auto_cycle_points
                    if state.phase == MatchPhase.AUTO
                    else rules.teleop_cycle_points
                )
                pts = max(0.0, pts)
                robot.points_contributed += pts
                if alliance == Alliance.RED:
                    state.red_score += pts
                    state.red_cycles_scored += 1
                else:
                    state.blue_score += pts
                    state.blue_cycles_scored += 1

            robot.target_cycle_duration = _sample_cycle_duration(
                robot, state.phase, rules, rng
            )


def update_bonuses(state: MatchState) -> None:
    """Evaluate alliance bonus/RP thresholds and award any configured bonus points."""
    rules = state.rules

    if not state.red_scoring_bonus and state.red_cycles_scored >= rules.scoring_bonus_cycles:
        state.red_scoring_bonus = True
        state.red_score += max(0.0, rules.scoring_bonus_match_points)

    if not state.blue_scoring_bonus and state.blue_cycles_scored >= rules.scoring_bonus_cycles:
        state.blue_scoring_bonus = True
        state.blue_score += max(0.0, rules.scoring_bonus_match_points)

    if not state.red_endgame_bonus and state.red_endgame_score >= rules.endgame_bonus_points:
        state.red_endgame_bonus = True
        state.red_score += max(0.0, rules.endgame_bonus_match_points)

    if not state.blue_endgame_bonus and state.blue_endgame_score >= rules.endgame_bonus_points:
        state.blue_endgame_bonus = True
        state.blue_score += max(0.0, rules.endgame_bonus_match_points)


def step_match(
    state: MatchState,
    rng: random.Random,
    dt: float | None = None,
    red_policy: PolicyFn | None = None,
    blue_policy: PolicyFn | None = None,
) -> MatchState:
    """Advance ``state`` by one simulation step and return the mutated state.

    Once ``state.phase == MatchPhase.DONE``, subsequent calls are safe no-ops.
    """
    if state.phase == MatchPhase.DONE:
        return state

    step_size = state.rules.dt if dt is None else dt
    if step_size <= 0:
        raise ValueError(f"dt must be strictly positive, got {step_size}")

    step_dt = min(step_size, state.time_remaining)
    if step_dt <= 0.0:
        state.time_elapsed = state.total_duration
        state.phase = MatchPhase.DONE
        return state

    active_red_policy = red_policy if red_policy is not None else default_policy
    active_blue_policy = blue_policy if blue_policy is not None else default_policy

    # Choose all robot actions simultaneously before applying effects.
    for robot in state.red_robots:
        robot.current_action = active_red_policy(state, robot)
    for robot in state.blue_robots:
        robot.current_action = active_blue_policy(state, robot)

    # Advance both alliances using the simultaneously chosen actions.
    for robot in state.red_robots:
        _step_robot(robot, Alliance.RED, state.blue_robots, state, step_dt, rng)
    for robot in state.blue_robots:
        _step_robot(robot, Alliance.BLUE, state.red_robots, state, step_dt, rng)

    state.time_elapsed = min(state.total_duration, state.time_elapsed + step_dt)
    if state.total_duration - state.time_elapsed < 1e-9:
        state.time_elapsed = state.total_duration

    state.phase = compute_phase(state.time_elapsed, state.rules)
    update_bonuses(state)

    # Guard non-negative score invariants.
    state.red_score = max(0.0, state.red_score)
    state.blue_score = max(0.0, state.blue_score)
    return state


def simulate_match(
    red_profiles: Sequence[RobotProfile],
    blue_profiles: Sequence[RobotProfile],
    seed: int = 42,
    rules: GameRules | None = None,
    red_policy: PolicyFn | None = None,
    blue_policy: PolicyFn | None = None,
) -> MatchState:
    """Run a complete 3v3 match from ``t = 0`` to ``MatchPhase.DONE``.

    Results are fully deterministic for a fixed ``seed`` and input configuration.
    """
    rng = random.Random(seed)
    state = create_initial_state(red_profiles, blue_profiles, rules=rules)
    while not state.is_done:
        step_match(
            state=state,
            rng=rng,
            red_policy=red_policy,
            blue_policy=blue_policy,
        )
    return state
