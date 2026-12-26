from __future__ import annotations

from typing import Sequence
from uuid import UUID

from app.domain.adaptive_intelligence import (
    AdaptiveOpportunityAssessment,
    AdaptiveRankingSignal,
    AdaptiveSignalType,
)
from app.domain.application_scope import WorkArrangement
from app.domain.historical_intelligence import HistoricalSignal, ReliabilityLevel
from app.domain.opportunity_recommendation import (
    OpportunityRecommendationResult,
    Recommendation,
)
from app.domain.opportunity_score import OpportunityScoreResult, PriorityTier
from app.domain.raw_document import SourceType
from app.services.historical_intelligence_provider import HistoricalIntelligenceProvider


class AdaptiveOpportunityPrioritizer:
    """
    Evaluates reliable historical performance data to compute controlled, bounded
    score adjustments without overriding user configuration or safety gates.
    """

    MAX_POSITIVE_ADJUSTMENT: float = 6.0
    MAX_NEGATIVE_ADJUSTMENT: float = -6.0

    RELIABILITY_MULTIPLIERS: dict[ReliabilityLevel, float] = {
        ReliabilityLevel.HIGH: 1.0,
        ReliabilityLevel.MEDIUM: 0.75,
        ReliabilityLevel.LOW: 0.5,
        ReliabilityLevel.INSUFFICIENT_DATA: 0.0,
    }

    DIMENSION_SIGNAL_WEIGHT: float = 2.0

    def assess_opportunity(
        self,
        document_id: UUID,
        score_result: OpportunityScoreResult,
        recommendation_result: OpportunityRecommendationResult,
        work_arrangement: WorkArrangement | None = None,
        source: SourceType | str | None = None,
        skills: Sequence[str] = (),
        intelligence_provider: HistoricalIntelligenceProvider | None = None,
    ) -> AdaptiveOpportunityAssessment:
        """
        Produce a bounded, explainable adaptive assessment for a candidate opportunity.
        """
        base_score = float(score_result.overall_score)

        # 1. Hard-Constraint & Recommendation Gates
        # Disqualified or skipped opportunities receive zero adjustment and remain ineligible.
        if (
            not score_result.is_eligible
            or score_result.priority == PriorityTier.DISQUALIFIED
            or recommendation_result.recommendation == Recommendation.SKIP
        ):
            return AdaptiveOpportunityAssessment(
                document_id=document_id,
                base_score=base_score,
                historical_adjustment=0.0,
                adaptive_score=base_score,
                reliability=ReliabilityLevel.INSUFFICIENT_DATA,
                applied_signals=(),
                informational_signals=(),
                is_adjustment_applied=False,
                explanation="Disqualified or skipped opportunities are ineligible for adaptive score adjustments.",
            )

        if intelligence_provider is None:
            return AdaptiveOpportunityAssessment(
                document_id=document_id,
                base_score=base_score,
                historical_adjustment=0.0,
                adaptive_score=base_score,
                reliability=ReliabilityLevel.INSUFFICIENT_DATA,
                applied_signals=(),
                informational_signals=(),
                is_adjustment_applied=False,
                explanation="No historical intelligence provider supplied; baseline score retained.",
            )

        # 2. Query Historical Intelligence Assessment
        hist_assessment = intelligence_provider.assess_opportunity(
            document_id=document_id,
            recommendation=recommendation_result.recommendation,
            opportunity_score=base_score,
            priority=score_result.priority,
            work_arrangement=work_arrangement,
            source=source,
            skills=skills,
        )

        reliability = hist_assessment.confidence
        multiplier = self.RELIABILITY_MULTIPLIERS.get(reliability, 0.0)

        # 3. Sample Size Protection: Insufficient samples produce zero adjustment
        if reliability == ReliabilityLevel.INSUFFICIENT_DATA or multiplier <= 0.0:
            return AdaptiveOpportunityAssessment(
                document_id=document_id,
                base_score=base_score,
                historical_adjustment=0.0,
                adaptive_score=base_score,
                reliability=ReliabilityLevel.INSUFFICIENT_DATA,
                applied_signals=(),
                informational_signals=hist_assessment.relevant_signals,
                is_adjustment_applied=False,
                explanation=(
                    f"Historical sample size is insufficient (N={hist_assessment.sample_support}) "
                    "for empirical adjustments. Score remains at baseline."
                ),
            )

        # 4. Extract and De-duplicate Correlated Signals
        # Only allow at most one adjustment per dimension slice (e.g. 1 arrangement, 1 source, 1 score band)
        # to prevent artificial double-counting.
        dimension_signals: dict[str, HistoricalSignal] = {}
        for sig in hist_assessment.relevant_signals:
            if sig.dimension not in dimension_signals:
                dimension_signals[sig.dimension] = sig

        applied_ranking_signals: list[AdaptiveRankingSignal] = []
        raw_adjustment_total = 0.0

        for dim, sig in dimension_signals.items():
            if sig.signal_type.startswith("high_performing") or sig.signal_type == "effective_score_band":
                raw_adj = self.DIMENSION_SIGNAL_WEIGHT
                weighted_adj = round(raw_adj * multiplier, 2)
                raw_adjustment_total += weighted_adj
                applied_ranking_signals.append(
                    AdaptiveRankingSignal(
                        dimension=dim,
                        key=sig.key,
                        signal_type=AdaptiveSignalType.POSITIVE,
                        raw_adjustment=raw_adj,
                        weighted_adjustment=weighted_adj,
                        reliability=reliability,
                        sample_size=sig.sample_size,
                        explanation=sig.description,
                    )
                )
            elif sig.signal_type.startswith("underperforming"):
                raw_adj = -self.DIMENSION_SIGNAL_WEIGHT
                weighted_adj = round(raw_adj * multiplier, 2)
                raw_adjustment_total += weighted_adj
                applied_ranking_signals.append(
                    AdaptiveRankingSignal(
                        dimension=dim,
                        key=sig.key,
                        signal_type=AdaptiveSignalType.NEGATIVE,
                        raw_adjustment=raw_adj,
                        weighted_adjustment=weighted_adj,
                        reliability=reliability,
                        sample_size=sig.sample_size,
                        explanation=sig.description,
                    )
                )

        # 5. Bound the Total Adjustment within [-6.0, +6.0]
        clamped_adjustment = max(
            self.MAX_NEGATIVE_ADJUSTMENT,
            min(self.MAX_POSITIVE_ADJUSTMENT, raw_adjustment_total),
        )
        clamped_adjustment = round(clamped_adjustment, 2)

        # 6. Compute Final Clamped Adaptive Score
        adaptive_score = max(0.0, min(100.0, base_score + clamped_adjustment))
        adaptive_score = round(adaptive_score, 2)

        # 7. Generate Full Explainability Text
        is_applied = abs(clamped_adjustment) > 0.0
        if is_applied:
            sign = "+" if clamped_adjustment > 0 else ""
            reasons = "; ".join(s.explanation for s in applied_ranking_signals)
            explanation = (
                f"Historical adjustment {sign}{clamped_adjustment:.1f} pts "
                f"(reliability: {reliability.value.upper()}, N={hist_assessment.sample_support}): {reasons}"
            )
        else:
            explanation = (
                f"No net historical variance adjustment applied (reliability: {reliability.value.upper()}, "
                f"N={hist_assessment.sample_support}). Base score preserved."
            )

        return AdaptiveOpportunityAssessment(
            document_id=document_id,
            base_score=base_score,
            historical_adjustment=clamped_adjustment,
            adaptive_score=adaptive_score,
            reliability=reliability,
            applied_signals=tuple(applied_ranking_signals),
            informational_signals=hist_assessment.relevant_signals,
            is_adjustment_applied=is_applied,
            explanation=explanation,
        )
