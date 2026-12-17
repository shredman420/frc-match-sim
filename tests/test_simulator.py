"""Comprehensive pytest suite for the FRC 3v3 simulation & rollout engine."""

from __future__ import annotations

import csv
import random
from pathlib import Path

import pytest

from engine.models import Alliance, MacroAction, MatchPhase, RobotProfile
from engine.rollouts import (
    RolloutSummary,
    attach_deltas,
    bonus_rate_delta,
    evaluate_macro_rollouts,
    score_delta,
    score_diff,
    sweep_parameter,
    win_rate_delta,
)
from engine.rules import GameRules
from engine.sheets_logger import (
    RUN_TABLE_HEADERS,
    build_lever_tracker_rows,
    build_run_sheet_rows,
    classify_verdict,
    log_run_to_sheets,
)
from engine.simulator import (
    compute_defense_slowdown,
    compute_phase,
    create_initial_state,
    simulate_match,
    step_match,
)
from experiments.kickoff_analysis import (
    DEFAULT_MACRO_BASELINE,
    build_default_alliances,
    run_kickoff_analysis,
)


def _sample_alliances() -> tuple[list[RobotProfile], list[RobotProfile]]:
    return build_default_alliances()


def test_phase_transitions_and_done_bounds() -> None:
    """Verify match progresses cleanly through auto -> teleop -> endgame -> done."""
    rules = GameRules(auto_duration=15.0, teleop_duration=115.0, endgame_duration=20.0, dt=1.0)
    red, blue = _sample_alliances()
    state = create_initial_state(red, blue, rules=rules)
    rng = random.Random(123)

    assert state.phase == MatchPhase.AUTO
    seen_phases: list[MatchPhase] = [state.phase]

    while not state.is_done:
        step_match(state, rng)
        if state.phase != seen_phases[-1]:
            seen_phases.append(state.phase)

    assert seen_phases == [
        MatchPhase.AUTO,
        MatchPhase.TELEOP,
        MatchPhase.ENDGAME,
        MatchPhase.DONE,
    ]
    assert state.time_elapsed == pytest.approx(rules.total_duration)
    assert state.time_remaining == pytest.approx(0.0)

    # Stepping again after DONE must be a safe no-op.
    red_score_before = state.red_score
    blue_score_before = state.blue_score
    step_match(state, rng)
    assert state.phase == MatchPhase.DONE
    assert state.time_elapsed == pytest.approx(rules.total_duration)
    assert state.red_score == red_score_before
    assert state.blue_score == blue_score_before


def test_compute_phase_boundaries() -> None:
    """Verify exact phase boundary transitions."""
    rules = GameRules(auto_duration=15.0, teleop_duration=115.0, endgame_duration=20.0)
    assert compute_phase(0.0, rules) == MatchPhase.AUTO
    assert compute_phase(14.99, rules) == MatchPhase.AUTO
    assert compute_phase(15.0, rules) == MatchPhase.TELEOP
    assert compute_phase(129.99, rules) == MatchPhase.TELEOP
    assert compute_phase(130.0, rules) == MatchPhase.ENDGAME
    assert compute_phase(149.99, rules) == MatchPhase.ENDGAME
    assert compute_phase(150.0, rules) == MatchPhase.DONE
    assert compute_phase(200.0, rules) == MatchPhase.DONE


def test_seeded_determinism() -> None:
    """Identical seeds must yield identical match states; different seeds vary."""
    red, blue = _sample_alliances()

    run_a = simulate_match(red, blue, seed=999)
    run_b = simulate_match(red, blue, seed=999)

    assert run_a.red_score == run_b.red_score
    assert run_a.blue_score == run_b.blue_score
    assert run_a.red_cycles_scored == run_b.red_cycles_scored
    assert run_a.blue_cycles_scored == run_b.blue_cycles_scored
    assert run_a.red_scoring_bonus == run_b.red_scoring_bonus
    assert run_a.red_endgame_bonus == run_b.red_endgame_bonus
    assert [r.points_contributed for r in run_a.red_robots] == [
        r.points_contributed for r in run_b.red_robots
    ]

    # Across a batch of seeds, stochasticity should produce at least two distinct outcomes.
    distinct_scores = {
        (simulate_match(red, blue, seed=s).red_score, simulate_match(red, blue, seed=s).blue_score)
        for s in range(10, 25)
    }
    assert len(distinct_scores) > 1


