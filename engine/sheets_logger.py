"""Google Sheets reporting and Lever_Tracker logger with graceful local fallback.

Environment variables (read from process environment or a local ``.env`` file):
- ``SPREADSHEET_ID``: Target Google Sheets spreadsheet ID.
- ``GOOGLE_SERVICE_ACCOUNT_JSON``: Path to a service account JSON key file OR
  the raw JSON string itself.
- ``GOOGLE_APPLICATION_CREDENTIALS``: Standard Google Cloud fallback path to a
  service account JSON key file.

If credentials, spreadsheet ID, or optional packages (``gspread`` and
``google-auth``) are unavailable, uploads are skipped cleanly with a clear
status message so local simulations and tests never fail.
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from engine.rollouts import RolloutSummary

SHEETS_SCOPES = (
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
)

RUN_TABLE_HEADERS = [
    "experiment_type",
    "label",
    "parameter_name",
    "parameter_value",
    "n_matches",
    "base_seed",
    "red_win_rate",
    "blue_win_rate",
    "tie_rate",
    "avg_red_score",
    "avg_blue_score",
    "avg_score_diff",
    "red_scoring_bonus_rate",
    "red_endgame_bonus_rate",
    "red_bonus_rate",
    "win_rate_delta",
    "score_delta",
    "bonus_rate_delta",
    "score_diff_delta",
]

LEVER_TRACKER_HEADERS = [
    "run_timestamp",
    "run_tab",
    "lever_name",
    "category",
    "baseline_value",
    "test_value",
    "win_rate_delta",
    "score_delta",
    "bonus_rate_delta",
    "score_diff_delta",
    "impact_score",
    "season_focus_verdict",
]


@dataclass(frozen=True)
class SheetsLogResult:
    """Outcome metadata returned by :func:`log_run_to_sheets`."""

    uploaded: bool
    skipped: bool
    reason: str
    worksheet_name: str | None = None
    lever_tracker_updated: bool = False
    lever_rows_written: int = 0


def load_dotenv_file(dotenv_path: Path | str = ".env") -> dict[str, str]:
    """Parse simple ``KEY=VALUE`` pairs from a ``.env`` file without external deps.

    Existing environment variables are never overwritten.
    """
    path = Path(dotenv_path)
    loaded: dict[str, str] = {}
    if not path.is_file():
        return loaded

    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value
            loaded[key] = value
    return loaded


def compute_impact_score(summary: RolloutSummary) -> float:
    """Compute a composite lever impact score combining win, score, and bonus deltas.

    Weighting:
    - +100 points per +1.00 (+100%) win rate delta
    - +1.0 point per +1.0 average score delta
    - +40 points per +1.00 (+100%) bonus rate delta
    """
    return round(
        (summary.win_rate_delta * 100.0)
        + summary.score_delta
        + (summary.bonus_rate_delta * 40.0),
        3,
    )


def classify_verdict(summary: RolloutSummary) -> str:
    """Assign a human-readable early-season priority verdict for ``Lever_Tracker``."""
    if summary.win_rate_delta >= 0.08 or summary.score_delta >= 12.0 or summary.bonus_rate_delta >= 0.15:
        return "HIGH PRIORITY"
    if summary.win_rate_delta >= 0.03 or summary.score_delta >= 5.0 or summary.bonus_rate_delta >= 0.05:
        return "MODERATE LEVER"
    if summary.win_rate_delta <= -0.05 or summary.score_delta <= -8.0:
        return "AVOID / REGRESSION"
    return "NEUTRAL / MONITOR"


def build_run_sheet_rows(
    run_timestamp: str,
    run_tab: str,
    sweep_results: Sequence[RolloutSummary],
    macro_results: Sequence[RolloutSummary],
    metadata: Mapping[str, Any] | None = None,
) -> list[list[Any]]:
    """Build the 2D cell grid for a timestamped ``run_YYYYMMDD_HHMMSS`` worksheet."""
    all_results = [*sweep_results, *macro_results]
    best_lever = max(all_results, key=compute_impact_score) if all_results else None

    rows: list[list[Any]] = [
        ["FRC Match Sim - Run Summary", ""],
        ["run_timestamp", run_timestamp],
        ["run_tab", run_tab],
        ["sweep_scenarios", len(sweep_results)],
        ["macro_scenarios", len(macro_results)],
        [
            "top_lever",
            best_lever.label if best_lever is not None else "N/A",
        ],
        [
            "top_lever_win_rate_delta",
            round(best_lever.win_rate_delta, 4) if best_lever is not None else 0.0,
        ],
        [
            "top_lever_score_delta",
            round(best_lever.score_delta, 3) if best_lever is not None else 0.0,
        ],
    ]
    if metadata:
        for key, value in metadata.items():
            rows.append([str(key), value])

    rows.append([])
    rows.append(list(RUN_TABLE_HEADERS))

    for item in all_results:
        rows.append(
            [
                item.experiment_type,
                item.label,
                item.parameter_name,
                item.parameter_value,
                item.n_matches,
                item.base_seed,
                round(item.red_win_rate, 4),
                round(item.blue_win_rate, 4),
                round(item.tie_rate, 4),
                round(item.avg_red_score, 3),
                round(item.avg_blue_score, 3),
                round(item.avg_score_diff, 3),
                round(item.red_scoring_bonus_rate, 4),
                round(item.red_endgame_bonus_rate, 4),
                round(item.red_bonus_rate, 4),
                round(item.win_rate_delta, 4),
                round(item.score_delta, 3),
                round(item.bonus_rate_delta, 4),
                round(item.score_diff_delta, 3),
            ]
        )

    return rows


def build_lever_tracker_rows(
    run_timestamp: str,
    run_tab: str,
    sweep_results: Sequence[RolloutSummary],
    macro_results: Sequence[RolloutSummary],
    *,
    sweep_baseline_value: Any = "baseline",
    macro_baseline_label: str = "baseline",
) -> list[list[Any]]:
    """Build rows to append/update in the cross-run ``Lever_Tracker`` worksheet."""
    rows: list[list[Any]] = []

    for item in sweep_results:
        if item.parameter_value == sweep_baseline_value:
            continue
        rows.append(
            [
                run_timestamp,
                run_tab,
                item.label,
                item.experiment_type,
                sweep_baseline_value,
                item.parameter_value,
                round(item.win_rate_delta, 4),
                round(item.score_delta, 3),
                round(item.bonus_rate_delta, 4),
                round(item.score_diff_delta, 3),
                compute_impact_score(item),
                classify_verdict(item),
            ]
        )

    for item in macro_results:
        if item.label == macro_baseline_label:
            continue
        rows.append(
            [
                run_timestamp,
                run_tab,
                item.label,
                item.experiment_type,
                macro_baseline_label,
                item.label,
                round(item.win_rate_delta, 4),
                round(item.score_delta, 3),
                round(item.bonus_rate_delta, 4),
                round(item.score_diff_delta, 3),
                compute_impact_score(item),
                classify_verdict(item),
            ]
        )

    rows.sort(key=lambda r: float(r[10]), reverse=True)
    return rows


def _resolve_credentials_info(env: Mapping[str, str]) -> tuple[dict[str, Any] | None, str | None]:
    """Load service account JSON info from env var (inline JSON or file path)."""
    raw_value = (
        env.get("GOOGLE_SERVICE_ACCOUNT_JSON")
        or env.get("GOOGLE_APPLICATION_CREDENTIALS")
        or ""
    ).strip()

    if not raw_value:
        return None, (
            "Neither GOOGLE_SERVICE_ACCOUNT_JSON nor GOOGLE_APPLICATION_CREDENTIALS is set."
        )

    if raw_value.startswith("{"):
        try:
            return json.loads(raw_value), None
        except json.JSONDecodeError as exc:
            return None, f"GOOGLE_SERVICE_ACCOUNT_JSON contains invalid JSON: {exc}"

    key_path = Path(raw_value)
    if not key_path.is_file():
        return None, f"Service account key file not found at: {key_path}"

    try:
        return json.loads(key_path.read_text(encoding="utf-8")), None
    except (OSError, json.JSONDecodeError) as exc:
        return None, f"Failed to parse service account key file {key_path}: {exc}"


def _create_unique_worksheet(spreadsheet: Any, base_title: str, rows: int, cols: int) -> Any:
    """Create a new worksheet tab, appending a suffix if ``base_title`` exists."""
    existing_titles = {ws.title for ws in spreadsheet.worksheets()}
    title = base_title
    suffix = 1
    while title in existing_titles:
        title = f"{base_title}_{suffix}"
        suffix += 1
    return spreadsheet.add_worksheet(title=title, rows=max(rows, 50), cols=max(cols, 20))


def _upsert_lever_tracker(spreadsheet: Any, lever_rows: Sequence[Sequence[Any]]) -> int:
    """Create or update the ``Lever_Tracker`` worksheet with tested lever rows.

    Existing rows with the same ``(lever_name, category, baseline_value, test_value)``
    are updated in place with the latest run data; new levers are appended.
    """
    tracker_title = "Lever_Tracker"
    existing_titles = {ws.title for ws in spreadsheet.worksheets()}

    if tracker_title not in existing_titles:
        tracker_ws = spreadsheet.add_worksheet(
            title=tracker_title,
            rows=max(100, len(lever_rows) + 10),
            cols=len(LEVER_TRACKER_HEADERS) + 2,
        )
        tracker_ws.update("A1", [LEVER_TRACKER_HEADERS, *lever_rows])
        return len(lever_rows)

    tracker_ws = spreadsheet.worksheet(tracker_title)
    current_values = tracker_ws.get_all_values()
    if not current_values:
        tracker_ws.update("A1", [LEVER_TRACKER_HEADERS, *lever_rows])
        return len(lever_rows)

    # Ensure header row matches expected columns.
    if current_values[0] != LEVER_TRACKER_HEADERS:
        tracker_ws.update("A1", [LEVER_TRACKER_HEADERS])

    existing_key_to_row: dict[tuple[str, str, str, str], int] = {}
    for row_idx, row in enumerate(current_values[1:], start=2):
        if len(row) >= 6:
            key = (str(row[2]), str(row[3]), str(row[4]), str(row[5]))
            existing_key_to_row[key] = row_idx

    rows_to_append: list[list[Any]] = []
    written = 0
    for lever_row in lever_rows:
        key = (str(lever_row[2]), str(lever_row[3]), str(lever_row[4]), str(lever_row[5]))
        if key in existing_key_to_row:
            target_row = existing_key_to_row[key]
            tracker_ws.update(f"A{target_row}", [list(lever_row)])
            written += 1
        else:
            rows_to_append.append(list(lever_row))

    if rows_to_append:
        tracker_ws.append_rows(rows_to_append, value_input_option="USER_ENTERED")
        written += len(rows_to_append)

    return written


def log_run_to_sheets(
    sweep_results: Sequence[RolloutSummary],
    macro_results: Sequence[RolloutSummary],
    *,
    sweep_baseline_value: Any = "baseline",
    macro_baseline_label: str = "baseline",
    metadata: Mapping[str, Any] | None = None,
    dotenv_path: Path | str = ".env",
    env: Mapping[str, str] | None = None,
    now: datetime | None = None,
) -> SheetsLogResult:
    """Upload run results to a new timestamped tab and update ``Lever_Tracker``.

    Gracefully skips upload (returning ``skipped=True``) when ``SPREADSHEET_ID``,
    service account credentials, or optional dependencies (``gspread``,
    ``google-auth``) are not configured.
    """
    if env is None:
        load_dotenv_file(dotenv_path)
        active_env: Mapping[str, str] = os.environ
    else:
        active_env = env

    spreadsheet_id = (active_env.get("SPREADSHEET_ID") or "").strip()
    if not spreadsheet_id:
        return SheetsLogResult(
            uploaded=False,
            skipped=True,
            reason="SPREADSHEET_ID is not set; skipping Google Sheets upload.",
        )

    creds_info, creds_error = _resolve_credentials_info(active_env)
    if creds_info is None:
        return SheetsLogResult(
            uploaded=False,
            skipped=True,
            reason=f"{creds_error} Skipping Google Sheets upload.",
        )

    try:
        import gspread  # type: ignore[import-untyped]
        from google.oauth2.service_account import Credentials  # type: ignore[import-untyped]
    except ImportError as exc:
        return SheetsLogResult(
            uploaded=False,
            skipped=True,
            reason=(
                f"Optional Google Sheets dependencies not installed ({exc}); "
                "install 'gspread' and 'google-auth' to enable uploads."
            ),
        )

    timestamp_dt = now if now is not None else datetime.now()
    run_timestamp = timestamp_dt.strftime("%Y-%m-%d %H:%M:%S")
    run_tab_base = timestamp_dt.strftime("run_%Y%m%d_%H%M%S")

    credentials = Credentials.from_service_account_info(creds_info, scopes=SHEETS_SCOPES)
    client = gspread.authorize(credentials)
    spreadsheet = client.open_by_key(spreadsheet_id)

    sheet_rows = build_run_sheet_rows(
        run_timestamp=run_timestamp,
        run_tab=run_tab_base,
        sweep_results=sweep_results,
        macro_results=macro_results,
        metadata=metadata,
    )
    run_ws = _create_unique_worksheet(
        spreadsheet=spreadsheet,
        base_title=run_tab_base,
        rows=len(sheet_rows) + 10,
        cols=len(RUN_TABLE_HEADERS) + 2,
    )
    run_tab_actual = run_ws.title
    # Keep run_tab field in summary block consistent if deduplicated.
    if run_tab_actual != run_tab_base and len(sheet_rows) > 2:
        sheet_rows[2][1] = run_tab_actual

    run_ws.update("A1", sheet_rows, value_input_option="USER_ENTERED")

    lever_rows = build_lever_tracker_rows(
        run_timestamp=run_timestamp,
        run_tab=run_tab_actual,
        sweep_results=sweep_results,
        macro_results=macro_results,
        sweep_baseline_value=sweep_baseline_value,
        macro_baseline_label=macro_baseline_label,
    )
    lever_count = _upsert_lever_tracker(spreadsheet, lever_rows)

    return SheetsLogResult(
        uploaded=True,
        skipped=False,
        reason=f"Uploaded results to tab '{run_tab_actual}' and updated 'Lever_Tracker'.",
        worksheet_name=run_tab_actual,
        lever_tracker_updated=True,
        lever_rows_written=lever_count,
    )
