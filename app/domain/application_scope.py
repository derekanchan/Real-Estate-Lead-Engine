from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class WorkArrangement(Enum):
    """Types of paid work arrangements accepted by the system."""

    PERMANENT = "permanent"
    FULL_TIME = "full_time"
    CONTRACT = "contract"
    FIXED_TERM = "fixed_term"
    FREELANCE = "freelance"
    PROJECT = "project"
    PART_TIME = "part_time"
    CONSULTING = "consulting"
    HOURLY = "hourly"
    GIG = "gig"


class LocationType(Enum):
    """Workplace location arrangements."""

    REMOTE = "remote"
    HYBRID = "hybrid"
    ON_SITE = "on_site"


class PriorityStrategy(Enum):
    """Strategy for ranking and prioritizing opportunities."""

    FASTEST_INCOME = "fastest_income"
    HIGHEST_REMUNERATION = "highest_remuneration"
    STRONGEST_SKILL_MATCH = "strongest_skill_match"
    BALANCED = "balanced"


@dataclass(frozen=True, slots=True)
class CompensationConstraint:
    """
    Minimum remuneration requirements.

    Represents hard thresholds below which an opportunity should be disqualified.
    """

    min_salary: float | None = None
    min_hourly_rate: float | None = None
    min_project_budget: float | None = None
    currency: str = "USD"

    def __post_init__(self) -> None:
        if self.min_salary is not None and self.min_salary < 0:
            raise ValueError(f"min_salary cannot be negative: {self.min_salary}")
        if self.min_hourly_rate is not None and self.min_hourly_rate < 0:
            raise ValueError(f"min_hourly_rate cannot be negative: {self.min_hourly_rate}")
        if self.min_project_budget is not None and self.min_project_budget < 0:
            raise ValueError(f"min_project_budget cannot be negative: {self.min_project_budget}")


@dataclass(frozen=True, slots=True)
class ScheduleConstraint:
    """
    Working-time and availability constraints.
    """

    max_hours_per_day: float | None = None
    max_hours_per_week: float | None = None
    unacceptable_shifts: tuple[str, ...] = ()
    acceptable_windows: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.max_hours_per_day is not None and self.max_hours_per_day <= 0:
            raise ValueError(f"max_hours_per_day must be positive: {self.max_hours_per_day}")
        if self.max_hours_per_week is not None and self.max_hours_per_week <= 0:
            raise ValueError(f"max_hours_per_week must be positive: {self.max_hours_per_week}")
        if (
            self.max_hours_per_day is not None
            and self.max_hours_per_week is not None
            and self.max_hours_per_day * 7 < self.max_hours_per_week
        ):
            raise ValueError(
                f"max_hours_per_week ({self.max_hours_per_week}) cannot exceed 7 * max_hours_per_day ({self.max_hours_per_day * 7})"
            )


@dataclass(frozen=True, slots=True)
class ApplicationScope:
    """
    Represents the user's active, configurable application criteria.

    Distinguishes between hard constraints (disqualifying conditions)
    and preferences (scoring/ranking factors).
    """

    # --- HARD CONSTRAINTS (Violations cause disqualification) ---
    accepted_arrangements: frozenset[WorkArrangement] = field(
        default_factory=lambda: frozenset(WorkArrangement)
    )
    accepted_locations: frozenset[LocationType] = field(
        default_factory=lambda: frozenset(LocationType)
    )
    required_skills: tuple[str, ...] = ()
    min_years_experience: float | None = None
    exclusions: tuple[str, ...] = ()
    compensation: CompensationConstraint | None = None
    schedule: ScheduleConstraint | None = None

    # --- PREFERENCES (Improve matching score without disqualifying) ---
    preferred_skills: tuple[str, ...] = ()
    preferred_arrangements: frozenset[WorkArrangement] = field(default_factory=frozenset)
    preferred_locations: frozenset[LocationType] = field(default_factory=frozenset)
    preferred_industries: tuple[str, ...] = ()

    # --- OPERATIONAL TARGETS & STRATEGY ---
    daily_opportunity_target: int = 10
    minimum_match_score: float = 70.0
    priority_strategy: PriorityStrategy = PriorityStrategy.BALANCED

    def __post_init__(self) -> None:
        if self.daily_opportunity_target <= 0:
            raise ValueError(
                f"daily_opportunity_target must be a positive integer: {self.daily_opportunity_target}"
            )
        if not (0.0 <= self.minimum_match_score <= 100.0):
            raise ValueError(
                f"minimum_match_score must be between 0.0 and 100.0: {self.minimum_match_score}"
            )
        if self.min_years_experience is not None and self.min_years_experience < 0:
            raise ValueError(
                f"min_years_experience cannot be negative: {self.min_years_experience}"
            )
        if self.accepted_arrangements and self.preferred_arrangements:
            unacceptable_preferences = self.preferred_arrangements - self.accepted_arrangements
            if unacceptable_preferences:
                raise ValueError(
                    f"preferred_arrangements contains arrangements not in accepted_arrangements: {unacceptable_preferences}"
                )
        if self.accepted_locations and self.preferred_locations:
            unacceptable_locations = self.preferred_locations - self.accepted_locations
            if unacceptable_locations:
                raise ValueError(
                    f"preferred_locations contains locations not in accepted_locations: {unacceptable_locations}"
                )

    @classmethod
    def personalized(cls) -> ApplicationScope:
        """
        Operator personalized professional capability profile.
        Primary: Digital Marketing, SEO, AI Marketing, Marketing Automation, WordPress.
        Secondary: Content Strategy, Copywriting, AI-Assisted Marketing Operations.
        Technical Support: HTML, CSS, JavaScript, Python.
        """
        return cls(
            required_skills=(),
            preferred_skills=(
                "Digital Marketing",
                "SEO",
                "AI Marketing",
                "Marketing Automation",
                "WordPress",
                "Content Strategy",
                "Copywriting",
                "AI-Assisted Marketing Operations",
                "HTML",
                "CSS",
                "JavaScript",
                "Python",
            ),
            accepted_locations=frozenset({LocationType.REMOTE, LocationType.HYBRID, LocationType.ON_SITE}),
            preferred_locations=frozenset({LocationType.REMOTE}),
            accepted_arrangements=frozenset({WorkArrangement.FULL_TIME, WorkArrangement.PERMANENT}),
            preferred_arrangements=frozenset({WorkArrangement.FULL_TIME}),
            exclusions=(
                "Account Executive",
                "Recruiter",
                "Sales Manager",
                "Corporate Counsel",
                "Sales Operations",
                "Accountant",
                "Sales Executive",
            ),
            daily_opportunity_target=10,
            minimum_match_score=70.0,
            priority_strategy=PriorityStrategy.BALANCED,
        )

    @classmethod
    def real_estate(cls) -> ApplicationScope:
        """
        Real Estate Lead Engine scope accepting residential, commercial, and advisory
        opportunities evaluated via YAML market profiles without marketing capability caps.
        """
        return cls(
            accepted_locations=frozenset(LocationType),
            accepted_arrangements=frozenset(WorkArrangement),
            preferred_industries=("Real Estate",),
            exclusions=(
                "Unregistered Broker",
                "Spam",
                "Do Not Disturb",
            ),
            daily_opportunity_target=25,
            minimum_match_score=50.0,
            priority_strategy=PriorityStrategy.BALANCED,
        )