def test_defense_slowdown_and_caps() -> None:
    """Active defenders reduce opponent scoring rate and respect slowdown caps."""
    rules = GameRules(
        defense_slowdown_per_defender=0.30,
        max_defense_slowdown=0.60,
        cycle_time_jitter=0.0,
    )
    red_clean = [
        RobotProfile(
            robot_id=f"r{i}",
            alliance=Alliance.RED,
            cycle_time=10.0,
            score_accuracy=1.0,
            endgame_points=0.0,
            default_macro=MacroAction.CYCLE_SCORE,
        )
        for i in range(3)
    ]
    blue_no_def = [
        RobotProfile(
            robot_id=f"b{i}",
            alliance=Alliance.BLUE,
            cycle_time=10.0,
            score_accuracy=1.0,
            endgame_points=0.0,
            default_macro=MacroAction.CYCLE_SCORE,
        )
        for i in range(3)
    ]
    blue_with_def = [
        blue_no_def[0],
        blue_no_def[1],
        RobotProfile(
            robot_id="b_def",
            alliance=Alliance.BLUE,
            cycle_time=10.0,
            score_accuracy=1.0,
            endgame_points=0.0,
            defense_rating=1.0,
            default_macro=MacroAction.PLAY_DEFENSE,
        ),
    ]

    state_clean = simulate_match(red_clean, blue_no_def, seed=7, rules=rules)
    state_defended = simulate_match(red_clean, blue_with_def, seed=7, rules=rules)

    assert state_defended.red_cycles_scored < state_clean.red_cycles_scored
    assert state_defended.red_score < state_clean.red_score

    # Verify slowdown cap with 3 heavy defenders during teleop.
    heavy_defenders = [
        RobotProfile(
            robot_id=f"bd{i}",
            alliance=Alliance.BLUE,
            defense_rating=1.5,
            default_macro=MacroAction.PLAY_DEFENSE,
        )
        for i in range(3)
    ]
    st = create_initial_state(red_clean, heavy_defenders, rules=rules)
    st.phase = MatchPhase.TELEOP
    slowdown = compute_defense_slowdown(st.blue_robots, st.red_robots[0], st)
    assert slowdown == pytest.approx(rules.max_defense_slowdown)

    # Verify defense is inactive during Auto when defense_auto_allowed=False.
    st.phase = MatchPhase.AUTO
    assert compute_defense_slowdown(st.blue_robots, st.red_robots[0], st) == pytest.approx(0.0)


def test_bonus_triggers_and_optional_bonus_points() -> None:
    """Verify scoring and endgame bonus thresholds flip flags and award optional points once."""
    rules = GameRules(
        scoring_bonus_cycles=5,
        endgame_bonus_points=18.0,
        scoring_bonus_match_points=10.0,
        endgame_bonus_match_points=5.0,
        cycle_time_jitter=0.0,
    )
    red_strong = [
        RobotProfile(
            robot_id=f"r{i}",
            alliance=Alliance.RED,
            cycle_time=10.0,
            score_accuracy=1.0,
            endgame_time=5.0,
            endgame_points=10.0,
            endgame_reliability=1.0,
            endgame_trigger_remaining=15.0,
        )
        for i in range(3)
    ]
    blue_idle = [
        RobotProfile(
            robot_id=f"b{i}",
            alliance=Alliance.BLUE,
            cycle_time=20.0,
            score_accuracy=0.0,
            endgame_points=0.0,
            default_macro=MacroAction.IDLE,
        )
        for i in range(3)
    ]

    final_state = simulate_match(red_strong, blue_idle, seed=1, rules=rules)

    assert final_state.red_cycles_scored >= 5
    assert final_state.red_scoring_bonus is True
    assert final_state.red_bonus_achieved is True
    assert final_state.red_endgame_score == pytest.approx(30.0)
    assert final_state.red_endgame_bonus is True

    # Blue did nothing so bonuses must remain False.
    assert final_state.blue_scoring_bonus is False
    assert final_state.blue_endgame_bonus is False
    assert final_state.blue_score == pytest.approx(0.0)

    # Verify bonus match points were added once (10 + 5 = 15 above robot point sum).
    robot_points_sum = sum(r.points_contributed for r in final_state.red_robots)
    assert final_state.red_score == pytest.approx(robot_points_sum + 15.0)


