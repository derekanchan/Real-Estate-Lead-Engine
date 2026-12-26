from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING
from uuid import UUID

if TYPE_CHECKING:
    from app.domain.application_scope import PriorityStrategy
    from app.domain.opportunity_recommendation import Recommendation
    from app.domain.opportunity_score import PriorityTier


@dataclass(frozen=True, slots=True)
class QueuedOpportunity:
    """
    An individual opportunity selected into the daily queue.
    """

    document_id: UUID
    recommendation: Recommendation
    opportunity_score: float
    priority: PriorityTier
    confidence: float
    ranking_position: int
    selection_reason: str
    supporting_evidence_ids: tuple[UUID, ...] = ()
    adaptive_score: float | None = None
    historical_adjustment: float | None = None
    adaptive_explanation: str | None = None

    def __post_init__(self) -> None:
        if self.ranking_position <= 0:
            raise ValueError(f"ranking_position must be positive: {self.ranking_position}")
        if not (0.0 <= self.opportunity_score <= 100.0):
            raise ValueError(f"opportunity_score must be between 0.0 and 100.0: {self.opportunity_score}")
        if self.adaptive_score is not None and not (0.0 <= self.adaptive_score <= 100.0):
            raise ValueError(f"adaptive_score must be between 0.0 and 100.0: {self.adaptive_score}")
        if self.historical_adjustment is not None and not (-6.0 <= self.historical_adjustment <= 6.0):
            raise ValueError(f"historical_adjustment must be between -6.0 and 6.0: {self.historical_adjustment}")
        if not (0.0 <= self.confidence <= 1.0):
            raise ValueError(f"confidence must be between 0.0 and 1.0: {self.confidence}")


@dataclass(frozen=True, slots=True)
class DailyOpportunityQueue:
    """
    Immutable collection representing the prioritized daily opportunity queue.
    """

    selected_opportunities: tuple[QueuedOpportunity, ...]
    daily_target: int
    total_considered: int
    total_qualifying: int
    apply_count: int
    review_count: int
    skipped_count: int
    priority_strategy: PriorityStrategy

    def __post_init__(self) -> None:
        if self.daily_target <= 0:
            raise ValueError(f"daily_target must be positive: {self.daily_target}")
        if len(self.selected_opportunities) > self.daily_target:
            raise ValueError(
                f"Selected opportunities ({len(self.selected_opportunities)}) cannot exceed daily_target ({self.daily_target})"
            )
