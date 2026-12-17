"""Early-season post-kickoff FRC analysis runner.

Run from the repository root with::

    python -m experiments.kickoff_analysis

Executes:
1. A Hero-robot cycle-time parameter sweep across seeded 3v3 matches.
2. A Red alliance macro strategy rollout comparison.
3. Terminal summary printout and ranked high-impact levers.
4. CSV backup export to ``outputs/kickoff_results.csv``.
5. Optional 2-panel summary chart PNG to ``outputs/kickoff_summary.png`` (if
   ``matplotlib`` is installed; gracefully skipped otherwise).
6. Optional Google Sheets upload (new ``run_YYYYMMDD_HHMMSS`` tab +
   ``Lever_Tracker`` upsert) when configured in ``.env`` or environment.
"""

from __future__ import annotations

import argparse
import csv
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from engine.models import Alliance, MacroAction, MatchPhase, MatchState, RobotProfile, RobotRuntime
from engine.rollouts import RolloutSummary, evaluate_macro_rollouts, sweep_parameter
from engine.rules import DEFAULT_RULES, GameRules
from engine.sheets_logger import (
    RUN_TABLE_HEADERS,
    SheetsLogResult,
    classify_verdict,
    compute_impact_score,
    log_run_to_sheets,
)
from engine.simulator import PolicyFn, default_policy

DEFAULT_CYCLE_TIME_SWEEP = (14.0, 12.0, 10.0, 8.5, 7.0, 5.5)
DEFAULT_CYCLE_BASELINE = 10.0
DEFAULT_MACRO_BASELINE = "3_cyclers_baseline"


@dataclass(frozen=True)
class KickoffAnalysisOutput:
    """Structured return object from :func:`run_kickoff_analysis`."""

    sweep_results: list[RolloutSummary]
    macro_results: list[RolloutSummary]
    csv_path: Path
    chart_path: Path | None
    chart_message: str
    sheets_result: SheetsLogResult


def build_default_alliances() -> tuple[list[RobotProfile], list[RobotProfile]]:
    """Return balanced early-season 3v3 Red and Blue alliance robot profiles."""
    red_alliance = [
        RobotProfile(
            robot_id="red_hero",
            alliance=Alliance.RED,
            cycle_time=10.0,
            auto_cycle_time=9.0,
            score_accuracy=0.90,
            endgame_time=8.0,
            endgame_points=10.0,
            endgame_reliability=0.88,
            defense_rating=1.0,
            defense_resistance=0.10,
            default_macro=MacroAction.CYCLE_SCORE,
            endgame_trigger_remaining=15.0,
        ),
        RobotProfile(
            robot_id="red_partner_1",
            alliance=Alliance.RED,
            cycle_time=11.0,
            auto_cycle_time=11.0,
            score_accuracy=0.86,
            endgame_time=9.0,
            endgame_points=10.0,
            endgame_reliability=0.82,
            defense_rating=1.0,
            defense_resistance=0.05,
            default_macro=MacroAction.CYCLE_SCORE,
            endgame_trigger_remaining=15.0,
        ),
        RobotProfile(
            robot_id="red_partner_2",
            alliance=Alliance.RED,
            cycle_time=12.5,
            auto_cycle_time=12.5,
            score_accuracy=0.82,
            endgame_time=10.0,
            endgame_points=8.0,
            endgame_reliability=0.78,
            defense_rating=1.15,
            defense_resistance=0.0,
            default_macro=MacroAction.CYCLE_SCORE,
            endgame_trigger_remaining=15.0,
        ),
    ]

    blue_alliance = [
        RobotProfile(
            robot_id="blue_1",
            alliance=Alliance.BLUE,
            cycle_time=9.5,
            auto_cycle_time=9.0,
            score_accuracy=0.90,
            endgame_time=8.0,
            endgame_points=10.0,
            endgame_reliability=0.85,
            defense_rating=1.0,
            defense_resistance=0.05,
            default_macro=MacroAction.CYCLE_SCORE,
            endgame_trigger_remaining=15.0,
        ),
        RobotProfile(
            robot_id="blue_2",
            alliance=Alliance.BLUE,
            cycle_time=11.0,
            auto_cycle_time=10.5,
            score_accuracy=0.86,
            endgame_time=9.0,
            endgame_points=10.0,
            endgame_reliability=0.82,
            defense_rating=1.0,
            defense_resistance=0.05,
            default_macro=MacroAction.CYCLE_SCORE,
            endgame_trigger_remaining=15.0,
        ),
        RobotProfile(
            robot_id="blue_3",
            alliance=Alliance.BLUE,
            cycle_time=12.0,
            auto_cycle_time=12.0,
            score_accuracy=0.84,
            endgame_time=10.0,
            endgame_points=8.0,
            endgame_reliability=0.80,
            defense_rating=1.0,
            defense_resistance=0.0,
            default_macro=MacroAction.CYCLE_SCORE,
            endgame_trigger_remaining=15.0,
        ),
    ]
    return red_alliance, blue_alliance