def test_non_negative_scores_and_time_bounds() -> None:
    """Scores and timestamps must remain non-negative and within match bounds."""
    red, blue = _sample_alliances()
    rules = GameRules(dt=0.7)  # Non-dividing dt to test clamping at end of match

    for seed in range(20):
        state = create_initial_state(red, blue, rules=rules)
        rng = random.Random(seed)
        while not state.is_done:
            step_match(state, rng)
            assert 0.0 <= state.time_elapsed <= rules.total_duration
            assert 0.0 <= state.time_remaining <= rules.total_duration
            assert state.red_score >= 0.0
            assert state.blue_score >= 0.0
            assert state.red_endgame_score >= 0.0
            assert state.blue_endgame_score >= 0.0
        assert state.time_elapsed == pytest.approx(rules.total_duration)


def test_delta_helpers_and_rollout_evaluation() -> None:
    """Verify win_rate_delta, score_delta, bonus_rate_delta, score_diff, and sweeps."""
    baseline = RolloutSummary(
        label="base",
        experiment_type="parameter_sweep",
        parameter_name="cycle_time",
        parameter_value=10.0,
        n_matches=100,
        base_seed=1,
        red_win_rate=0.50,
        blue_win_rate=0.48,
        tie_rate=0.02,
        avg_red_score=100.0,
        avg_blue_score=98.0,
        avg_score_diff=score_diff(100.0, 98.0),
        red_scoring_bonus_rate=0.40,
        red_endgame_bonus_rate=0.70,
        red_bonus_rate=0.40,
    )
    improved = RolloutSummary(
        label="fast",
        experiment_type="parameter_sweep",
        parameter_name="cycle_time",
        parameter_value=7.0,
        n_matches=100,
        base_seed=1,
        red_win_rate=0.75,
        blue_win_rate=0.25,
        tie_rate=0.00,
        avg_red_score=122.5,
        avg_blue_score=98.0,
        avg_score_diff=score_diff(122.5, 98.0),
        red_scoring_bonus_rate=0.65,
        red_endgame_bonus_rate=0.70,
        red_bonus_rate=0.65,
    )

    assert score_diff(122.5, 98.0) == pytest.approx(24.5)
    assert win_rate_delta(improved, baseline) == pytest.approx(0.25)
    assert score_delta(improved, baseline) == pytest.approx(22.5)
    assert bonus_rate_delta(improved, baseline) == pytest.approx(0.25)

    attached = attach_deltas([baseline, improved], baseline)
    assert attached[0].win_rate_delta == pytest.approx(0.0)
    assert attached[1].win_rate_delta == pytest.approx(0.25)
    assert attached[1].score_delta == pytest.approx(22.5)
    assert attached[1].bonus_rate_delta == pytest.approx(0.25)
    assert attached[1].score_diff_delta == pytest.approx(22.5)

    # Integration check on sweep_parameter and evaluate_macro_rollouts.
    red, blue = _sample_alliances()
    sweep = sweep_parameter(
        red,
        blue,
        parameter_name="cycle_time",
        values=[12.0, 10.0, 6.0],
        n_matches=40,
        base_seed=500,
        baseline_value=10.0,
    )
    assert len(sweep) == 3
    assert sweep[1].win_rate_delta == pytest.approx(0.0)
    # Faster cycle time (6.0s) should outperform slower cycle time (12.0s).
    assert sweep[2].avg_red_score > sweep[0].avg_red_score
    assert sweep[2].score_delta > 0.0

    macros = evaluate_macro_rollouts(
        red,
        blue,
        macro_scenarios={
            "all_cycle": (MacroAction.CYCLE_SCORE, MacroAction.CYCLE_SCORE, MacroAction.CYCLE_SCORE),
            "one_def": (MacroAction.CYCLE_SCORE, MacroAction.CYCLE_SCORE, MacroAction.PLAY_DEFENSE),
        },
        n_matches=40,
        base_seed=600,
        baseline_label="all_cycle",
    )
    assert len(macros) == 2
    assert macros[0].win_rate_delta == pytest.approx(0.0)


