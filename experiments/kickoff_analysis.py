"""Early-season post-kickoff FRC analysis runner.

Run from the repository root with::

    python -m experiments.kickoff_analysis
    python -m experiments.kickoff_analysis --mode quals_rp
    python -m experiments.kickoff_analysis --from-sheet

Executes:
1. Optional config load from the ``Sim_Config`` tab in Google Sheets (``--from-sheet``).
2. Parameter sweep across seeded 3v3 matches (default: Hero robot ``cycle_time``).
3. Red alliance macro strategy rollout comparison.
4. Terminal summary printout with Quals RP vs. Elims Win verdicts.
5. CSV backup export to ``outputs/kickoff_results.csv``.
6. Optional 2-panel summary chart PNG to ``outputs/kickoff_summary.png``.
7. Optional Google Sheets upload (new ``run_YYYYMMDD_HHMMSS`` tab,
   ``Lever_Tracker`` upsert, and ``Sim_Config`` status writeback).
"""

from __future__ import annotations

import argparse
import csv
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from engine.models import MacroAction, MatchPhase, MatchState, RobotProfile, RobotRuntime
from engine.rollouts import (
    OptimizationMode,
    RolloutSummary,
    classify_verdict,
    compute_impact_score,
    evaluate_macro_rollouts,
    expected_rp_delta,
    sweep_parameter,
)
from engine.rules import DEFAULT_RULES, GameRules
from engine.sheets_config import (
    DEFAULT_SWEEP_VALUES,
    SheetRunConfig,
    default_alliance_profiles,
)
from engine.sheets_logger import (
    RUN_TABLE_HEADERS,
    SheetsLogResult,
    load_config_from_sheets,
    log_run_to_sheets,
)
from engine.simulator import PolicyFn, default_policy

DEFAULT_CYCLE_TIME_SWEEP = DEFAULT_SWEEP_VALUES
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
    optimization_mode: OptimizationMode = OptimizationMode.BALANCED
    config_source: str = "local_defaults"


def build_default_alliances() -> tuple[list[RobotProfile], list[RobotProfile]]:
    """Return balanced early-season 3v3 Red and Blue alliance robot profiles."""
    return default_alliance_profiles()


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
            row["expected_rp_delta"] = expected_rp_delta(item)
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
    *,
    sweep_parameter_name: str = "cycle_time",
    optimization_mode: OptimizationMode = OptimizationMode.BALANCED,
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

    fig, (ax_sweep, ax_macro) = plt.subplots(1, 2, figsize=(13, 5.4))
    fig.suptitle(
        f"FRC 3v3 Kickoff Simulation Summary  [mode: {optimization_mode.value}]",
        fontsize=13,
        fontweight="bold",
    )

    # Panel 1: Parameter sweep line chart (Win Rate + Avg Red Score)
    try:
        x_vals: list[Any] = [float(r.parameter_value) for r in sweep_results]
        numeric_x = True
    except (TypeError, ValueError):
        x_vals = [str(r.parameter_value) for r in sweep_results]
        numeric_x = False

    win_rates_pct = [r.red_win_rate * 100.0 for r in sweep_results]
    avg_scores = [r.avg_red_score for r in sweep_results]

    color_win = "#1f77b4"
    color_score = "#d62728"

    line1 = ax_sweep.plot(
        x_vals,
        win_rates_pct,
        marker="o",
        linewidth=2.2,
        color=color_win,
        label="Red Win Rate (%)",
    )
    ax_sweep.set_title(f"Parameter Sweep: {sweep_parameter_name}")
    if sweep_parameter_name == "cycle_time" and numeric_x:
        ax_sweep.set_xlabel("Hero Cycle Time (s)  [faster -> right]")
        ax_sweep.invert_xaxis()
    else:
        ax_sweep.set_xlabel(sweep_parameter_name)
    ax_sweep.set_ylabel("Red Win Rate (%)", color=color_win)
    ax_sweep.set_ylim(0, 105)
    ax_sweep.grid(True, linestyle="--", alpha=0.35)

    ax_score = ax_sweep.twinx()
    line2 = ax_score.plot(
        x_vals,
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
    *,
    optimization_mode: OptimizationMode = OptimizationMode.BALANCED,
    sweep_parameter_name: str = "cycle_time",
    sweep_baseline: Any = DEFAULT_CYCLE_BASELINE,
) -> str:
    """Format a readable terminal table summarizing sweep, macro, and Quals vs Elims levers."""
    lines: list[str] = []
    lines.append("=" * 96)
    lines.append(f"FRC 3v3 KICKOFF ANALYSIS SUMMARY  (Optimization Mode: {optimization_mode.value})")
    lines.append("=" * 96)

    header = (
        f"{'Scenario':<26} {'Win%':>7} {'dWin':>7} {'RedPts':>8} "
        f"{'dPts':>7} {'Diff':>7} {'Bonus%':>7} {'dBon':>7} {'dRP':>7}"
    )

    lines.append(f"\n[1] Parameter Sweep: {sweep_parameter_name} (baseline = {sweep_baseline})")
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
            f"{item.bonus_rate_delta * 100:>+6.1f}% "
            f"{expected_rp_delta(item):>+7.2f}"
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
            f"{item.bonus_rate_delta * 100:>+6.1f}% "
            f"{expected_rp_delta(item):>+7.2f}"
        )

    ranked = sorted(
        [*sweep_results, *macro_results],
        key=lambda r: compute_impact_score(r, optimization_mode),
        reverse=True,
    )
    lines.append(
        f"\n[3] Top Ranked Levers (ranked by {optimization_mode.value} impact; Quals RP vs Elims Win)"
    )
    rank_header = (
        f"{'Rank':<5} {'Lever':<24} {'Impact':>8} {'dWin':>7} {'dRP':>7} "
        f"{'Quals RP Verdict':<19} {'Elims Win Verdict'}"
    )
    lines.append(rank_header)
    lines.append("-" * len(rank_header))
    for rank, item in enumerate(ranked[:6], start=1):
        lines.append(
            f"{rank:<5} {item.label:<24} "
            f"{compute_impact_score(item, optimization_mode):>+8.2f} "
            f"{item.win_rate_delta * 100:>+6.1f}% "
            f"{expected_rp_delta(item):>+7.2f} "
            f"{classify_verdict(item, OptimizationMode.QUALS_RP):<19} "
            f"{classify_verdict(item, OptimizationMode.ELIMS_WIN)}"
        )

    return "\n".join(lines)