def _make_endgame_timing_policy(trigger_remaining: float) -> PolicyFn:
    """Create a 3-cycler policy that initiates Endgame at ``trigger_remaining`` seconds."""

    def _policy(state: MatchState, robot: RobotRuntime) -> MacroAction:
        if state.phase == MatchPhase.DONE or robot.endgame_completed:
            return MacroAction.IDLE
        if (
            state.phase == MatchPhase.ENDGAME
            and robot.profile.endgame_points > 0
            and state.time_remaining <= trigger_remaining
        ):
            return MacroAction.START_ENDGAME
        return MacroAction.CYCLE_SCORE

    return _policy


def build_default_macro_scenarios() -> dict[str, PolicyFn | Sequence[MacroAction]]:
    """Return early-season Red alliance macro strategies to compare."""
    return {
        DEFAULT_MACRO_BASELINE: (
            MacroAction.CYCLE_SCORE,
            MacroAction.CYCLE_SCORE,
            MacroAction.CYCLE_SCORE,
        ),
        "2_cyclers_1_defender": (
            MacroAction.CYCLE_SCORE,
            MacroAction.CYCLE_SCORE,
            MacroAction.PLAY_DEFENSE,
        ),
        "1_cycler_2_defenders": (
            MacroAction.CYCLE_SCORE,
            MacroAction.PLAY_DEFENSE,
            MacroAction.PLAY_DEFENSE,
        ),
        "early_endgame_20s": _make_endgame_timing_policy(20.0),
        "late_endgame_10s": _make_endgame_timing_policy(10.0),
    }


def write_results_csv(
    csv_path: Path,
    sweep_results: Sequence[RolloutSummary],
    macro_results: Sequence[RolloutSummary],
) -> Path:
    """Write combined sweep and macro rollout results to ``csv_path``."""
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    all_results = [*sweep_results, *macro_results]

    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=RUN_TABLE_HEADERS)
        writer.writeheader()
        for item in all_results:
            row: dict[str, Any] = item.to_dict()
            cleaned = {
                col: round(row[col], 4) if isinstance(row.get(col), float) else row.get(col, "")
                for col in RUN_TABLE_HEADERS
            }
            writer.writerow(cleaned)

    return csv_path


