from __future__ import annotations

from typing import Protocol, Sequence
from uuid import UUID

from app.domain.application_scope import WorkArrangement
from app.domain.historical_intelligence import (
    HistoricalIntelligenceReport,
    HistoricalSignal,
    HistoricalSignalAssessment,
    ReliabilityLevel,
)
from app.domain.opportunity_outcome import OpportunityOutcome
from app.domain.opportunity_recommendation import Recommendation
from app.domain.opportunity_score import PriorityTier
from app.domain.raw_document import SourceType
from app.services.historical_outcome_service import HistoricalOutcomeService


class HistoricalIntelligenceProvider(Protocol):
    """
    Protocol defining the contract for assessing candidate opportunities
    against empirical historical outcome signals.
    """

    def assess_opportunity(
        self,
        document_id: UUID,
        recommendation: Recommendation,
        opportunity_score: float,
        priority: PriorityTier,
        work_arrangement: WorkArrangement | None = None,
        source: SourceType | str | None = None,
        skills: Sequence[str] = (),
    ) -> HistoricalSignalAssessment:
        """
        Produce a non-invasive historical assessment for a candidate opportunity.
        Must NOT mutate or override ApplicationScope or OpportunityScoreResult.
        """
        ...


class DeterministicHistoricalIntelligenceProvider:
    """
    Concrete implementation of HistoricalIntelligenceProvider that evaluates candidate
    features against empirical metrics and signals.
    """

    def __init__(
        self,
        historical_outcomes: Sequence[OpportunityOutcome] = (),
        outcome_service: HistoricalOutcomeService | None = None,
    ) -> None:
        self._outcome_service = outcome_service or HistoricalOutcomeService()
        self._report: HistoricalIntelligenceReport = self._outcome_service.generate_intelligence_report(
            historical_outcomes
        )

    @property
    def intelligence_report(self) -> HistoricalIntelligenceReport:
        """Retrieve the underlying aggregated intelligence report."""
        return self._report

    def assess_opportunity(
        self,
        document_id: UUID,
        recommendation: Recommendation,
        opportunity_score: float,
        priority: PriorityTier,
        work_arrangement: WorkArrangement | None = None,
        source: SourceType | str | None = None,
        skills: Sequence[str] = (),
    ) -> HistoricalSignalAssessment:
        """
        Evaluate candidate opportunity attributes against active historical signals.
        """
        matching_signals: list[HistoricalSignal] = []
        notes: list[str] = []

        if self._report.reliability == ReliabilityLevel.INSUFFICIENT_DATA:
            return HistoricalSignalAssessment(
                document_id=document_id,
                relevant_signals=(),
                historical_response_expectation="unknown",
                confidence=ReliabilityLevel.INSUFFICIENT_DATA,
                sample_support=self._report.metrics.applications_made,
                notes=("Insufficient historical samples to form predictive expectation.",),
            )

        # Match arrangement signals
        if work_arrangement is not None:
            arr_val = work_arrangement.value
            for sig in self._report.signals:
                if sig.dimension == "work_arrangement" and sig.key == arr_val:
                    matching_signals.append(sig)
                    notes.append(sig.description)

        # Match source signals
        if source is not None:
            src_val = source.value if hasattr(source, "value") else str(source)
            for sig in self._report.signals:
                if sig.dimension == "source" and sig.key == src_val:
                    matching_signals.append(sig)
                    notes.append(sig.description)

        # Match score band signals
        for sig in self._report.signals:
            if sig.dimension == "score_band":
                # Check if opportunity_score is in this band
                for band in self._report.metrics.score_bands:
                    if band.band_name == sig.key and band.min_score <= opportunity_score <= band.max_score:
                        matching_signals.append(sig)
                        notes.append(sig.description)

        # Determine overall historical response expectation
        expectation = "neutral"
        if any(s.signal_type.startswith("high_performing") for s in matching_signals):
            expectation = "favorable"
        elif any(s.signal_type.startswith("underperforming") for s in matching_signals):
            expectation = "unfavorable"

        return HistoricalSignalAssessment(
            document_id=document_id,
            relevant_signals=tuple(matching_signals),
            historical_response_expectation=expectation,
            confidence=self._report.reliability,
            sample_support=self._report.metrics.applications_made,
            notes=tuple(notes) if notes else ("No specific historical variance signals matched.",),
        )
