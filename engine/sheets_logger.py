"""Google Sheets reporting, Sim_Config reader, and Lever_Tracker logger.

Supports three clean backends (selected automatically via ``backend="auto"``):
1. ``webapp`` (**Recommended — zero GCP / zero service account keys!**):
   Calls the Google Apps Script Web App deployed inside your Google Sheet using
   ``SHEETS_WEBAPP_URL`` and ``SHEETS_WEBHOOK_SECRET`` (pure Python stdlib, no
   third-party Google auth libraries required).
2. ``gspread``: Traditional Google Cloud Service Account auth using
   ``SPREADSHEET_ID`` + ``GOOGLE_SERVICE_ACCOUNT_JSON`` (or
   ``GOOGLE_APPLICATION_CREDENTIALS``).
3. ``gsheets_cli``: Delegates to an authenticated ``gsheets`` CLI on ``PATH``.

If credentials/URLs are unconfigured, uploads are skipped cleanly with a clear
status message so local simulations and tests never fail.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from engine.rollouts import (
    OptimizationMode,
    RolloutSummary,
    classify_verdict,
    compute_impact_score,
    expected_rp_delta,
)
from engine.sheets_config import (
    SIM_CONFIG_TAB,
    SheetRunConfig,
    build_default_sim_config_rows,
    parse_sim_config_rows,
)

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
    "expected_rp_delta",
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
    "expected_rp_delta",
    "optimization_mode",
    "impact_score",
    "quals_rp_impact",
    "elims_win_impact",
    "quals_verdict",
    "elims_verdict",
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
    sim_config_updated: bool = False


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


def build_run_sheet_rows(
    run_timestamp: str,
    run_tab: str,
    sweep_results: Sequence[RolloutSummary],
    macro_results: Sequence[RolloutSummary],
    metadata: Mapping[str, Any] | None = None,
    optimization_mode: OptimizationMode | str = OptimizationMode.BALANCED,
) -> list[list[Any]]:
    """Build the 2D cell grid for a timestamped ``run_YYYYMMDD_HHMMSS`` worksheet."""
    mode = (
        OptimizationMode.from_str(optimization_mode)
        if isinstance(optimization_mode, str)
        else optimization_mode
    )
    all_results = [*sweep_results, *macro_results]
    best_lever = (
        max(all_results, key=lambda r: compute_impact_score(r, mode))
        if all_results
        else None
    )
    best_quals = (
        max(all_results, key=lambda r: compute_impact_score(r, OptimizationMode.QUALS_RP))
        if all_results
        else None
    )
    best_elims = (
        max(all_results, key=lambda r: compute_impact_score(r, OptimizationMode.ELIMS_WIN))
        if all_results
        else None
    )

    rows: list[list[Any]] = [
        ["FRC Match Sim - Run Summary", ""],
        ["run_timestamp", run_timestamp],
        ["run_tab", run_tab],
        ["optimization_mode", mode.value],
        ["sweep_scenarios", len(sweep_results)],
        ["macro_scenarios", len(macro_results)],
        ["top_lever", best_lever.label if best_lever is not None else "N/A"],
        [
            "top_lever_win_rate_delta",
            round(best_lever.win_rate_delta, 4) if best_lever is not None else 0.0,
        ],
        [
            "top_lever_score_delta",
            round(best_lever.score_delta, 3) if best_lever is not None else 0.0,
        ],
        ["top_quals_rp_lever", best_quals.label if best_quals is not None else "N/A"],
        ["top_elims_win_lever", best_elims.label if best_elims is not None else "N/A"],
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
                round(expected_rp_delta(item), 4),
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
    optimization_mode: OptimizationMode | str = OptimizationMode.BALANCED,
) -> list[list[Any]]:
    """Build rows to append/update in the cross-run ``Lever_Tracker`` worksheet."""
    mode = (
        OptimizationMode.from_str(optimization_mode)
        if isinstance(optimization_mode, str)
        else optimization_mode
    )
    rows: list[list[Any]] = []

    def _row_for(item: RolloutSummary, baseline_val: Any, test_val: Any) -> list[Any]:
        return [
            run_timestamp,
            run_tab,
            item.label,
            item.experiment_type,
            baseline_val,
            test_val,
            round(item.win_rate_delta, 4),
            round(item.score_delta, 3),
            round(item.bonus_rate_delta, 4),
            round(item.score_diff_delta, 3),
            round(expected_rp_delta(item), 4),
            mode.value,
            compute_impact_score(item, mode),
            compute_impact_score(item, OptimizationMode.QUALS_RP),
            compute_impact_score(item, OptimizationMode.ELIMS_WIN),
            classify_verdict(item, OptimizationMode.QUALS_RP),
            classify_verdict(item, OptimizationMode.ELIMS_WIN),
            classify_verdict(item, mode),
        ]

    for item in sweep_results:
        if item.parameter_value == sweep_baseline_value:
            continue
        rows.append(_row_for(item, sweep_baseline_value, item.parameter_value))

    for item in macro_results:
        if item.label == macro_baseline_label:
            continue
        rows.append(_row_for(item, macro_baseline_label, item.label))

    # Sort descending by active impact_score (column index 12)
    rows.sort(key=lambda r: float(r[12]), reverse=True)
    return rows


# ---------------------------------------------------------------------------
# Backend 1: Keyless Apps Script Web App Bridge (stdlib urllib only)
# ---------------------------------------------------------------------------


def _post_webapp_json(
    webapp_url: str,
    payload: Mapping[str, Any],
    *,
    timeout: float = 45.0,
) -> dict[str, Any]:
    """Send a JSON POST to the Google Apps Script Web App bridge and decode JSON."""
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        webapp_url,
        data=body,
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace").strip()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        raise RuntimeError(f"Web App HTTP {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Web App connection error: {exc.reason}") from exc

    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        snippet = raw[:200].replace("\n", " ")
        raise RuntimeError(
            "Web App returned non-JSON response (verify the deployment has "
            f"'Who has access: Anyone'): {snippet}"
        ) from exc

    if not isinstance(data, dict):
        raise RuntimeError(f"Unexpected Web App JSON payload type: {type(data).__name__}")
    return data


def _resolve_webapp_config(env: Mapping[str, str]) -> tuple[str | None, str | None, str | None]:
    url = (env.get("SHEETS_WEBAPP_URL") or "").strip()
    secret = (env.get("SHEETS_WEBHOOK_SECRET") or "").strip()
    if not url:
        return None, None, "SHEETS_WEBAPP_URL is not set."
    if not secret:
        return None, None, "SHEETS_WEBHOOK_SECRET is not set."
    if not (url.startswith("https://script.google.com/macros/s/") and url.endswith("/exec")):
        return (
            None,
            None,
            "SHEETS_WEBAPP_URL does not look like a deployed Apps Script Web App URL "
            "(expected 'https://script.google.com/macros/s/<DEPLOYMENT_ID>/exec'; "
            "do not use a Google Sheet URL, Apps Script editor '/edit' URL, or '/dev' test URL).",
        )
    return url, secret, None


# ---------------------------------------------------------------------------
# Backend 2: gspread + Google Cloud Service Account (optional)
# ---------------------------------------------------------------------------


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


def _open_gspread_spreadsheet(
    spreadsheet_id: str,
    creds_info: dict[str, Any],
) -> tuple[Any | None, str | None]:
    try:
        import gspread  # type: ignore[import-untyped]
        from google.oauth2.service_account import Credentials  # type: ignore[import-untyped]
    except ImportError as exc:
        return (
            None,
            f"Optional Google Sheets dependencies not installed ({exc}); "
            "install 'gspread' and 'google-auth' to enable uploads.",
        )

    credentials = Credentials.from_service_account_info(creds_info, scopes=SHEETS_SCOPES)
    client = gspread.authorize(credentials)
    return client.open_by_key(spreadsheet_id), None


def _create_unique_worksheet(spreadsheet: Any, base_title: str, rows: int, cols: int) -> Any:
    """Create a new worksheet tab, appending a suffix if ``base_title`` exists."""
    existing_titles = {ws.title for ws in spreadsheet.worksheets()}
    title = base_title
    suffix = 1
    while title in existing_titles:
        title = f"{base_title}_{suffix}"
        suffix += 1
    return spreadsheet.add_worksheet(title=title, rows=max(rows, 50), cols=max(cols, 22))


def _upsert_lever_tracker(spreadsheet: Any, lever_rows: Sequence[Sequence[Any]]) -> int:
    """Create or update the ``Lever_Tracker`` worksheet with tested lever rows."""
    tracker_title = "Lever_Tracker"
    existing_titles = {ws.title for ws in spreadsheet.worksheets()}

    if tracker_title not in existing_titles:
        tracker_ws = spreadsheet.add_worksheet(
            title=tracker_title,
            rows=max(100, len(lever_rows) + 10),
            cols=len(LEVER_TRACKER_HEADERS) + 2,
        )
        tracker_ws.update("A1", [LEVER_TRACKER_HEADERS, *lever_rows], value_input_option="USER_ENTERED")
        return len(lever_rows)

    tracker_ws = spreadsheet.worksheet(tracker_title)
    current_values = tracker_ws.get_all_values()
    if not current_values:
        tracker_ws.update("A1", [LEVER_TRACKER_HEADERS, *lever_rows], value_input_option="USER_ENTERED")
        return len(lever_rows)

    if current_values[0] != LEVER_TRACKER_HEADERS:
        tracker_ws.update("A1", [LEVER_TRACKER_HEADERS], value_input_option="USER_ENTERED")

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
            tracker_ws.update(f"A{target_row}", [list(lever_row)], value_input_option="USER_ENTERED")
            written += 1
        else:
            rows_to_append.append(list(lever_row))

    if rows_to_append:
        tracker_ws.append_rows(rows_to_append, value_input_option="USER_ENTERED")
        written += len(rows_to_append)

    return written


def _update_sim_config_status_gspread(
    spreadsheet: Any,
    status_text: str,
    last_run_tab: str,
) -> bool:
    """Update ``run_status`` and ``last_run_tab`` cells on ``Sim_Config`` if present."""
    existing_titles = {ws.title for ws in spreadsheet.worksheets()}
    if SIM_CONFIG_TAB not in existing_titles:
        return False

    ws = spreadsheet.worksheet(SIM_CONFIG_TAB)
    values = ws.get_all_values()
    updated = False
    for row_idx, row in enumerate(values, start=1):
        if not row:
            continue
        key = str(row[0]).strip()
        if key == "run_status":
            ws.update(f"B{row_idx}", [[status_text]], value_input_option="USER_ENTERED")
            updated = True
        elif key == "last_run_tab":
            ws.update(f"B{row_idx}", [[last_run_tab]], value_input_option="USER_ENTERED")
            updated = True
    return updated


# ---------------------------------------------------------------------------
# Backend 3: gsheets CLI (optional local fallback)
# ---------------------------------------------------------------------------


def _run_gsheets_cli(args: Sequence[str]) -> subprocess.CompletedProcess[str]:
    exe = shutil.which("gsheets")
    if not exe:
        raise RuntimeError("gsheets CLI is not available on PATH.")
    proc = subprocess.run([exe, *args], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(
            f"gsheets {' '.join(args)} failed (code {proc.returncode}): "
            f"{proc.stderr.strip() or proc.stdout.strip()}"
        )
    return proc


def _gsheets_cli_batch_write(spreadsheet_id: str, ops: list[dict[str, Any]]) -> None:
    with tempfile.NamedTemporaryFile(
        mode="w", suffix=".json", encoding="utf-8", delete=False
    ) as tmp:
        json.dump(ops, tmp)
        tmp_path = Path(tmp.name)
    try:
        _run_gsheets_cli(["mutate", "batch", spreadsheet_id, "-f", str(tmp_path)])
    finally:
        tmp_path.unlink(missing_ok=True)


def _gsheets_cli_list_titles(spreadsheet_id: str) -> set[str]:
    proc = _run_gsheets_cli(["readonly", "list-sheets", spreadsheet_id, "--json"])
    payload = json.loads(proc.stdout)
    sheets = payload if isinstance(payload, list) else payload.get("sheets", [])
    titles: set[str] = set()
    for item in sheets:
        if isinstance(item, dict):
            title = item.get("title") or item.get("Title") or item.get("properties", {}).get("title")
            if title:
                titles.add(str(title))
    return titles


def _resolve_backend(backend: str, env: Mapping[str, str]) -> str:
    if backend != "auto":
        return backend
    if (env.get("SHEETS_WEBAPP_URL") or "").strip():
        return "webapp"
    return "gspread"


# ---------------------------------------------------------------------------
# Public API: load_config_from_sheets & log_run_to_sheets
# ---------------------------------------------------------------------------


def load_config_from_sheets(
    *,
    spreadsheet_id: str | None = None,
    dotenv_path: Path | str = ".env",
    env: Mapping[str, str] | None = None,
    backend: str = "auto",
    create_if_missing: bool = True,
) -> tuple[SheetRunConfig | None, str]:
    """Read ``Sim_Config`` from Google Sheets into a :class:`SheetRunConfig`.

    Returns ``(config, status_message)``. When unconfigured, returns ``(None, reason)``.
    """
    if env is None:
        load_dotenv_file(dotenv_path)
        active_env: Mapping[str, str] = os.environ
    else:
        active_env = env

    resolved_backend = _resolve_backend(backend, active_env)

    if resolved_backend == "webapp":
        url, secret, err = _resolve_webapp_config(active_env)
        if url is None or secret is None:
            return None, f"{err} Using local default configuration."
        try:
            resp = _post_webapp_json(
                url,
                {
                    "secret": secret,
                    "action": "get_config",
                    "create_if_missing": create_if_missing,
                    "default_rows": build_default_sim_config_rows(),
                },
            )
            if not resp.get("ok"):
                return None, f"Web App get_config error: {resp.get('error', 'unknown error')}"
            rows = resp.get("rows") or []
            return parse_sim_config_rows(rows), "Loaded Sim_Config via keyless Apps Script Web App."
        except Exception as exc:
            return None, f"Failed to load Sim_Config via Web App: {exc}"

    target_id = (spreadsheet_id or active_env.get("SPREADSHEET_ID") or "").strip()
    if not target_id:
        return (
            None,
            "Neither SHEETS_WEBAPP_URL nor SPREADSHEET_ID is set; using local default configuration.",
        )

    if resolved_backend == "gsheets_cli":
        try:
            titles = _gsheets_cli_list_titles(target_id)
            if SIM_CONFIG_TAB not in titles:
                if not create_if_missing:
                    return None, f"{SIM_CONFIG_TAB} tab not found in spreadsheet."
                _run_gsheets_cli(["mutate", "add-sheet", target_id, "--title", SIM_CONFIG_TAB])
                default_rows = build_default_sim_config_rows()
                _gsheets_cli_batch_write(
                    target_id,
                    [{"op": "write", "range": f"{SIM_CONFIG_TAB}!A1", "data": default_rows}],
                )
                return SheetRunConfig(), f"Created default {SIM_CONFIG_TAB} tab via gsheets CLI."

            proc = _run_gsheets_cli(
                ["readonly", "read", target_id, f"{SIM_CONFIG_TAB}!A1:N60", "--json"]
            )
            raw_rows = json.loads(proc.stdout) or []
            return parse_sim_config_rows(raw_rows), f"Loaded {SIM_CONFIG_TAB} via gsheets CLI."
        except Exception as exc:
            return None, f"Failed to load {SIM_CONFIG_TAB} via gsheets CLI: {exc}"

    creds_info, creds_error = _resolve_credentials_info(active_env)
    if creds_info is None:
        return None, f"{creds_error} Using local default configuration."

    spreadsheet, open_error = _open_gspread_spreadsheet(target_id, creds_info)
    if spreadsheet is None:
        return None, open_error or "Unable to open Google Sheet."

    existing_titles = {ws.title for ws in spreadsheet.worksheets()}
    if SIM_CONFIG_TAB not in existing_titles:
        if not create_if_missing:
            return None, f"{SIM_CONFIG_TAB} tab not found in spreadsheet."
        default_rows = build_default_sim_config_rows()
        ws = spreadsheet.add_worksheet(
            title=SIM_CONFIG_TAB,
            rows=max(60, len(default_rows) + 10),
            cols=14,
        )
        ws.update("A1", default_rows, value_input_option="USER_ENTERED")
        return SheetRunConfig(), f"Created default {SIM_CONFIG_TAB} tab in Google Sheet."

    ws = spreadsheet.worksheet(SIM_CONFIG_TAB)
    rows = ws.get_all_values()
    return parse_sim_config_rows(rows), f"Loaded {SIM_CONFIG_TAB} from Google Sheet."


def _log_via_webapp(
    webapp_url: str,
    secret: str,
    sweep_results: Sequence[RolloutSummary],
    macro_results: Sequence[RolloutSummary],
    *,
    sweep_baseline_value: Any,
    macro_baseline_label: str,
    optimization_mode: OptimizationMode,
    metadata: Mapping[str, Any] | None,
    timestamp_dt: datetime,
) -> SheetsLogResult:
    """Upload run tab, upsert Lever_Tracker, and update Sim_Config via Web App bridge."""
    run_timestamp = timestamp_dt.strftime("%Y-%m-%d %H:%M:%S")
    run_tab_base = timestamp_dt.strftime("run_%Y%m%d_%H%M%S")

    sheet_rows = build_run_sheet_rows(
        run_timestamp=run_timestamp,
        run_tab=run_tab_base,
        sweep_results=sweep_results,
        macro_results=macro_results,
        metadata=metadata,
        optimization_mode=optimization_mode,
    )
    lever_rows = build_lever_tracker_rows(
        run_timestamp=run_timestamp,
        run_tab=run_tab_base,
        sweep_results=sweep_results,
        macro_results=macro_results,
        sweep_baseline_value=sweep_baseline_value,
        macro_baseline_label=macro_baseline_label,
        optimization_mode=optimization_mode,
    )

    resp = _post_webapp_json(
        webapp_url,
        {
            "secret": secret,
            "action": "log_run",
            "run_tab": run_tab_base,
            "run_rows": sheet_rows,
            "lever_headers": LEVER_TRACKER_HEADERS,
            "lever_rows": lever_rows,
            "status_text": f"COMPLETED ({run_timestamp})",
        },
    )
    if not resp.get("ok"):
        return SheetsLogResult(
            uploaded=False,
            skipped=True,
            reason=f"Web App log_run failed: {resp.get('error', 'unknown error')}",
        )

    ws_name = str(resp.get("worksheet_name") or run_tab_base)
    lever_written = int(resp.get("lever_rows_written") or len(lever_rows))
    cfg_updated = bool(resp.get("sim_config_updated", False))
    return SheetsLogResult(
        uploaded=True,
        skipped=False,
        reason=(
            f"Uploaded results to tab '{ws_name}' and updated 'Lever_Tracker' "
            "(via keyless Apps Script Web App)."
        ),
        worksheet_name=ws_name,
        lever_tracker_updated=True,
        lever_rows_written=lever_written,
        sim_config_updated=cfg_updated,
    )


def _log_via_gsheets_cli(
    spreadsheet_id: str,
    sweep_results: Sequence[RolloutSummary],
    macro_results: Sequence[RolloutSummary],
    *,
    sweep_baseline_value: Any,
    macro_baseline_label: str,
    optimization_mode: OptimizationMode,
    metadata: Mapping[str, Any] | None,
    timestamp_dt: datetime,
) -> SheetsLogResult:
    """Upload run tab, upsert Lever_Tracker, and update Sim_Config via gsheets CLI."""
    run_timestamp = timestamp_dt.strftime("%Y-%m-%d %H:%M:%S")
    run_tab_base = timestamp_dt.strftime("run_%Y%m%d_%H%M%S")

    existing_titles = _gsheets_cli_list_titles(spreadsheet_id)
    run_tab_actual = run_tab_base
    suffix = 1
    while run_tab_actual in existing_titles:
        run_tab_actual = f"{run_tab_base}_{suffix}"
        suffix += 1

    _run_gsheets_cli(["mutate", "add-sheet", spreadsheet_id, "--title", run_tab_actual])

    sheet_rows = build_run_sheet_rows(
        run_timestamp=run_timestamp,
        run_tab=run_tab_actual,
        sweep_results=sweep_results,
        macro_results=macro_results,
        metadata=metadata,
        optimization_mode=optimization_mode,
    )
    lever_rows = build_lever_tracker_rows(
        run_timestamp=run_timestamp,
        run_tab=run_tab_actual,
        sweep_results=sweep_results,
        macro_results=macro_results,
        sweep_baseline_value=sweep_baseline_value,
        macro_baseline_label=macro_baseline_label,
        optimization_mode=optimization_mode,
    )

    ops: list[dict[str, Any]] = [
        {"op": "write", "range": f"{run_tab_actual}!A1", "data": sheet_rows},
    ]

    tracker_title = "Lever_Tracker"
    if tracker_title not in existing_titles:
        _run_gsheets_cli(["mutate", "add-sheet", spreadsheet_id, "--title", tracker_title])
        ops.append(
            {
                "op": "write",
                "range": f"{tracker_title}!A1",
                "data": [LEVER_TRACKER_HEADERS, *lever_rows],
            }
        )
        lever_written = len(lever_rows)
    else:
        proc = _run_gsheets_cli(
            ["readonly", "read", spreadsheet_id, f"{tracker_title}!A1:R500", "--json"]
        )
        current_values = json.loads(proc.stdout) or []
        if not current_values:
            ops.append(
                {
                    "op": "write",
                    "range": f"{tracker_title}!A1",
                    "data": [LEVER_TRACKER_HEADERS, *lever_rows],
                }
            )
            lever_written = len(lever_rows)
        else:
            if current_values[0] != LEVER_TRACKER_HEADERS:
                ops.append(
                    {
                        "op": "write",
                        "range": f"{tracker_title}!A1",
                        "data": [LEVER_TRACKER_HEADERS],
                    }
                )
            existing_key_to_row: dict[tuple[str, str, str, str], int] = {}
            for row_idx, row in enumerate(current_values[1:], start=2):
                if len(row) >= 6:
                    key = (str(row[2]), str(row[3]), str(row[4]), str(row[5]))
                    existing_key_to_row[key] = row_idx
            rows_to_append: list[list[Any]] = []
            lever_written = 0
            for lr in lever_rows:
                key = (str(lr[2]), str(lr[3]), str(lr[4]), str(lr[5]))
                if key in existing_key_to_row:
                    ops.append(
                        {
                            "op": "write",
                            "range": f"{tracker_title}!A{existing_key_to_row[key]}",
                            "data": [list(lr)],
                        }
                    )
                    lever_written += 1
                else:
                    rows_to_append.append(list(lr))
            if rows_to_append:
                ops.append(
                    {
                        "op": "append",
                        "range": f"{tracker_title}!A1",
                        "data": rows_to_append,
                    }
                )
                lever_written += len(rows_to_append)

    sim_config_updated = False
    if SIM_CONFIG_TAB in existing_titles:
        proc = _run_gsheets_cli(
            ["readonly", "read", spreadsheet_id, f"{SIM_CONFIG_TAB}!A1:B30", "--json"]
        )
        cfg_values = json.loads(proc.stdout) or []
        for row_idx, row in enumerate(cfg_values, start=1):
            if not row:
                continue
            key = str(row[0]).strip()
            if key == "run_status":
                ops.append(
                    {
                        "op": "write",
                        "range": f"{SIM_CONFIG_TAB}!B{row_idx}",
                        "data": [[f"COMPLETED ({run_timestamp})"]],
                    }
                )
                sim_config_updated = True
            elif key == "last_run_tab":
                ops.append(
                    {
                        "op": "write",
                        "range": f"{SIM_CONFIG_TAB}!B{row_idx}",
                        "data": [[run_tab_actual]],
                    }
                )
                sim_config_updated = True

    _gsheets_cli_batch_write(spreadsheet_id, ops)

    return SheetsLogResult(
        uploaded=True,
        skipped=False,
        reason=(
            f"Uploaded results to tab '{run_tab_actual}' and updated 'Lever_Tracker' "
            "(via gsheets CLI)."
        ),
        worksheet_name=run_tab_actual,
        lever_tracker_updated=True,
        lever_rows_written=lever_written,
        sim_config_updated=sim_config_updated,
    )


def log_run_to_sheets(
    sweep_results: Sequence[RolloutSummary],
    macro_results: Sequence[RolloutSummary],
    *,
    sweep_baseline_value: Any = "baseline",
    macro_baseline_label: str = "baseline",
    optimization_mode: OptimizationMode | str = OptimizationMode.BALANCED,
    metadata: Mapping[str, Any] | None = None,
    spreadsheet_id: str | None = None,
    dotenv_path: Path | str = ".env",
    env: Mapping[str, str] | None = None,
    now: datetime | None = None,
    backend: str = "auto",
) -> SheetsLogResult:
    """Upload run results to a new timestamped tab and update ``Lever_Tracker``.

    When ``backend="auto"`` (default):
    - Uses the keyless Apps Script Web App bridge if ``SHEETS_WEBAPP_URL`` is set.
    - Otherwise uses ``gspread`` if ``SPREADSHEET_ID`` and service-account
      credentials are configured.
    - Gracefully skips upload (``skipped=True``) if unconfigured so local runs
      and tests never fail.
    """
    if env is None:
        load_dotenv_file(dotenv_path)
        active_env: Mapping[str, str] = os.environ
    else:
        active_env = env

    mode = (
        OptimizationMode.from_str(optimization_mode)
        if isinstance(optimization_mode, str)
        else optimization_mode
    )
    timestamp_dt = now if now is not None else datetime.now()
    resolved_backend = _resolve_backend(backend, active_env)

    if resolved_backend == "webapp":
        url, secret, err = _resolve_webapp_config(active_env)
        if url is None or secret is None:
            return SheetsLogResult(
                uploaded=False,
                skipped=True,
                reason=f"{err} Skipping Google Sheets upload.",
            )
        try:
            return _log_via_webapp(
                webapp_url=url,
                secret=secret,
                sweep_results=sweep_results,
                macro_results=macro_results,
                sweep_baseline_value=sweep_baseline_value,
                macro_baseline_label=macro_baseline_label,
                optimization_mode=mode,
                metadata=metadata,
                timestamp_dt=timestamp_dt,
            )
        except Exception as exc:
            return SheetsLogResult(
                uploaded=False,
                skipped=True,
                reason=f"Web App upload skipped due to error: {exc}",
            )

    target_id = (spreadsheet_id or active_env.get("SPREADSHEET_ID") or "").strip()
    if not target_id:
        return SheetsLogResult(
            uploaded=False,
            skipped=True,
            reason=(
                "Neither SHEETS_WEBAPP_URL nor SPREADSHEET_ID is set; "
                "skipping Google Sheets upload."
            ),
        )

    if resolved_backend == "gsheets_cli":
        try:
            return _log_via_gsheets_cli(
                spreadsheet_id=target_id,
                sweep_results=sweep_results,
                macro_results=macro_results,
                sweep_baseline_value=sweep_baseline_value,
                macro_baseline_label=macro_baseline_label,
                optimization_mode=mode,
                metadata=metadata,
                timestamp_dt=timestamp_dt,
            )
        except Exception as exc:
            return SheetsLogResult(
                uploaded=False,
                skipped=True,
                reason=f"gsheets CLI upload skipped due to error: {exc}",
            )

    creds_info, creds_error = _resolve_credentials_info(active_env)
    if creds_info is None:
        return SheetsLogResult(
            uploaded=False,
            skipped=True,
            reason=f"{creds_error} Skipping Google Sheets upload.",
        )

    spreadsheet, open_error = _open_gspread_spreadsheet(target_id, creds_info)
    if spreadsheet is None:
        return SheetsLogResult(
            uploaded=False,
            skipped=True,
            reason=open_error or "Unable to open Google Sheet; skipping upload.",
        )

    run_timestamp = timestamp_dt.strftime("%Y-%m-%d %H:%M:%S")
    run_tab_base = timestamp_dt.strftime("run_%Y%m%d_%H%M%S")

    sheet_rows = build_run_sheet_rows(
        run_timestamp=run_timestamp,
        run_tab=run_tab_base,
        sweep_results=sweep_results,
        macro_results=macro_results,
        metadata=metadata,
        optimization_mode=mode,
    )
    run_ws = _create_unique_worksheet(
        spreadsheet=spreadsheet,
        base_title=run_tab_base,
        rows=len(sheet_rows) + 10,
        cols=len(RUN_TABLE_HEADERS) + 2,
    )
    run_tab_actual = run_ws.title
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
        optimization_mode=mode,
    )
    lever_count = _upsert_lever_tracker(spreadsheet, lever_rows)
    sim_config_updated = _update_sim_config_status_gspread(
        spreadsheet,
        status_text=f"COMPLETED ({run_timestamp})",
        last_run_tab=run_tab_actual,
    )

    return SheetsLogResult(
        uploaded=True,
        skipped=False,
        reason=f"Uploaded results to tab '{run_tab_actual}' and updated 'Lever_Tracker'.",
        worksheet_name=run_tab_actual,
        lever_tracker_updated=True,
        lever_rows_written=lever_count,
        sim_config_updated=sim_config_updated,
    )
