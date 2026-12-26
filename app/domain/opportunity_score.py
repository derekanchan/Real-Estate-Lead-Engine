from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING
from uuid import UUID

if TYPE_CHECKING:
    from app.domain.application_scope import PriorityStrategy


class PriorityTier(Enum):
    """Priority tier for surfaced opportunities."""

    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    DISQUALIFIED = "disqualified"


class ScoreFactorType(Enum):
    """Classification of scoring factors."""

    POSITIVE = "positive"
    NEGATIVE = "negative"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class ScoreFactor:
    """An individual explainable factor contributing to the opportunity score."""

    dimension: str
    factor_type: ScoreFactorType
    contribution: float
    explanation: str
    evidence_ids: tuple[UUID, ...] = ()


@dataclass(frozen=True, slots=True)
class DimensionScore:
    """Score breakdown for a specific evaluation dimension."""

    dimension: str
    score: float
    weight: float
    weighted_score: float
    explanation: str
    is_unknown: bool = False


@dataclass(frozen=True, slots=True)
class OpportunityScoreResult:
    """
    Complete immutable result of scoring and prioritization for an opportunity.
    """

    overall_score: float
    priority: PriorityTier
    is_eligible: bool
    dimension_scores: tuple[DimensionScore, ...]
    positive_factors: tuple[ScoreFactor, ...]
    negative_factors: tuple[ScoreFactor, ...]
    unknown_factors: tuple[ScoreFactor, ...]
    daily_opportunity_target: int
    priority_strategy: PriorityStrategy
    explanation: str

    def __post_init__(self) -> None:
        if not (0.0 <= self.overall_score <= 100.0):
            raise ValueError(f"overall_score must be between 0.0 and 100.0: {self.overall_score}")
        if not self.is_eligible and self.priority != PriorityTier.DISQUALIFIED:
            raise ValueError("Ineligible opportunities must have priority=DISQUALIFIED.")
