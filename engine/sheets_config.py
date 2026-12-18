"""Sheet-driven configuration schema and parser for the ``Sim_Config`` tab.

Lets strategists, scouts, and drive-team members edit rule knobs, sweep targets,
optimization mode (``balanced`` / ``quals_rp`` / ``elims_win``), and 3v3 robot
profiles directly inside Google Sheets—without editing Python source files.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field, fields
from typing import Any

from engine.models import Alliance, MacroAction, RobotProfile
from engine.rollouts import OptimizationMode
from engine.rules import DEFAULT_RULES, GameRules

SIM_CONFIG_TAB = "Sim_Config"

CONFIG_HEADERS = ["parameter", "value", "group", "notes"]

PROFILE_HEADERS = [
    "robot_id",
    "alliance",
    "cycle_time",
    "auto_cycle_time",
    "score_accuracy",
    "endgame_time",
    "endgame_points",
    "endgame_reliability",
    "defense_rating",
    "defense_resistance",
    "default_macro",
    "endgame_trigger_remaining",
]

DEFAULT_SWEEP_VALUES = (14.0, 12.0, 10.0, 8.5, 7.0, 5.5)


def default_alliance_profiles() -> tuple[list[RobotProfile], list[RobotProfile]]:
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


@dataclass(frozen=True)
class SheetRunConfig:
    """Complete simulation configuration parsed from the ``Sim_Config`` tab."""

    optimization_mode: OptimizationMode = OptimizationMode.BALANCED
    n_matches: int = 200
    base_seed: int = 2026
    sweep_parameter: str = "cycle_time"
    sweep_values: tuple[Any, ...] = DEFAULT_SWEEP_VALUES
    sweep_baseline: Any = 10.0
    sweep_robot_indices: tuple[int, ...] = (0,)
    run_status: str = "IDLE"
    last_run_tab: str = ""
    rules: GameRules = field(default_factory=lambda: DEFAULT_RULES)
    red_profiles: tuple[RobotProfile, ...] = field(
        default_factory=lambda: tuple(default_alliance_profiles()[0])
    )
    blue_profiles: tuple[RobotProfile, ...] = field(
        default_factory=lambda: tuple(default_alliance_profiles()[1])
    )


def _parse_bool(raw: Any, default: bool) -> bool:
    if isinstance(raw, bool):
        return raw
    text = str(raw).strip().lower()
    if text in {"true", "1", "yes", "y", "on"}:
        return True
    if text in {"false", "0", "no", "n", "off"}:
        return False
    return default


def _parse_scalar(raw: Any) -> Any:
    """Parse a string cell value into bool, int, float, or trimmed string."""
    if isinstance(raw, (int, float, bool)):
        return raw
    text = str(raw).strip()
    lowered = text.lower()
    if lowered in {"true", "false"}:
        return lowered == "true"
    try:
        if "." not in text and "e" not in lowered:
            return int(text)
    except ValueError:
        pass
    try:
        return float(text)
    except ValueError:
        return text


def _coerce_for_target(value: Any, target_name: str, rules: GameRules) -> Any:
    """Coerce a parsed sweep scalar to match the target field's expected type."""
    if target_name.startswith("rules."):
        rule_field = target_name.split(".", 1)[1]
        if hasattr(rules, rule_field):
            sample = getattr(rules, rule_field)
            if isinstance(sample, bool):
                return _parse_bool(value, sample)
            if isinstance(sample, int):
                return int(round(float(value)))
            if isinstance(sample, float):
                return float(value)
        return _parse_scalar(value)

    if target_name in {
        "cycle_time",
        "auto_cycle_time",
        "score_accuracy",
        "endgame_time",
        "endgame_points",
        "endgame_reliability",
        "defense_rating",
        "defense_resistance",
        "endgame_trigger_remaining",
    }:
        return float(value)
    if target_name == "default_macro":
        return MacroAction(str(value).strip().lower())
    return _parse_scalar(value)