def run_kickoff_analysis(
    *,
    n_matches: int = 200,
    base_seed: int = 2026,
    output_dir: Path | str = "outputs",
    rules: GameRules | None = None,
    sweep_parameter_name: str = "cycle_time",
    cycle_times: Sequence[Any] = DEFAULT_CYCLE_TIME_SWEEP,
    cycle_baseline: Any = DEFAULT_CYCLE_BASELINE,
    sweep_robot_indices: Sequence[int] = (0,),
    red_profiles: Sequence[RobotProfile] | None = None,
    blue_profiles: Sequence[RobotProfile] | None = None,
    optimization_mode: OptimizationMode | str = OptimizationMode.BALANCED,
    generate_chart: bool = True,
    upload_to_sheets: bool = True,
    spreadsheet_id: str | None = None,
    backend: str = "auto",
    env: dict[str, str] | None = None,
    config_source: str = "local_defaults",
) -> KickoffAnalysisOutput:
    """Execute the full early-season kickoff sweep, macro rollouts, and exports."""
    active_rules = rules if rules is not None else DEFAULT_RULES
    active_mode = (
        OptimizationMode.from_str(optimization_mode)
        if isinstance(optimization_mode, str)
        else optimization_mode
    )
    default_red, default_blue = build_default_alliances()
    active_red = list(red_profiles) if red_profiles is not None else default_red
    active_blue = list(blue_profiles) if blue_profiles is not None else default_blue

    sweep_results = sweep_parameter(
        red_profiles=active_red,
        blue_profiles=active_blue,
        parameter_name=sweep_parameter_name,
        values=cycle_times,
        robot_indices=sweep_robot_indices,
        n_matches=n_matches,
        base_seed=base_seed,
        rules=active_rules,
        baseline_value=cycle_baseline,
    )

    macro_scenarios = build_default_macro_scenarios()
    macro_results = evaluate_macro_rollouts(
        red_profiles=active_red,
        blue_profiles=active_blue,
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
            sweep_parameter_name=sweep_parameter_name,
            optimization_mode=active_mode,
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
            optimization_mode=active_mode,
            metadata={
                "config_source": config_source,
                "sweep_parameter": sweep_parameter_name,
                "n_matches_per_scenario": n_matches,
                "base_seed": base_seed,
                "scoring_bonus_cycles": active_rules.scoring_bonus_cycles,
                "endgame_bonus_points": active_rules.endgame_bonus_points,
            },
            spreadsheet_id=spreadsheet_id,
            backend=backend,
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
        optimization_mode=active_mode,
        config_source=config_source,
    )


