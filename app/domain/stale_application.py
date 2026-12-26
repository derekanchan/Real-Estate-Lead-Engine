from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from uuid import UUID

from app.domain.opportunity import Opportunity
from app.domain.opportunity_outcome import OpportunityOutcome, OutcomeEvent


@dataclass(frozen=True, slots=True)
class FollowUpConfig:
    """
    Configuration parameters for stale application detection and follow-up automation.
    """
    stale_threshold_days: float = 7.0
    follow_up_cooldown_days: float = 5.0
    max_follow_up_attempts: int = 2
    auto_timeout_days: float = 30.0

    def __post_init__(self) -> None:
        if self.stale_threshold_days <= 0:
            raise ValueError(f"stale_threshold_days must be positive: {self.stale_threshold_days}")
        if self.follow_up_cooldown_days <= 0:
            raise ValueError(f"follow_up_cooldown_days must be positive: {self.follow_up_cooldown_days}")
        if self.max_follow_up_attempts <= 0:
            raise ValueError(f"max_follow_up_attempts must be positive: {self.max_follow_up_attempts}")
        if self.auto_timeout_days <= self.stale_threshold_days:
            raise ValueError("auto_timeout_days must be greater than stale_threshold_days")


@dataclass(frozen=True, slots=True)
class StaleAssessment:
    """
    Evaluation assessment of an application's staleness and follow-up readiness.
    """
    opportunity_id: UUID
    is_stale: bool
    age_days: float
    is_eligible_for_follow_up: bool
    eligibility_reason: str
    existing_follow_up_count: int
    latest_follow_up_at: datetime | None = None
    next_eligible_follow_up_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class StaleScanSummary:
    """
    Aggregate summary of a stale applications scan across the repository.
    """
    total_scanned: int
    stale_count: int
    eligible_count: int
    assessments: tuple[StaleAssessment, ...]
    scanned_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


@dataclass(frozen=True, slots=True)
class FollowUpRecordRequest:
    """
    Immutable request to record a follow-up action on an applied opportunity.
    """
    opportunity_id: UUID
    channel: str = "email"
    notes: str | None = None
    performed_by: str = "operator"
    sent_at: datetime | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.opportunity_id, UUID):
            raise ValueError(f"opportunity_id must be a UUID instance, got {type(self.opportunity_id)}")
        if not self.channel or not self.channel.strip():
            raise ValueError("channel must be a non-empty string.")


@dataclass(frozen=True, slots=True)
class FollowUpRecordResult:
    """
    Immutable outcome of recording a follow-up action.
    """
    opportunity: Opportunity
    outcome: OpportunityOutcome
    event: OutcomeEvent
    attempt_number: int
    channel: str
    performed_by: str
    sent_at: datetime
    notes: str | None = None
