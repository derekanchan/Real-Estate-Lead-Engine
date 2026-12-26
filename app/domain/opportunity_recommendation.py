from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING
from uuid import UUID

if TYPE_CHECKING:
    from app.domain.opportunity_score import PriorityTier
    from app.services.application_scope_evaluator import EvaluationStatus


class Recommendation(Enum):
    """Actionable recommendation for an evaluated opportunity."""

    APPLY = "apply"
    REVIEW = "review"
    SKIP = "skip"


@dataclass(frozen=True, slots=True)
class RecommendationFactor:
    """An explainable factor contributing to the final recommendation."""

    criterion: str
    reason: str
    is_critical: bool = False
    evidence_ids: tuple[UUID, ...] = ()


@dataclass(frozen=True, slots=True)
class OpportunityRecommendationResult:
    """
    Complete immutable result of opportunity recommendation decision.
    """

    recommendation: Recommendation
    opportunity_score: float
    priority: PriorityTier
    eligibility_status: EvaluationStatus
    confidence: float
    summary_reason: str
    blocking_factors: tuple[RecommendationFactor, ...] = ()
    review_factors: tuple[RecommendationFactor, ...] = ()
    positive_factors: tuple[RecommendationFactor, ...] = ()
    unknown_factors: tuple[RecommendationFactor, ...] = ()
    supporting_evidence_ids: tuple[UUID, ...] = ()

    def __post_init__(self) -> None:
        if not (0.0 <= self.confidence <= 1.0):
            raise ValueError(f"confidence must be between 0.0 and 1.0: {self.confidence}")
        if not (0.0 <= self.opportunity_score <= 100.0):
            raise ValueError(f"opportunity_score must be between 0.0 and 100.0: {self.opportunity_score}")

        status_val = getattr(self.eligibility_status, "value", str(self.eligibility_status))
        if status_val == "disqualified" and self.recommendation != Recommendation.SKIP:
            raise ValueError(
                "Safety Violation: Disqualified opportunity must produce a SKIP recommendation."
            )
