"""Core data models for the FRC 3v3 match simulator."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from engine.rules import DEFAULT_RULES, GameRules


class MatchPhase(str, Enum):
    """Discrete phases of an FRC match."""

    AUTO = "auto"
    TELEOP = "teleop"
    ENDGAME = "endgame"
    DONE = "done"


class MacroAction(str, Enum):
    """High-level strategic macro actions a robot can execute each timestep."""

    CYCLE_SCORE = "cycle_score"
    PLAY_DEFENSE = "play_defense"
    START_ENDGAME = "start_endgame"
    IDLE = "idle"


class Alliance(str, Enum):
    """FRC alliance identifier."""

    RED = "red"
    BLUE = "blue"


@dataclass(frozen=True)
class RobotProfile:
    """Static capability parameters for a single FRC robot.

    Attributes:
        robot_id: Human-readable identifier (e.g., ``"red_1"`` or ``"254"``).
        alliance: Alliance color (:class:`Alliance`).
        cycle_time: Mean seconds per scoring cycle during Teleop.
        score_accuracy: Probability in ``[0, 1]`` that a completed cycle scores.
        auto_cycle_time: Optional mean seconds per cycle in Auto (defaults to
            ``cycle_time`` when ``None``).
        endgame_time: Seconds required to complete the endgame task (e.g., climb).
        endgame_points: Points earned upon successful endgame completion.
        endgame_reliability: Probability in ``[0, 1]`` that an endgame attempt succeeds.
        defense_rating: Relative effectiveness when playing defense (``1.0`` is nominal).
        defense_resistance: Fraction in ``[0, 0.8]`` by which incoming defense
            slowdown is reduced (models agility/drivetrain strength).
        default_macro: Baseline macro action during Teleop.
        endgame_trigger_remaining: Remaining match time (seconds) at which the
            default policy switches this robot to :attr:`MacroAction.START_ENDGAME`.
    """

    robot_id: str
    alliance: Alliance = Alliance.RED
    cycle_time: float = 10.0
    score_accuracy: float = 0.90
    auto_cycle_time: float | None = None
    endgame_time: float = 8.0
    endgame_points: float = 10.0
    endgame_reliability: float = 0.85
    defense_rating: float = 1.0
    defense_resistance: float = 0.0
    default_macro: MacroAction = MacroAction.CYCLE_SCORE
    endgame_trigger_remaining: float = 15.0

    def __post_init__(self) -> None:
        if self.cycle_time <= 0:
            raise ValueError(f"cycle_time must be > 0, got {self.cycle_time}")
        if self.auto_cycle_time is not None and self.auto_cycle_time <= 0:
            raise ValueError(f"auto_cycle_time must be > 0, got {self.auto_cycle_time}")
        if not (0.0 <= self.score_accuracy <= 1.0):
            raise ValueError(f"score_accuracy must be in [0, 1], got {self.score_accuracy}")
        if self.endgame_time < 0:
            raise ValueError(f"endgame_time must be >= 0, got {self.endgame_time}")
        if self.endgame_points < 0:
            raise ValueError(f"endgame_points must be >= 0, got {self.endgame_points}")
        if not (0.0 <= self.endgame_reliability <= 1.0):
            raise ValueError(
                f"endgame_reliability must be in [0, 1], got {self.endgame_reliability}"
            )
        if self.defense_rating < 0:
            raise ValueError(f"defense_rating must be >= 0, got {self.defense_rating}")
        if not (0.0 <= self.defense_resistance <= 0.8):
            raise ValueError(
                f"defense_resistance must be in [0, 0.8], got {self.defense_resistance}"
            )
        if self.endgame_trigger_remaining < 0:
            raise ValueError(
                f"endgame_trigger_remaining must be >= 0, got {self.endgame_trigger_remaining}"
            )

    @property
    def effective_auto_cycle_time(self) -> float:
        """Mean cycle time used during the Autonomous phase."""
        return self.auto_cycle_time if self.auto_cycle_time is not None else self.cycle_time


@dataclass
class RobotRuntime:
    """Mutable per-match runtime state for an active robot."""

    profile: RobotProfile
    current_action: MacroAction = MacroAction.CYCLE_SCORE
    cycle_progress: float = 0.0
    target_cycle_duration: float = 0.0
    cycles_completed: int = 0
    cycles_scored: int = 0
    endgame_progress: float = 0.0
    endgame_attempted: bool = False
    endgame_completed: bool = False
    endgame_succeeded: bool = False
    points_contributed: float = 0.0
    time_defending: float = 0.0


@dataclass
class MatchState:
    """Complete mutable state of an in-progress or completed 3v3 FRC match."""

    red_robots: list[RobotRuntime] = field(default_factory=list)
    blue_robots: list[RobotRuntime] = field(default_factory=list)
    rules: GameRules = field(default_factory=lambda: DEFAULT_RULES)
    time_elapsed: float = 0.0
    phase: MatchPhase = MatchPhase.AUTO
    red_score: float = 0.0
    blue_score: float = 0.0
    red_cycles_scored: int = 0
    blue_cycles_scored: int = 0
    red_endgame_score: float = 0.0
    blue_endgame_score: float = 0.0
    red_scoring_bonus: bool = False
    blue_scoring_bonus: bool = False
    red_endgame_bonus: bool = False
    blue_endgame_bonus: bool = False

    @property
    def total_duration(self) -> float:
        """Total scheduled match length in seconds."""
        return self.rules.total_duration

    @property
    def time_remaining(self) -> float:
        """Remaining match time in seconds, clamped to ``>= 0``."""
        return max(0.0, self.total_duration - self.time_elapsed)

    @property
    def is_done(self) -> bool:
        """Return ``True`` once the match has reached :attr:`MatchPhase.DONE`."""
        return self.phase == MatchPhase.DONE

    @property
    def red_bonus_achieved(self) -> bool:
        """Return ``True`` if Red achieved the primary scoring bonus threshold."""
        return self.red_scoring_bonus

    @property
    def blue_bonus_achieved(self) -> bool:
        """Return ``True`` if Blue achieved the primary scoring bonus threshold."""
        return self.blue_scoring_bonus

    @property
    def score_margin(self) -> float:
        """Red score minus Blue score."""
        return self.red_score - self.blue_score

    @property
    def winner(self) -> str:
        """Match outcome from Red's perspective: ``'red'``, ``'blue'``, or ``'tie'``."""
        if self.red_score > self.blue_score:
            return Alliance.RED.value
        if self.blue_score > self.red_score:
            return Alliance.BLUE.value
        return "tie"
