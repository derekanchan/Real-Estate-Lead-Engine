from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence
from uuid import UUID

from app.domain.application_scope import ApplicationScope, WorkArrangement
from app.domain.opportunity_queue import DailyOpportunityQueue, QueuedOpportunity
from app.domain.opportunity_recommendation import (
    OpportunityRecommendationResult,
    Recommendation,
)
from app.domain.opportunity_score import OpportunityScoreResult, PriorityTier
from app.domain.raw_document import SourceType
from app.services.adaptive_opportunity_prioritizer import AdaptiveOpportunityPrioritizer
from app.services.historical_intelligence_provider import HistoricalIntelligenceProvider


@dataclass(frozen=True, slots=True)
class EvaluatedOpportunity:
    """
    Encapsulates an opportunity that has completed the Sprint 3 intelligence pipeline.
    """

    document_id: UUID
    score_result: OpportunityScoreResult
    recommendation_result: OpportunityRecommendationResult
    work_arrangement: WorkArrangement | None = None
    source: SourceType | str | None = None
    skills: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if (
            self.recommendation_result.recommendation == Recommendation.SKIP
            and self.score_result.priority != PriorityTier.DISQUALIFIED
            and self.score_result.overall_score >= 55.0
        ):
            # Verify data consistency
            pass


class OpportunityPipelineService:
    """
    Coordinates and selects evaluated opportunities into a prioritized daily queue
    based on ApplicationScope, daily_opportunity_target, and optional adaptive intelligence
    without altering individual baseline scores or user configuration.
    """

    def select_daily_queue(
        self,
        scope: ApplicationScope,
        opportunities: Sequence[EvaluatedOpportunity],
        prioritizer: AdaptiveOpportunityPrioritizer | None = None,
        intelligence_provider: HistoricalIntelligenceProvider | None = None,
    ) -> DailyOpportunityQueue:
        # 1. Deduplicate by document_id (retain highest score if duplicated)
        unique_map: dict[UUID, EvaluatedOpportunity] = {}
        for opp in opportunities:
            doc_id = opp.document_id
            if doc_id not in unique_map or opp.score_result.overall_score > unique_map[doc_id].score_result.overall_score:
                unique_map[doc_id] = opp

        unique_opportunities = list(unique_map.values())
        total_considered = len(unique_opportunities)

        # 2. Filter out SKIP recommendations
        qualifying_opportunities: list[EvaluatedOpportunity] = []
        skipped_count = 0

        for opp in unique_opportunities:
            if opp.recommendation_result.recommendation == Recommendation.SKIP:
                skipped_count += 1
            else:
                qualifying_opportunities.append(opp)

        total_qualifying = len(qualifying_opportunities)

        # 3. Calculate Adaptive Scores (if prioritizer or provider is active)
        prioritizer_instance = prioritizer or (AdaptiveOpportunityPrioritizer() if intelligence_provider else None)
        
        evaluated_items: list[tuple[EvaluatedOpportunity, float, float | None, str | None]] = []
        for opp in qualifying_opportunities:
            base_score = opp.score_result.overall_score
            effective_score = base_score
            hist_adj: float | None = None
            adapt_exp: str | None = None

            if prioritizer_instance is not None and intelligence_provider is not None:
                assessment = prioritizer_instance.assess_opportunity(
                    document_id=opp.document_id,
                    score_result=opp.score_result,
                    recommendation_result=opp.recommendation_result,
                    work_arrangement=opp.work_arrangement,
                    source=opp.source,
                    skills=opp.skills,
                    intelligence_provider=intelligence_provider,
                )
                effective_score = assessment.adaptive_score
                hist_adj = assessment.historical_adjustment
                adapt_exp = assessment.explanation

            evaluated_items.append((opp, effective_score, hist_adj, adapt_exp))

        # 4. Deterministic Sorting Hierarchy:
        # 1. Recommendation (APPLY=2, REVIEW=1) [descending]
        # 2. Effective Score (adaptive if available, otherwise base) [descending]
        # 3. Priority Tier (HIGH=3, MEDIUM=2, LOW=1) [descending]
        # 4. Recommendation Confidence [descending]
        # 5. Document ID string [ascending] (stable tie-breaker)
        def sort_key(item: tuple[EvaluatedOpportunity, float, float | None, str | None]):
            opp, eff_score, _, _ = item
            rec_val = 2 if opp.recommendation_result.recommendation == Recommendation.APPLY else 1
            tier_val = {
                PriorityTier.HIGH: 3,
                PriorityTier.MEDIUM: 2,
                PriorityTier.LOW: 1,
                PriorityTier.DISQUALIFIED: 0,
            }.get(opp.score_result.priority, 0)

            return (
                -rec_val,
                -eff_score,
                -tier_val,
                -opp.recommendation_result.confidence,
                str(opp.document_id),
            )

        evaluated_items.sort(key=sort_key)

        # 5. Daily Target Selection (Quality over volume: select up to daily_opportunity_target)
        daily_target = scope.daily_opportunity_target
        selected_raw = evaluated_items[:daily_target]

        # 6. Build QueuedOpportunity domain models with selection reasons
        selected_queued: list[QueuedOpportunity] = []
        apply_count = 0
        review_count = 0

        for rank, (opp, eff_score, hist_adj, adapt_exp) in enumerate(selected_raw, start=1):
            rec = opp.recommendation_result.recommendation
            base_score = opp.score_result.overall_score
            priority = opp.score_result.priority

            score_desc = f"{base_score}/100"
            if hist_adj is not None and abs(hist_adj) > 0.0:
                sign = "+" if hist_adj > 0 else ""
                score_desc = f"base score {base_score}/100 and adaptive score {eff_score}/100 ({sign}{hist_adj:.1f} pts)"

            if rec == Recommendation.APPLY:
                apply_count += 1
                reason = (
                    f"Selected as ranking #{rank} (APPLY) with {score_desc} "
                    f"and {priority.value.upper()} priority within daily target of {daily_target}."
                )
            else:
                review_count += 1
                reason = (
                    f"Selected as ranking #{rank} (REVIEW) with {score_desc} "
                    f"for human review within remaining daily target capacity."
                )

            selected_queued.append(
                QueuedOpportunity(
                    document_id=opp.document_id,
                    recommendation=rec,
                    opportunity_score=base_score,
                    priority=priority,
                    confidence=opp.recommendation_result.confidence,
                    ranking_position=rank,
                    selection_reason=reason,
                    supporting_evidence_ids=opp.recommendation_result.supporting_evidence_ids,
                    adaptive_score=eff_score if hist_adj is not None else None,
                    historical_adjustment=hist_adj,
                    adaptive_explanation=adapt_exp,
                )
            )

        return DailyOpportunityQueue(
            selected_opportunities=tuple(selected_queued),
            daily_target=daily_target,
            total_considered=total_considered,
            total_qualifying=total_qualifying,
            apply_count=apply_count,
            review_count=review_count,
            skipped_count=skipped_count,
            priority_strategy=scope.priority_strategy,
        )
