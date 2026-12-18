"""Sheet-driven local runner & watcher for ``Sim_Config``.

Usage::

    # Run once right now using live knobs from Sim_Config and write results back:
    python -m experiments.sheet_runner --once

    # Watch Sim_Config every 15s and automatically run whenever run_status == REQUESTED:
    python -m experiments.sheet_runner --watch --interval 15
"""

from __future__ import annotations

import argparse
import time
from collections.abc import Sequence
from pathlib import Path

from engine.sheets_logger import load_config_from_sheets
from experiments.kickoff_analysis import format_terminal_report, run_from_sheet_config


def is_run_requested(run_status: str) -> bool:
    """Return ``True`` when the ``Sim_Config`` status cell signals a pending run."""
    return run_status.strip().upper() in {"REQUESTED", "RUN", "TRIGGER", "QUEUED"}


def execute_sheet_cycle(
    *,
    spreadsheet_id: str | None = None,
    backend: str = "auto",
    output_dir: Path = Path("outputs"),
    force: bool = False,
    generate_chart: bool = True,
) -> bool:
    """Poll ``Sim_Config`` once and run the simulation if ``force`` or ``REQUESTED``.

    Returns ``True`` if a simulation was executed.
    """
    cfg, msg = load_config_from_sheets(
        spreadsheet_id=spreadsheet_id,
        backend=backend,
        create_if_missing=True,
    )
    if cfg is None:
        print(f"[sheet_runner] {msg}")
        return False

    if not force and not is_run_requested(cfg.run_status):
        return False

    print(
        f"[sheet_runner] Triggered ({cfg.run_status}) -> running {cfg.sweep_parameter} sweep "
        f"({cfg.n_matches} matches/scenario, mode={cfg.optimization_mode.value})..."
    )
    result = run_from_sheet_config(
        cfg,
        output_dir=output_dir,
        generate_chart=generate_chart,
        upload_to_sheets=True,
        spreadsheet_id=spreadsheet_id,
        backend=backend,
        config_source="Sim_Config",
    )
    print(
        format_terminal_report(
            result.sweep_results,
            result.macro_results,
            optimization_mode=result.optimization_mode,
            sweep_parameter_name=cfg.sweep_parameter,
            sweep_baseline=cfg.sweep_baseline,
        )
    )
    print(f"[sheet_runner] CSV:    {result.csv_path}")
    print(f"[sheet_runner] Chart:  {result.chart_message}")
    print(f"[sheet_runner] Sheets: {result.sheets_result.reason}")
    return True


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run or watch the FRC 3v3 simulator driven by the Google Sheet Sim_Config tab."
    )
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--once",
        action="store_true",
        help="Read Sim_Config and execute immediately regardless of run_status (default).",
    )
    mode_group.add_argument(
        "--watch",
        action="store_true",
        help="Poll Sim_Config continuously and execute whenever run_status is REQUESTED.",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=15.0,
        help="Polling interval in seconds for --watch mode (default: 15).",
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
        help="Google Sheets transport backend (default: auto).",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("outputs"),
        help="Directory for local CSV and PNG backups (default: outputs).",
    )
    parser.add_argument(
        "--no-chart",
        action="store_true",
        help="Disable matplotlib PNG generation.",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint for ``python -m experiments.sheet_runner``."""
    args = _parse_args(argv)

    if args.watch:
        print(
            f"[sheet_runner] Watching Sim_Config every {args.interval:.0f}s "
            f"(backend={args.backend}). Press Ctrl+C to stop."
        )
        try:
            while True:
                execute_sheet_cycle(
                    spreadsheet_id=args.spreadsheet_id,
                    backend=args.backend,
                    output_dir=args.output_dir,
                    force=False,
                    generate_chart=not args.no_chart,
                )
                time.sleep(max(3.0, args.interval))
        except KeyboardInterrupt:
            print("\n[sheet_runner] Stopped watcher.")
            return 0

    executed = execute_sheet_cycle(
        spreadsheet_id=args.spreadsheet_id,
        backend=args.backend,
        output_dir=args.output_dir,
        force=True,
        generate_chart=not args.no_chart,
    )
    return 0 if executed else 1


if __name__ == "__main__":
    raise SystemExit(main())