def build_default_sim_config_rows(
    config: SheetRunConfig | None = None,
) -> list[list[Any]]:
    """Build the canonical 2D cell grid for the ``Sim_Config`` control panel tab."""
    cfg = config if config is not None else SheetRunConfig()
    rules = cfg.rules

    sweep_values_str = ", ".join(str(v) for v in cfg.sweep_values)
    robot_indices_str = ", ".join(str(i) for i in cfg.sweep_robot_indices)

    rows: list[list[Any]] = [
        ["FRC 3v3 Match Sim - Control Panel (Sim_Config)", "", "", ""],
        [
            "Edit values in Column B or Robot Profiles below, then run via FRC Sim menu or local runner.",
            "",
            "",
            "",
        ],
        list(CONFIG_HEADERS),
        [
            "optimization_mode",
            cfg.optimization_mode.value,
            "run",
            "Ranking lens: balanced, quals_rp (2 RP/win + bonus RP), or elims_win (playoffs)",
        ],
        ["n_matches", cfg.n_matches, "run", "Monte Carlo matches simulated per scenario"],
        ["base_seed", cfg.base_seed, "run", "Base RNG seed for reproducible paired rollouts"],
        [
            "sweep_parameter",
            cfg.sweep_parameter,
            "run",
            "RobotProfile field (cycle_time, score_accuracy, endgame_time, ...) or rules.<field>",
        ],
        ["sweep_values", sweep_values_str, "run", "Comma-separated values to sweep"],
        ["sweep_baseline", cfg.sweep_baseline, "run", "Reference value in sweep_values for deltas"],
        [
            "sweep_robot_indices",
            robot_indices_str,
            "run",
            "Red robot slots to sweep: 0=Hero, 0,1,2=Entire Red Alliance",
        ],
        [
            "run_status",
            cfg.run_status,
            "run",
            "Set to REQUESTED (or use FRC Sim menu) to trigger a run; auto-updates on finish",
        ],
        [
            "last_run_tab",
            cfg.last_run_tab,
            "run",
            "Auto-populated with the latest run_YYYYMMDD_HHMMSS tab name",
        ],
        ["auto_duration", rules.auto_duration, "rules", "Autonomous phase duration (seconds)"],
        ["teleop_duration", rules.teleop_duration, "rules", "Teleop phase duration (seconds)"],
        ["endgame_duration", rules.endgame_duration, "rules", "Endgame phase duration (seconds)"],
        ["dt", rules.dt, "rules", "Simulation timestep resolution (seconds)"],
        ["auto_cycle_points", rules.auto_cycle_points, "rules", "Points per scored Auto cycle"],
        ["teleop_cycle_points", rules.teleop_cycle_points, "rules", "Points per scored Teleop cycle"],
        [
            "endgame_default_points",
            rules.endgame_default_points,
            "rules",
            "Reference endgame points value",
        ],
        [
            "scoring_bonus_cycles",
            rules.scoring_bonus_cycles,
            "rules",
            "Alliance scored cycles needed for the Scoring Bonus RP",
        ],
        [
            "endgame_bonus_points",
            rules.endgame_bonus_points,
            "rules",
            "Alliance endgame points needed for the Endgame Bonus RP",
        ],
        [
            "scoring_bonus_match_points",
            rules.scoring_bonus_match_points,
            "rules",
            "Optional in-match bonus points awarded when scoring threshold is crossed",
        ],
        [
            "endgame_bonus_match_points",
            rules.endgame_bonus_match_points,
            "rules",
            "Optional in-match bonus points awarded when endgame threshold is crossed",
        ],
        [
            "defense_slowdown_per_defender",
            rules.defense_slowdown_per_defender,
            "rules",
            "Fractional cycle slowdown per active opposing defender (0.0 to <1.0)",
        ],
        [
            "max_defense_slowdown",
            rules.max_defense_slowdown,
            "rules",
            "Maximum combined defense slowdown cap (0.0 to <1.0)",
        ],
        [
            "defense_auto_allowed",
            "TRUE" if rules.defense_auto_allowed else "FALSE",
            "rules",
            "Whether defense is permitted during Autonomous (TRUE/FALSE)",
        ],
        [
            "cycle_time_jitter",
            rules.cycle_time_jitter,
            "rules",
            "Uniform +/- fractional cycle-time variance per cycle",
        ],
        [],
        ["Robot Profiles (3v3 Roster Overrides)", "", "", ""],
        list(PROFILE_HEADERS),
    ]

    for profile in (*cfg.red_profiles, *cfg.blue_profiles):
        rows.append(
            [
                profile.robot_id,
                profile.alliance.value,
                profile.cycle_time,
                profile.effective_auto_cycle_time,
                profile.score_accuracy,
                profile.endgame_time,
                profile.endgame_points,
                profile.endgame_reliability,
                profile.defense_rating,
                profile.defense_resistance,
                profile.default_macro.value,
                profile.endgame_trigger_remaining,
            ]
        )

    return rows


