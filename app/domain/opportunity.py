from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from uuid import UUID, uuid4

from app.domain.opportunity_recommendation import Recommendation
from app.domain.opportunity_score import PriorityTier


class PipelineStatus(Enum):
    """Lifecycle state of an opportunity within the processing and application pipeline."""

    DISCOVERED = "discovered"
    EVALUATED = "evaluated"
    QUEUED = "queued"
    REVIEWED = "reviewed"
    APPLIED = "applied"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"
    COMPLETED = "completed"


@dataclass(frozen=True, slots=True)
class Opportunity:
    """
    Persisted entity representing an actionable job or work opportunity
    derived from a source RawDocument and evaluated by the intelligence pipeline.
    """

    source_document_id: UUID
    recommendation: Recommendation
    opportunity_score: float
    priority: PriorityTier
    id: UUID = field(default_factory=uuid4)
    status: PipelineStatus = PipelineStatus.EVALUATED
    recommendation_confidence: float = 1.0
    evaluated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    selected_at: datetime | None = None
    queue_position: int | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def __post_init__(self) -> None:
        if not (0.0 <= self.opportunity_score <= 100.0):
            raise ValueError(
                f"opportunity_score must be between 0.0 and 100.0: {self.opportunity_score}"
            )
        if not (0.0 <= self.recommendation_confidence <= 1.0):
            raise ValueError(
                f"recommendation_confidence must be between 0.0 and 1.0: {self.recommendation_confidence}"
            )
        if self.queue_position is not None and self.queue_position <= 0:
            raise ValueError(
                f"queue_position must be positive when set: {self.queue_position}"
            )
