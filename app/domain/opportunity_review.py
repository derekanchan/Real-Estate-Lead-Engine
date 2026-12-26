from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from uuid import UUID

from app.domain.opportunity import Opportunity, PipelineStatus
from app.domain.opportunity_outcome import OpportunityOutcome, OutcomeEvent


class ReviewVerdict(Enum):
    """
    Authoritative operator review verdicts for Step 2.
    """
    APPROVE = "approve"
    REJECT = "reject"
    HOLD = "hold"


@dataclass(frozen=True, slots=True)
class ReviewDecision:
    """
    Immutable specification of an operator review decision on an opportunity.
    """
    opportunity_id: UUID
    verdict: ReviewVerdict
    reason: str | None = None
    notes: str | None = None
    reviewer: str | None = None
    reviewed_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def __post_init__(self) -> None:
        if not isinstance(self.opportunity_id, UUID):
            raise ValueError(f"opportunity_id must be a UUID instance, got {type(self.opportunity_id)}")
        if not isinstance(self.verdict, ReviewVerdict):
            raise ValueError(f"verdict must be a ReviewVerdict instance, got {type(self.verdict)}")


@dataclass(frozen=True, slots=True)
class MaterializedOpportunity:
    """
    Result of materializing a single queued opportunity into persistent records.
    """
    opportunity: Opportunity
    outcome: OpportunityOutcome
    is_newly_materialized: bool = True


@dataclass(frozen=True, slots=True)
class QueueMaterializationSummary:
    """
    Aggregate summary of materializing a DailyOpportunityQueue into persistent storage.
    """
    queue_total: int
    materialized_count: int
    existing_count: int
    items: tuple[MaterializedOpportunity, ...]
    materialized_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


@dataclass(frozen=True, slots=True)
class ReviewResult:
    """
    Immutable outcome of an operator review action.
    """
    opportunity: Opportunity
    outcome: OpportunityOutcome
    event: OutcomeEvent
    decision: ReviewDecision
    previous_pipeline_status: PipelineStatus
    resulting_pipeline_status: PipelineStatus
    previous_outcome_status: str
    resulting_outcome_status: str