def test_csv_generation_and_kickoff_runner(tmp_path: Path) -> None:
    """Verify kickoff_analysis writes expected CSV headers and rows with clean Sheets fallback."""
    output = run_kickoff_analysis(
        n_matches=20,
        base_seed=2026,
        output_dir=tmp_path,
        cycle_times=(12.0, 10.0, 7.0),
        cycle_baseline=10.0,
        generate_chart=False,
        upload_to_sheets=True,
        env={},  # Explicitly empty env to verify graceful fallback
    )

    assert output.csv_path.is_file()
    assert output.sheets_result.uploaded is False
    assert output.sheets_result.skipped is True
    assert "SPREADSHEET_ID" in output.sheets_result.reason

    with output.csv_path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        assert reader.fieldnames == RUN_TABLE_HEADERS
        rows = list(reader)

    expected_rows = len(output.sweep_results) + len(output.macro_results)
    assert len(rows) == expected_rows
    assert any(r["experiment_type"] == "parameter_sweep" for r in rows)
    assert any(r["experiment_type"] == "macro_rollout" for r in rows)
    assert any(r["label"] == DEFAULT_MACRO_BASELINE for r in rows)


def test_sheets_logger_graceful_fallback_and_row_builders() -> None:
    """Verify Google Sheets logger skips safely without env vars and builds valid rows."""
    red, blue = _sample_alliances()
    sweep = sweep_parameter(
        red,
        blue,
        parameter_name="cycle_time",
        values=[10.0, 7.0],
        n_matches=15,
        base_seed=100,
        baseline_value=10.0,
    )
    macros = evaluate_macro_rollouts(
        red,
        blue,
        macro_scenarios={
            "base": (MacroAction.CYCLE_SCORE, MacroAction.CYCLE_SCORE, MacroAction.CYCLE_SCORE),
            "def1": (MacroAction.CYCLE_SCORE, MacroAction.CYCLE_SCORE, MacroAction.PLAY_DEFENSE),
        },
        n_matches=15,
        base_seed=200,
        baseline_label="base",
    )

    # Case 1: Completely unset environment
    res_no_id = log_run_to_sheets(sweep, macros, env={})
    assert res_no_id.uploaded is False
    assert res_no_id.skipped is True
    assert "SPREADSHEET_ID" in res_no_id.reason

    # Case 2: SPREADSHEET_ID set, but credentials missing
    res_no_creds = log_run_to_sheets(sweep, macros, env={"SPREADSHEET_ID": "abc123"})
    assert res_no_creds.uploaded is False
    assert res_no_creds.skipped is True
    assert "GOOGLE_SERVICE_ACCOUNT_JSON" in res_no_creds.reason

    # Case 3: Credentials path does not exist
    res_bad_path = log_run_to_sheets(
        sweep,
        macros,
        env={
            "SPREADSHEET_ID": "abc123",
            "GOOGLE_SERVICE_ACCOUNT_JSON": "nonexistent_key_file.json",
        },
    )
    assert res_bad_path.uploaded is False
    assert res_bad_path.skipped is True
    assert "not found" in res_bad_path.reason

    # Verify sheet row builders produce expected headers and Lever_Tracker excludes baselines.
    run_rows = build_run_sheet_rows("2026-01-10 12:00:00", "run_20260110_120000", sweep, macros)
    assert RUN_TABLE_HEADERS in run_rows

    lever_rows = build_lever_tracker_rows(
        "2026-01-10 12:00:00",
        "run_20260110_120000",
        sweep,
        macros,
        sweep_baseline_value=10.0,
        macro_baseline_label="base",
    )
    assert len(lever_rows) == 2
    assert classify_verdict(sweep[1]) in {
        "HIGH PRIORITY",
        "MODERATE LEVER",
        "NEUTRAL / MONITOR",
        "AVOID / REGRESSION",
    }
