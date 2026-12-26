from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any
from uuid import UUID


class ReliabilityLevel(Enum):
    """Reliability confidence of historical data based on sample size and distribution."""

    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    INSUFFICIENT_DATA = "insufficient_data"


@dataclass(frozen=True, slots=True)
class DimensionPerformance:
    """
    Empirical conversion and response performance for a single dimension slice
    (e.g., a specific work arrangement, source, priority tier, or skill).
    """

    dimension_name: str
    dimension_value: str
    total_opportunities: int
    applications: int
    responses: int
    interviews: int
    offers: int
    wins: int
    rejections: int
    no_responses: int
    response_rate: float | None = None
    interview_rate: float | None = None
    offer_rate: float | None = None
    win_rate: float | None = None
    rejection_rate: float | None = None
    no_response_rate: float | None = None
    avg_response_time_hours: float | None = None

    def __post_init__(self) -> None:
        if self.total_opportunities < 0 or self.applications < 0:
            raise ValueError("Counts cannot be negative")


@dataclass(frozen=True, slots=True)
class ScoreBandPerformance:
    """
    Historical conversion performance for an opportunity score bracket.
    """

    band_name: str
    min_score: float
    max_score: float
    total_opportunities: int
    applications: int
    responses: int
    interviews: int
    offers: int
    wins: int
    response_rate: float | None = None
    interview_rate: float | None = None
    win_rate: float | None = None

    def __post_init__(self) -> None:
        if not (0.0 <= self.min_score <= self.max_score <= 100.0):
            raise ValueError(f"Invalid score band range: [{self.min_score}, {self.max_score}]")


@dataclass(frozen=True, slots=True)
class HistoricalSignal:
    """
    Deterministic informational signal derived from historical outcomes.
    Informs future scoring/ranking without modifying hard constraints or ApplicationScope.
    """

    signal_type: str
    dimension: str
    key: str
    description: str
    sample_size: int
    reliability: ReliabilityLevel
    metric_value: float | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class HistoricalOutcomeMetrics:
    """
    Deterministic aggregated historical metrics across all recorded outcomes.
    Explicitly distinguishes zero events from missing data (None).
    """

    total_opportunities: int
    opportunities_selected: int
    applications_made: int
    responses_received: int
    interviews_held: int
    offers_received: int
    wins_secured: int
    rejections_received: int
    no_responses_recorded: int
    overall_response_rate: float | None
    overall_interview_rate: float | None
    overall_offer_rate: float | None
    overall_win_rate: float | None
    overall_rejection_rate: float | None
    overall_no_response_rate: float | None
    avg_response_time_hours: float | None
    median_response_time_hours: float | None
    total_earned_compensation: float | None
    arrangements: tuple[DimensionPerformance, ...] = ()
    sources: tuple[DimensionPerformance, ...] = ()
    priority_tiers: tuple[DimensionPerformance, ...] = ()
    score_bands: tuple[ScoreBandPerformance, ...] = ()
    recommendations: tuple[DimensionPerformance, ...] = ()
    skills: tuple[DimensionPerformance, ...] = ()
    calculated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


@dataclass(frozen=True, slots=True)
class HistoricalIntelligenceReport:
    """
    Complete historical intelligence report containing aggregated metrics,
    statistical reliability assessment, and actionable signals.
    """

    metrics: HistoricalOutcomeMetrics
    reliability: ReliabilityLevel
    signals: tuple[HistoricalSignal, ...]
    minimum_sample_threshold: int = 5
    generated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


@dataclass(frozen=True, slots=True)
class HistoricalSignalAssessment:
    """
    Assessment of how historical evidence aligns with a given candidate opportunity.
    Does NOT alter the base score or ApplicationScope constraints.
    """

    document_id: UUID
    relevant_signals: tuple[HistoricalSignal, ...]
    historical_response_expectation: str
    confidence: ReliabilityLevel
    sample_support: int
    notes: tuple[str, ...] = ()