def save_summary_chart(
    chart_path: Path,
    sweep_results: Sequence[RolloutSummary],
    macro_results: Sequence[RolloutSummary],
) -> tuple[Path | None, str]:
    """Generate a 2-panel summary PNG using matplotlib if installed."""
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return (
            None,
            "matplotlib is not installed; skipping chart export "
            "(install with 'pip install matplotlib').",
        )

    chart_path.parent.mkdir(parents=True, exist_ok=True)

    fig, (ax_sweep, ax_macro) = plt.subplots(1, 2, figsize=(13, 5.2))
    fig.suptitle("FRC 3v3 Early-Season Kickoff Simulation Summary", fontsize=13, fontweight="bold")

    # Panel 1: Cycle-time sweep line chart (Win Rate + Avg Red Score)
    cycle_times = [float(r.parameter_value) for r in sweep_results]
    win_rates_pct = [r.red_win_rate * 100.0 for r in sweep_results]
    avg_scores = [r.avg_red_score for r in sweep_results]

    color_win = "#1f77b4"
    color_score = "#d62728"

    line1 = ax_sweep.plot(
        cycle_times,
        win_rates_pct,
        marker="o",
        linewidth=2.2,
        color=color_win,
        label="Red Win Rate (%)",
    )
    ax_sweep.set_title("Hero Robot Cycle-Time Sweep")
    ax_sweep.set_xlabel("Hero Cycle Time (s)  [faster -> right]")
    ax_sweep.set_ylabel("Red Win Rate (%)", color=color_win)
    ax_sweep.set_ylim(0, 105)
    ax_sweep.invert_xaxis()
    ax_sweep.grid(True, linestyle="--", alpha=0.35)

    ax_score = ax_sweep.twinx()
    line2 = ax_score.plot(
        cycle_times,
        avg_scores,
        marker="s",
        linestyle="--",
        linewidth=2.0,
        color=color_score,
        label="Avg Red Score (pts)",
    )
    ax_score.set_ylabel("Avg Red Score (pts)", color=color_score)

    lines = line1 + line2
    labels = [ln.get_label() for ln in lines]
    ax_sweep.legend(lines, labels, loc="upper left", fontsize=8.5)

    # Panel 2: Macro rollout comparison bar chart (Win Rate Delta in percentage points)
    macro_labels = [r.label for r in macro_results]
    win_deltas_pp = [r.win_rate_delta * 100.0 for r in macro_results]
    bar_colors = ["#2ca02c" if d >= 0 else "#d62728" for d in win_deltas_pp]

    x_pos = list(range(len(macro_labels)))
    bars = ax_macro.bar(x_pos, win_deltas_pp, color=bar_colors, alpha=0.85, edgecolor="#222222")
    ax_macro.axhline(0.0, color="#333333", linewidth=1.0)
    ax_macro.set_title("Macro Strategy Impact vs. Baseline")
    ax_macro.set_ylabel("Win Rate Delta (percentage points)")
    ax_macro.set_xticks(x_pos)
    ax_macro.set_xticklabels(macro_labels, rotation=22, ha="right", fontsize=8.5)
    ax_macro.margins(y=0.22)
    ax_macro.grid(True, axis="y", linestyle="--", alpha=0.35)

    for bar, delta_val in zip(bars, win_deltas_pp):
        offset = 0.8 if delta_val >= 0 else -0.8
        ax_macro.text(
            bar.get_x() + bar.get_width() / 2.0,
            bar.get_height() + offset,
            f"{delta_val:+.1f}pp",
            ha="center",
            va="bottom" if delta_val >= 0 else "top",
            fontsize=8.5,
        )

    fig.tight_layout(rect=(0.0, 0.0, 1.0, 0.94))
    fig.savefig(chart_path, dpi=150)
    plt.close(fig)
    return chart_path, f"Saved summary chart to {chart_path}"


def format_terminal_report(
    sweep_results: Sequence[RolloutSummary],
    macro_results: Sequence[RolloutSummary],
) -> str:
    """Format a readable terminal table summarizing sweep, macro, and top levers."""
    lines: list[str] = []
    lines.append("=" * 88)
    lines.append("FRC 3v3 KICKOFF ANALYSIS SUMMARY")
    lines.append("=" * 88)

    header = (
        f"{'Scenario':<26} {'Win%':>7} {'dWin':>7} {'RedPts':>8} "
        f"{'dPts':>7} {'Diff':>7} {'Bonus%':>7} {'dBon':>7}"
    )

    lines.append("\n[1] Hero Robot Cycle-Time Parameter Sweep (baseline = 10.0s)")
    lines.append(header)
    lines.append("-" * len(header))
    for item in sweep_results:
        lines.append(
            f"{item.label:<26} "
            f"{item.red_win_rate * 100:>6.1f}% "
            f"{item.win_rate_delta * 100:>+6.1f}% "
            f"{item.avg_red_score:>8.1f} "
            f"{item.score_delta:>+7.1f} "
            f"{item.avg_score_diff:>+7.1f} "
            f"{item.red_bonus_rate * 100:>6.1f}% "
            f"{item.bonus_rate_delta * 100:>+6.1f}%"
        )

    lines.append(f"\n[2] Red Alliance Macro Strategy Rollouts (baseline = {DEFAULT_MACRO_BASELINE})")
    lines.append(header)
    lines.append("-" * len(header))
    for item in macro_results:
        lines.append(
            f"{item.label:<26} "
            f"{item.red_win_rate * 100:>6.1f}% "
            f"{item.win_rate_delta * 100:>+6.1f}% "
            f"{item.avg_red_score:>8.1f} "
            f"{item.score_delta:>+7.1f} "
            f"{item.avg_score_diff:>+7.1f} "
            f"{item.red_bonus_rate * 100:>6.1f}% "
            f"{item.bonus_rate_delta * 100:>+6.1f}%"
        )

    ranked = sorted(
        [*sweep_results, *macro_results],
        key=compute_impact_score,
        reverse=True,
    )
    lines.append("\n[3] Top Ranked Levers (by composite impact score)")
    lines.append(f"{'Rank':<5} {'Lever':<26} {'Impact':>8} {'dWin':>8} {'dPts':>8} {'Verdict'}")
    lines.append("-" * 80)
    for rank, item in enumerate(ranked[:5], start=1):
        lines.append(
            f"{rank:<5} {item.label:<26} "
            f"{compute_impact_score(item):>+8.2f} "
            f"{item.win_rate_delta * 100:>+7.1f}% "
            f"{item.score_delta:>+8.1f} "
            f"{classify_verdict(item)}"
        )

    return "\n".join(lines)


