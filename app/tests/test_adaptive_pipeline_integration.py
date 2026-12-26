from datetime import datetime, timezone
from uuid import uuid4

import pytest

from app.domain.application_scope import (
    ApplicationScope,
    PriorityStrategy,
    WorkArrangement,
)
from app.domain.opportunity_outcome import (
    OpportunityOutcome,
    OutcomeDecisionSnapshot,
    OutcomeLifecycleStatus,
)
from app.domain.opportunity_recommendation import (
    OpportunityRecommendationResult,
    Recommendation,
)
from app.domain.opportunity_score import OpportunityScoreResult, PriorityTier
from app.domain.raw_document import SourceType
from app.services.adaptive_opportunity_prioritizer import AdaptiveOpportunityPrioritizer
from app.services.application_scope_evaluator import EvaluationStatus
from app.services.historical_intelligence_provider import (
    DeterministicHistoricalIntelligenceProvider,
)
from app.services.opportunity_pipeline import (
    EvaluatedOpportunity,
    OpportunityPipelineService,
)


def create_mock_evaluated_opportunity(
    doc_id=None,
    score=80.0,
    recommendation=Recommendation.APPLY,
    priority=PriorityTier.HIGH,
    arrangement=WorkArrangement.CONTRACT,
    source=SourceType.LINKEDIN,
    confidence=0.9,
):
    doc_id = doc_id or uuid4()
    is_eligible = priority != PriorityTier.DISQUALIFIED
    score_result = OpportunityScoreResult(
        overall_score=score,
        priority=priority,
        is_eligible=is_eligible,
        dimension_scores=(),
        positive_factors=(),
        negative_factors=(),
        unknown_factors=(),
        daily_opportunity_target=10,
        priority_strategy=PriorityStrategy.BALANCED,
        explanation=f"Score: {score}",
    )
    rec_result = OpportunityRecommendationResult(
        recommendation=recommendation,
        opportunity_score=score,
        priority=priority,
        eligibility_status=(
            EvaluationStatus.DISQUALIFIED
            if not is_eligible
            else EvaluationStatus.ELIGIBLE
        ),
        confidence=confidence,
        summary_reason=f"Recommendation: {recommendation.value}",
        supporting_evidence_ids=(uuid4(),),
    )
    return EvaluatedOpportunity(
        document_id=doc_id,
        score_result=score_result,
        recommendation_result=rec_result,
        work_arrangement=arrangement,
        source=source,
    )


def build_historical_contract_wins(count: int = 25) -> list[OpportunityOutcome]:
    outcomes = []
    for _ in range(count):
        opp_id = uuid4()
        doc_id = uuid4()
        snap = OutcomeDecisionSnapshot(
            recommendation=Recommendation.APPLY,
            opportunity_score=85.0,
            priority=PriorityTier.HIGH,
            work_arrangement=WorkArrangement.CONTRACT,
            source=SourceType.LINKEDIN,
            captured_at=datetime.now(timezone.utc),
        )
        outcomes.append(
            OpportunityOutcome(
                opportunity_id=opp_id,
                source_document_id=doc_id,
                decision_snapshot=snap,
                current_status=OutcomeLifecycleStatus.WON,
                selected_at=datetime.now(timezone.utc),
                applied_at=datetime.now(timezone.utc),
                first_response_at=datetime.now(timezone.utc),
                closed_at=datetime.now(timezone.utc),
            )
        )

    # Comparison baseline (rejected permanent roles)
    for _ in range(10):
        opp_id = uuid4()
        doc_id = uuid4()
        snap = OutcomeDecisionSnapshot(
            recommendation=Recommendation.APPLY,
            opportunity_score=50.0,
            priority=PriorityTier.LOW,
            work_arrangement=WorkArrangement.PERMANENT,
            source=SourceType.INDEED,
            captured_at=datetime.now(timezone.utc),
        )
        outcomes.append(
            OpportunityOutcome(
                opportunity_id=opp_id,
                source_document_id=doc_id,
                decision_snapshot=snap,
                current_status=OutcomeLifecycleStatus.REJECTED,
                selected_at=datetime.now(timezone.utc),
                applied_at=datetime.now(timezone.utc),
                closed_at=datetime.now(timezone.utc),
            )
        )
    return outcomes