def parse_sim_config_rows(rows: Sequence[Sequence[Any]]) -> SheetRunConfig:
    """Parse ``Sim_Config`` sheet rows into a validated :class:`SheetRunConfig`.

    Missing keys gracefully fall back to :class:`SheetRunConfig` and
    :data:`DEFAULT_RULES` defaults so partial edits never crash a run.
    """
    kv: dict[str, str] = {}
    profile_header_idx: int | None = None

    for idx, row in enumerate(rows):
        if not row:
            continue
        first_cell = str(row[0]).strip()
        if first_cell == "robot_id" and len(row) >= 3 and str(row[1]).strip() == "alliance":
            profile_header_idx = idx
            break
        if len(row) >= 2 and first_cell and first_cell.lower() != "parameter":
            kv[first_cell] = str(row[1]).strip()

    # 1. Parse GameRules overrides
    rule_kwargs: dict[str, Any] = {}
    rule_field_map = {f.name: f for f in fields(GameRules)}
    for name in rule_field_map:
        if name not in kv or kv[name] == "":
            continue
        default_val = getattr(DEFAULT_RULES, name)
        raw_val = kv[name]
        if isinstance(default_val, bool):
            rule_kwargs[name] = _parse_bool(raw_val, default_val)
        elif isinstance(default_val, int):
            rule_kwargs[name] = int(round(float(raw_val)))
        elif isinstance(default_val, float):
            rule_kwargs[name] = float(raw_val)
        else:
            rule_kwargs[name] = raw_val
    rules = GameRules(**rule_kwargs)

    # 2. Parse run controls
    mode = OptimizationMode.from_str(kv.get("optimization_mode") or "balanced")
    n_matches = int(round(float(kv["n_matches"]))) if kv.get("n_matches") else 200
    base_seed = int(round(float(kv["base_seed"]))) if kv.get("base_seed") else 2026
    sweep_param = kv.get("sweep_parameter") or "cycle_time"

    raw_sweep = kv.get("sweep_values", "")
    if raw_sweep:
        tokens = [tok.strip() for tok in raw_sweep.split(",") if tok.strip()]
        sweep_values = tuple(_coerce_for_target(tok, sweep_param, rules) for tok in tokens)
    else:
        sweep_values = DEFAULT_SWEEP_VALUES

    raw_baseline = kv.get("sweep_baseline", "")
    if raw_baseline:
        sweep_baseline = _coerce_for_target(raw_baseline, sweep_param, rules)
        if sweep_baseline not in sweep_values and sweep_values:
            sweep_baseline = sweep_values[0]
    else:
        sweep_baseline = sweep_values[0] if sweep_values else 10.0

    raw_indices = kv.get("sweep_robot_indices", "")
    if raw_indices:
        sweep_robot_indices = tuple(
            int(tok.strip()) for tok in raw_indices.split(",") if tok.strip()
        )
    else:
        sweep_robot_indices = (0,)

    run_status = kv.get("run_status") or "IDLE"
    last_run_tab = kv.get("last_run_tab") or ""

    # 3. Parse optional Robot Profiles table
    default_red, default_blue = default_alliance_profiles()
    parsed_red: list[RobotProfile] = []
    parsed_blue: list[RobotProfile] = []

    if profile_header_idx is not None:
        headers = [str(c).strip() for c in rows[profile_header_idx]]
        col_idx = {name: i for i, name in enumerate(headers)}
        for row in rows[profile_header_idx + 1 :]:
            if not row or not str(row[0]).strip():
                continue

            def _cell(col: str, fallback: Any) -> Any:
                idx_c = col_idx.get(col)
                if idx_c is None or idx_c >= len(row) or str(row[idx_c]).strip() == "":
                    return fallback
                return row[idx_c]

            alliance_val = Alliance(str(_cell("alliance", "red")).strip().lower())
            auto_ct_raw = _cell("auto_cycle_time", None)
            profile = RobotProfile(
                robot_id=str(_cell("robot_id", "robot")).strip(),
                alliance=alliance_val,
                cycle_time=float(_cell("cycle_time", 10.0)),
                auto_cycle_time=float(auto_ct_raw) if auto_ct_raw is not None else None,
                score_accuracy=float(_cell("score_accuracy", 0.90)),
                endgame_time=float(_cell("endgame_time", 8.0)),
                endgame_points=float(_cell("endgame_points", 10.0)),
                endgame_reliability=float(_cell("endgame_reliability", 0.85)),
                defense_rating=float(_cell("defense_rating", 1.0)),
                defense_resistance=float(_cell("defense_resistance", 0.0)),
                default_macro=MacroAction(str(_cell("default_macro", "cycle_score")).strip().lower()),
                endgame_trigger_remaining=float(_cell("endgame_trigger_remaining", 15.0)),
            )
            if alliance_val == Alliance.RED:
                parsed_red.append(profile)
            else:
                parsed_blue.append(profile)

    red_profiles = tuple(parsed_red) if parsed_red else tuple(default_red)
    blue_profiles = tuple(parsed_blue) if parsed_blue else tuple(default_blue)

    return SheetRunConfig(
        optimization_mode=mode,
        n_matches=n_matches,
        base_seed=base_seed,
        sweep_parameter=sweep_param,
        sweep_values=sweep_values,
        sweep_baseline=sweep_baseline,
        sweep_robot_indices=sweep_robot_indices,
        run_status=run_status,
        last_run_tab=last_run_tab,
        rules=rules,
        red_profiles=red_profiles,
        blue_profiles=blue_profiles,
    )