def run_from_sheet_config(
    config: SheetRunConfig,
    *,
    output_dir: Path | str = "outputs",
    mode_override: OptimizationMode | str | None = None,
    matches_override: int | None = None,
    generate_chart: bool = True,
    upload_to_sheets: bool = True,
    spreadsheet_id: str | None = None,
    backend: str = "auto",
    env: dict[str, str] | None = None,
    config_source: str = "Sim_Config",
) -> KickoffAnalysisOutput:
    """Execute :func:`run_kickoff_analysis` directly from a parsed :class:`SheetRunConfig`."""
    active_mode = (
        OptimizationMode.from_str(mode_override)
        if isinstance(mode_override, str)
        else (mode_override if mode_override is not None else config.optimization_mode)
    )
    active_matches = matches_override if matches_override is not None else config.n_matches

    return run_kickoff_analysis(
        n_matches=active_matches,
        base_seed=config.base_seed,
        output_dir=output_dir,
        rules=config.rules,
        sweep_parameter_name=config.sweep_parameter,
        cycle_times=config.sweep_values,
        cycle_baseline=config.sweep_baseline,
        sweep_robot_indices=config.sweep_robot_indices,
        red_profiles=config.red_profiles,
        blue_profiles=config.blue_profiles,
        optimization_mode=active_mode,
        generate_chart=generate_chart,
        upload_to_sheets=upload_to_sheets,
        spreadsheet_id=spreadsheet_id,
        backend=backend,
        env=env,
        config_source=config_source,
    )


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run FRC 3v3 kickoff parameter sweep and macro rollout analysis."
    )
    parser.add_argument(
        "--matches",
        type=int,
        default=None,
        help="Override Monte Carlo matches per scenario (default: 200 or Sim_Config value).",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=2026,
        help="Base RNG seed for reproducible rollouts (default: 2026).",
    )
    parser.add_argument(
        "--mode",
        type=str,
        default=None,
        choices=["balanced", "quals_rp", "elims_win"],
        help="Ranking lens: balanced, quals_rp, or elims_win.",
    )
    parser.add_argument(
        "--from-sheet",
        action="store_true",
        help="Read GameRules, sweep settings, and robot profiles from the Sim_Config Google Sheet tab.",
    )
    parser.add_argument(
        "--spreadsheet-id",
        type=str,
        default=None,
        help="Optional Google Spreadsheet ID override (defaults to SPREADSHEET_ID env var).",
    )
    parser.add_argument(
        "--backend",
        type=str,
        default="auto",
        choices=["auto", "webapp", "gspread", "gsheets_cli"],
        help="Google Sheets transport backend (default: auto -> webapp if SHEETS_WEBAPP_URL is set, else gspread).",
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
    parser.add_argument(
        "--strict-sheets",
        action="store_true",
        help="Exit with non-zero code if Google Sheets upload fails or is skipped (useful in CI).",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint for ``python -m experiments.kickoff_analysis``."""
    args = _parse_args(argv)

    sweep_param_name = "cycle_time"
    sweep_baseline: Any = DEFAULT_CYCLE_BASELINE

    if args.from_sheet:
        sheet_cfg, cfg_msg = load_config_from_sheets(
            spreadsheet_id=args.spreadsheet_id,
            backend=args.backend,
        )
        print(f"Config Loader: {cfg_msg}")
        if sheet_cfg is not None:
            sweep_param_name = sheet_cfg.sweep_parameter
            sweep_baseline = sheet_cfg.sweep_baseline
            result = run_from_sheet_config(
                sheet_cfg,
                output_dir=args.output_dir,
                mode_override=args.mode,
                matches_override=args.matches,
                generate_chart=not args.no_chart,
                upload_to_sheets=not args.skip_sheets,
                spreadsheet_id=args.spreadsheet_id,
                backend=args.backend,
                config_source="Sim_Config",
            )
        else:
            result = run_kickoff_analysis(
                n_matches=args.matches or 200,
                base_seed=args.seed,
                output_dir=args.output_dir,
                optimization_mode=args.mode or OptimizationMode.BALANCED,
                generate_chart=not args.no_chart,
                upload_to_sheets=not args.skip_sheets,
                spreadsheet_id=args.spreadsheet_id,
                backend=args.backend,
            )
    else:
        result = run_kickoff_analysis(
            n_matches=args.matches or 200,
            base_seed=args.seed,
            output_dir=args.output_dir,
            optimization_mode=args.mode or OptimizationMode.BALANCED,
            generate_chart=not args.no_chart,
            upload_to_sheets=not args.skip_sheets,
            spreadsheet_id=args.spreadsheet_id,
            backend=args.backend,
        )

    print(
        format_terminal_report(
            result.sweep_results,
            result.macro_results,
            optimization_mode=result.optimization_mode,
            sweep_parameter_name=sweep_param_name,
            sweep_baseline=sweep_baseline,
        )
    )
    print("\nArtifacts & Logging:")
    print(f"  - Config source: {result.config_source}")
    print(f"  - CSV backup:    {result.csv_path}")
    print(f"  - Summary chart: {result.chart_message}")
    print(f"  - Google Sheets: {result.sheets_result.reason}")
    if args.strict_sheets and not result.sheets_result.uploaded:
        print(f"ERROR: --strict-sheets enabled and Sheets upload did not succeed: {result.sheets_result.reason}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