def test_adaptive_reordering_within_apply_tier():
    # Opp A has base score 81.0, permanent arrangement (no historical boost)
    # Opp B has base score 80.0, contract arrangement (high historical boost +2.0 -> adaptive score 82.0)
    # Without adaptive: A ranks #1 (81), B ranks #2 (80)
    # With adaptive: B ranks #1 (82), A ranks #2 (81)
    doc_a = uuid4()
    doc_b = uuid4()

    opp_a = create_mock_evaluated_opportunity(
        doc_id=doc_a,
        score=81.0,
        arrangement=WorkArrangement.PERMANENT,
    )
    opp_b = create_mock_evaluated_opportunity(
        doc_id=doc_b,
        score=80.0,
        arrangement=WorkArrangement.CONTRACT,
    )

    scope = ApplicationScope(
        accepted_arrangements=frozenset({WorkArrangement.CONTRACT, WorkArrangement.PERMANENT}),
        daily_opportunity_target=5,
    )

    pipeline_service = OpportunityPipelineService()

    # 1. Baseline without adaptive prioritizer
    base_queue = pipeline_service.select_daily_queue(
        scope=scope,
        opportunities=[opp_a, opp_b],
    )
    assert base_queue.selected_opportunities[0].document_id == doc_a
    assert base_queue.selected_opportunities[1].document_id == doc_b

    # 2. Adaptive ordering with historical provider
    outcomes = build_historical_contract_wins(25)
    provider = DeterministicHistoricalIntelligenceProvider(historical_outcomes=outcomes)
    prioritizer = AdaptiveOpportunityPrioritizer()

    adaptive_queue = pipeline_service.select_daily_queue(
        scope=scope,
        opportunities=[opp_a, opp_b],
        prioritizer=prioritizer,
        intelligence_provider=provider,
    )

    # B reordered to #1 because of empirical contract success
    assert len(adaptive_queue.selected_opportunities) == 2
    selected_first = adaptive_queue.selected_opportunities[0]
    selected_second = adaptive_queue.selected_opportunities[1]

    assert selected_first.document_id == doc_b
    assert selected_first.opportunity_score == 80.0  # base score preserved!
    assert selected_first.adaptive_score == 86.0  # adaptive score recorded with bounded boost!
    assert selected_first.historical_adjustment == 6.0
    assert "adaptive score 86.0/100" in selected_first.selection_reason

    assert selected_second.document_id == doc_a
    assert selected_second.opportunity_score == 81.0
    assert selected_second.adaptive_score == 83.0
    assert selected_second.historical_adjustment == 2.0


def test_recommendation_tier_hierarchy_strictly_preserved():
    # Opp A has Recommendation.REVIEW with high score 95.0 (+2.0 adaptive -> 97.0)
    # Opp B has Recommendation.APPLY with lower score 75.0
    # Mandatory Rule: All APPLY opportunities must rank above all REVIEW opportunities.
    doc_review = uuid4()
    doc_apply = uuid4()

    opp_review = create_mock_evaluated_opportunity(
        doc_id=doc_review,
        score=95.0,
        recommendation=Recommendation.REVIEW,
        arrangement=WorkArrangement.CONTRACT,
    )
    opp_apply = create_mock_evaluated_opportunity(
        doc_id=doc_apply,
        score=75.0,
        recommendation=Recommendation.APPLY,
        arrangement=WorkArrangement.PERMANENT,
    )

    scope = ApplicationScope(
        accepted_arrangements=frozenset({WorkArrangement.CONTRACT, WorkArrangement.PERMANENT}),
        daily_opportunity_target=5,
    )

    outcomes = build_historical_contract_wins(25)
    provider = DeterministicHistoricalIntelligenceProvider(historical_outcomes=outcomes)
    prioritizer = AdaptiveOpportunityPrioritizer()
    pipeline_service = OpportunityPipelineService()

    queue = pipeline_service.select_daily_queue(
        scope=scope,
        opportunities=[opp_review, opp_apply],
        prioritizer=prioritizer,
        intelligence_provider=provider,
    )

    assert queue.selected_opportunities[0].document_id == doc_apply
    assert queue.selected_opportunities[0].recommendation == Recommendation.APPLY

    assert queue.selected_opportunities[1].document_id == doc_review
    assert queue.selected_opportunities[1].recommendation == Recommendation.REVIEW


def test_daily_opportunity_target_strictly_enforced():
    # 5 qualifying opportunities, but daily_opportunity_target = 2
    opps = [
        create_mock_evaluated_opportunity(
            score=70.0 + i,
            arrangement=WorkArrangement.CONTRACT,
        )
        for i in range(5)
    ]
    scope = ApplicationScope(
        accepted_arrangements=frozenset({WorkArrangement.CONTRACT}),
        daily_opportunity_target=2,
    )

    outcomes = build_historical_contract_wins(25)
    provider = DeterministicHistoricalIntelligenceProvider(historical_outcomes=outcomes)
    prioritizer = AdaptiveOpportunityPrioritizer()
    pipeline_service = OpportunityPipelineService()

    queue = pipeline_service.select_daily_queue(
        scope=scope,
        opportunities=opps,
        prioritizer=prioritizer,
        intelligence_provider=provider,
    )

    assert len(queue.selected_opportunities) == 2
    assert queue.daily_target == 2
    assert queue.total_considered == 5
    assert queue.total_qualifying == 5