def run_kickoff_analysis(
    *,
    n_matches: int = 200,
    base_seed: int = 2026,
    output_dir: Path | str = "outputs",
    rules: GameRules | None = None,
    cycle_times: Sequence[float] = DEFAULT_CYCLE_TIME_SWEEP,
    cycle_baseline: float = DEFAULT_CYCLE_BASELINE,
    generate_chart: bool = True,
    upload_to_sheets: bool = True,
    env: dict[str, str] | None = None,
) -> KickoffAnalysisOutput:
    """Execute the full early-season kickoff sweep, macro rollouts, and exports."""
    active_rules = rules if rules is not None else DEFAULT_RULES
    red_profiles, blue_profiles = build_default_alliances()

    sweep_results = sweep_parameter(
        red_profiles=red_profiles,
        blue_profiles=blue_profiles,
        parameter_name="cycle_time",
        values=cycle_times,
        robot_indices=(0,),
        n_matches=n_matches,
        base_seed=base_seed,
        rules=active_rules,
        baseline_value=cycle_baseline,
    )

    macro_scenarios = build_default_macro_scenarios()
    macro_results = evaluate_macro_rollouts(
        red_profiles=red_profiles,
        blue_profiles=blue_profiles,
        macro_scenarios=macro_scenarios,
        n_matches=n_matches,
        base_seed=base_seed + 10_000,
        rules=active_rules,
        baseline_label=DEFAULT_MACRO_BASELINE,
        blue_policy=default_policy,
    )

    out_path = Path(output_dir)
    csv_path = write_results_csv(
        out_path / "kickoff_results.csv",
        sweep_results=sweep_results,
        macro_results=macro_results,
    )

    if generate_chart:
        chart_path, chart_message = save_summary_chart(
            out_path / "kickoff_summary.png",
            sweep_results=sweep_results,
            macro_results=macro_results,
        )
    else:
        chart_path = None
        chart_message = "Chart generation disabled via --no-chart."

    if upload_to_sheets:
        sheets_result = log_run_to_sheets(
            sweep_results=sweep_results,
            macro_results=macro_results,
            sweep_baseline_value=cycle_baseline,
            macro_baseline_label=DEFAULT_MACRO_BASELINE,
            metadata={
                "n_matches_per_scenario": n_matches,
                "base_seed": base_seed,
                "scoring_bonus_cycles": active_rules.scoring_bonus_cycles,
                "endgame_bonus_points": active_rules.endgame_bonus_points,
            },
            env=env,
        )
    else:
        sheets_result = SheetsLogResult(
            uploaded=False,
            skipped=True,
            reason="Google Sheets upload skipped via --skip-sheets.",
        )

    return KickoffAnalysisOutput(
        sweep_results=sweep_results,
        macro_results=macro_results,
        csv_path=csv_path,
        chart_path=chart_path,
        chart_message=chart_message,
        sheets_result=sheets_result,
    )


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run FRC 3v3 kickoff cycle-time sweep and macro rollout analysis."
    )
    parser.add_argument(
        "--matches",
        type=int,
        default=200,
        help="Number of Monte Carlo matches per scenario (default: 200).",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=2026,
        help="Base RNG seed for reproducible rollouts (default: 2026).",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("outputs"),
        help="Directory for CSV and PNG outputs (default: outputs).",
    )
    parser.add_argument(
        "--no-chart",
        action="store_true",
        help="Disable matplotlib PNG summary chart generation.",
    )
    parser.add_argument(
        "--skip-sheets",
        action="store_true",
        help="Skip Google Sheets logging even if environment variables are set.",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint for ``python -m experiments.kickoff_analysis``."""
    args = _parse_args(argv)
    result = run_kickoff_analysis(
        n_matches=args.matches,
        base_seed=args.seed,
        output_dir=args.output_dir,
        generate_chart=not args.no_chart,
        upload_to_sheets=not args.skip_sheets,
    )
    print(format_terminal_report(result.sweep_results, result.macro_results))
    print("\nArtifacts & Logging:")
    print(f"  - CSV backup:    {result.csv_path}")
    print(f"  - Summary chart: {result.chart_message}")
    print(f"  - Google Sheets: {result.sheets_result.reason}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
