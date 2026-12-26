from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any
from uuid import UUID

from app.domain.historical_intelligence import HistoricalSignal, ReliabilityLevel


class AdaptiveSignalType(Enum):
    """Classification of adaptive priority influence."""

    POSITIVE = "positive"
    NEGATIVE = "negative"
    NEUTRAL = "neutral"


@dataclass(frozen=True, slots=True)
class AdaptiveRankingSignal:
    """
    An individual explainable adjustment factor derived from a reliable historical signal.
    """

    dimension: str
    key: str
    signal_type: AdaptiveSignalType
    raw_adjustment: float
    weighted_adjustment: float
    reliability: ReliabilityLevel
    sample_size: int
    explanation: str


@dataclass(frozen=True, slots=True)
class AdaptiveOpportunityAssessment:
    """
    Complete immutable assessment of historical intelligence applied to a single candidate opportunity.
    Permanently preserves the base score and bounds any adaptive adjustments within [-6.0, +6.0].
    """

    document_id: UUID
    base_score: float
    historical_adjustment: float
    adaptive_score: float
    reliability: ReliabilityLevel
    applied_signals: tuple[AdaptiveRankingSignal, ...] = ()
    informational_signals: tuple[HistoricalSignal, ...] = ()
    is_adjustment_applied: bool = False
    explanation: str = ""
    assessed_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def __post_init__(self) -> None:
        if not (0.0 <= self.base_score <= 100.0):
            raise ValueError(f"base_score must be between 0.0 and 100.0: {self.base_score}")
        if not (0.0 <= self.adaptive_score <= 100.0):
            raise ValueError(f"adaptive_score must be between 0.0 and 100.0: {self.adaptive_score}")
        if not (-6.0 <= self.historical_adjustment <= 6.0):
            raise ValueError(
                f"historical_adjustment must be bounded between -6.0 and +6.0: {self.historical_adjustment}"
            )


@dataclass(frozen=True, slots=True)
class AdaptiveRankingResult:
    """
    Collection of ranked opportunities with both original and adaptive scores.
    """

    assessments: tuple[AdaptiveOpportunityAssessment, ...]
    total_evaluated: int
    adjusted_count: int
    unadjusted_count: int
    ranked_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
