"""Modular FRC game rules configuration.

Edit the fields in :class:`GameRules` right after Kickoff to reflect the real
season's match timing, scoring values, ranking-point (RP) bonus thresholds, and
defense mechanics—without rewriting the core simulation loop in
``engine/simulator.py``.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class GameRules:
    """Season-specific FRC match rules and physics/stochastic parameters.

    Defaults represent a balanced generic 2:30 (150-second) FRC game suitable
    for pre-kickoff testing and early-season template modeling.
    """

    # Match timing (seconds)
    auto_duration: float = 15.0
    teleop_duration: float = 115.0
    endgame_duration: float = 20.0
    dt: float = 1.0

    # Scoring values (points)
    auto_cycle_points: float = 6.0
    teleop_cycle_points: float = 5.0
    endgame_default_points: float = 10.0

    # Bonus / Ranking Point (RP) thresholds
    scoring_bonus_cycles: int = 30
    endgame_bonus_points: float = 18.0
    # Optional in-match bonus points awarded once when a threshold is crossed
    scoring_bonus_match_points: float = 0.0
    endgame_bonus_match_points: float = 0.0

    # Defense mechanics
    defense_slowdown_per_defender: float = 0.28
    max_defense_slowdown: float = 0.60
    defense_auto_allowed: bool = False

    # Stochastic variance (applied via seeded random.Random)
    cycle_time_jitter: float = 0.12
    min_cycle_time: float = 0.5

    def __post_init__(self) -> None:
        if self.auto_duration < 0 or self.teleop_duration < 0 or self.endgame_duration < 0:
            raise ValueError("Phase durations must be non-negative.")
        if self.total_duration <= 0:
            raise ValueError("Total match duration must be strictly positive.")
        if self.dt <= 0:
            raise ValueError("Simulation timestep dt must be strictly positive.")
        if not (0.0 <= self.defense_slowdown_per_defender < 1.0):
            raise ValueError("defense_slowdown_per_defender must be in [0.0, 1.0).")
        if not (0.0 <= self.max_defense_slowdown < 1.0):
            raise ValueError("max_defense_slowdown must be in [0.0, 1.0).")
        if not (0.0 <= self.cycle_time_jitter < 1.0):
            raise ValueError("cycle_time_jitter must be in [0.0, 1.0).")
        if self.min_cycle_time <= 0:
            raise ValueError("min_cycle_time must be strictly positive.")
        if self.scoring_bonus_cycles < 0 or self.endgame_bonus_points < 0:
            raise ValueError("Bonus thresholds must be non-negative.")

    @property
    def teleop_end_time(self) -> float:
        """Elapsed seconds at which Teleop transitions into Endgame."""
        return self.auto_duration + self.teleop_duration

    @property
    def total_duration(self) -> float:
        """Total match duration in seconds."""
        return self.auto_duration + self.teleop_duration + self.endgame_duration


DEFAULT_RULES = GameRules()
