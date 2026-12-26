from dataclasses import FrozenInstanceError
from uuid import uuid4

import pytest

from app.domain.application_scope import ApplicationScope, PriorityStrategy
from app.domain.opportunity_queue import DailyOpportunityQueue, QueuedOpportunity
from app.domain.opportunity_recommendation import (
    OpportunityRecommendationResult,
    Recommendation,
)
from app.domain.opportunity_score import OpportunityScoreResult, PriorityTier
from app.services.application_scope_evaluator import EvaluationStatus
from app.services.opportunity_pipeline import (
    EvaluatedOpportunity,
    OpportunityPipelineService,
)


@pytest.fixture
def pipeline_service():
    return OpportunityPipelineService()


def create_mock_evaluated_opportunity(
    doc_id=None,
    score=85.0,
    recommendation=Recommendation.APPLY,
    priority=None,
    confidence=0.9,
):
    doc_id = doc_id or uuid4()
    if priority is None:
        priority = (
            PriorityTier.DISQUALIFIED
            if recommendation == Recommendation.SKIP
            else PriorityTier.HIGH
        )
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
    )


# --- Daily Target Selection & Volume Tests ---

def test_daily_target_capping_and_count(pipeline_service):
    scope = ApplicationScope(daily_opportunity_target=10)
    # 17 qualifying opportunities
    opportunities = [
        create_mock_evaluated_opportunity(score=90.0 - i, recommendation=Recommendation.APPLY)
        for i in range(17)
    ]

    queue = pipeline_service.select_daily_queue(scope, opportunities)

    assert isinstance(queue, DailyOpportunityQueue)
    assert len(queue.selected_opportunities) == 10
    assert queue.daily_target == 10
    assert queue.total_considered == 17
    assert queue.total_qualifying == 17
    assert queue.apply_count == 10
    assert queue.review_count == 0


def test_daily_target_with_fewer_qualifying_opportunities(pipeline_service):
    scope = ApplicationScope(daily_opportunity_target=10)
    # Only 6 qualifying opportunities
    opportunities = [
        create_mock_evaluated_opportunity(score=88.0 - i, recommendation=Recommendation.APPLY)
        for i in range(6)
    ]

    queue = pipeline_service.select_daily_queue(scope, opportunities)

    # Must return only 6 without manufacturing additional ones
    assert len(queue.selected_opportunities) == 6
    assert queue.total_qualifying == 6


def test_increasing_daily_target_expands_capacity_without_mutating_scores(pipeline_service):
    opps = [
        create_mock_evaluated_opportunity(score=95.0 - i)
        for i in range(15)
    ]

    scope_10 = ApplicationScope(daily_opportunity_target=10)
    queue_10 = pipeline_service.select_daily_queue(scope_10, opps)

    scope_20 = ApplicationScope(daily_opportunity_target=20)
    queue_20 = pipeline_service.select_daily_queue(scope_20, opps)

    assert len(queue_10.selected_opportunities) == 10
    assert len(queue_20.selected_opportunities) == 15
    # Scores of first 10 items must be identical
    for i in range(10):
        assert queue_10.selected_opportunities[i].opportunity_score == queue_20.selected_opportunities[i].opportunity_score


# --- Recommendation Filtering & Prioritization Tests ---

def test_skip_opportunities_are_strictly_excluded(pipeline_service):
    scope = ApplicationScope(daily_opportunity_target=10)
    opportunities = [
        create_mock_evaluated_opportunity(score=95.0, recommendation=Recommendation.APPLY),
        create_mock_evaluated_opportunity(score=0.0, recommendation=Recommendation.SKIP),
        create_mock_evaluated_opportunity(score=40.0, recommendation=Recommendation.SKIP),
        create_mock_evaluated_opportunity(score=82.0, recommendation=Recommendation.REVIEW),
    ]

    queue = pipeline_service.select_daily_queue(scope, opportunities)

    assert len(queue.selected_opportunities) == 2
    assert queue.skipped_count == 2
    assert queue.total_qualifying == 2
    assert all(o.recommendation != Recommendation.SKIP for o in queue.selected_opportunities)


def test_apply_preferred_over_review(pipeline_service):
    scope = ApplicationScope(daily_opportunity_target=3)
    opportunities = [
        create_mock_evaluated_opportunity(score=90.0, recommendation=Recommendation.REVIEW),
        create_mock_evaluated_opportunity(score=85.0, recommendation=Recommendation.APPLY),
        create_mock_evaluated_opportunity(score=82.0, recommendation=Recommendation.APPLY),
        create_mock_evaluated_opportunity(score=80.0, recommendation=Recommendation.APPLY),
        create_mock_evaluated_opportunity(score=75.0, recommendation=Recommendation.REVIEW),
    ]

    queue = pipeline_service.select_daily_queue(scope, opportunities)

    # 3 APPLY opportunities take precedence even if a REVIEW had higher raw score
    assert len(queue.selected_opportunities) == 3
    assert queue.apply_count == 3
    assert all(o.recommendation == Recommendation.APPLY for o in queue.selected_opportunities)


def test_review_fills_remaining_capacity(pipeline_service):
    scope = ApplicationScope(daily_opportunity_target=5)
    opportunities = [
        create_mock_evaluated_opportunity(score=92.0, recommendation=Recommendation.APPLY),
        create_mock_evaluated_opportunity(score=88.0, recommendation=Recommendation.APPLY),
        create_mock_evaluated_opportunity(score=85.0, recommendation=Recommendation.REVIEW),
        create_mock_evaluated_opportunity(score=80.0, recommendation=Recommendation.REVIEW),
        create_mock_evaluated_opportunity(score=72.0, recommendation=Recommendation.REVIEW),
        create_mock_evaluated_opportunity(score=0.0, recommendation=Recommendation.SKIP),
    ]

    queue = pipeline_service.select_daily_queue(scope, opportunities)

    assert len(queue.selected_opportunities) == 5
    assert queue.apply_count == 2
    assert queue.review_count == 3
    assert queue.skipped_count == 1


# --- Score & Priority Ordering Tests ---

def test_higher_score_ranks_ahead_within_group(pipeline_service):
    scope = ApplicationScope(daily_opportunity_target=5)
    id1, id2, id3 = uuid4(), uuid4(), uuid4()
    opportunities = [
        create_mock_evaluated_opportunity(doc_id=id1, score=80.0, recommendation=Recommendation.APPLY),
        create_mock_evaluated_opportunity(doc_id=id2, score=95.0, recommendation=Recommendation.APPLY),
        create_mock_evaluated_opportunity(doc_id=id3, score=88.0, recommendation=Recommendation.APPLY),
    ]

    queue = pipeline_service.select_daily_queue(scope, opportunities)

    assert [o.document_id for o in queue.selected_opportunities] == [id2, id3, id1]
    assert [o.ranking_position for o in queue.selected_opportunities] == [1, 2, 3]


# --- Deduplication Tests ---

def test_deduplication_by_document_id(pipeline_service):
    scope = ApplicationScope(daily_opportunity_target=5)
    duplicate_id = uuid4()
    other_id = uuid4()

    opportunities = [
        create_mock_evaluated_opportunity(doc_id=duplicate_id, score=75.0),
        create_mock_evaluated_opportunity(doc_id=duplicate_id, score=90.0),  # Higher score version
        create_mock_evaluated_opportunity(doc_id=other_id, score=82.0),
    ]

    queue = pipeline_service.select_daily_queue(scope, opportunities)

    assert len(queue.selected_opportunities) == 2
    assert queue.total_considered == 2
    assert queue.selected_opportunities[0].document_id == duplicate_id
    assert queue.selected_opportunities[0].opportunity_score == 90.0


# --- Deterministic Ordering & Stable Tie-Breaking Tests ---

def test_deterministic_stable_tie_breaking(pipeline_service):
    scope = ApplicationScope(daily_opportunity_target=5)
    id_a = uuid4()
    id_b = uuid4()

    # Identical score, priority, recommendation, confidence
    opp_a = create_mock_evaluated_opportunity(doc_id=id_a, score=85.0, confidence=0.9)
    opp_b = create_mock_evaluated_opportunity(doc_id=id_b, score=85.0, confidence=0.9)

    queue1 = pipeline_service.select_daily_queue(scope, [opp_a, opp_b])
    queue2 = pipeline_service.select_daily_queue(scope, [opp_b, opp_a])

    assert [o.document_id for o in queue1.selected_opportunities] == [o.document_id for o in queue2.selected_opportunities]


# --- Selection Reasons & Explainability Tests ---

def test_queued_opportunity_selection_reasons(pipeline_service):
    scope = ApplicationScope(daily_opportunity_target=5)
    opps = [
        create_mock_evaluated_opportunity(score=91.0, recommendation=Recommendation.APPLY),
        create_mock_evaluated_opportunity(score=78.0, recommendation=Recommendation.REVIEW),
    ]

    queue = pipeline_service.select_daily_queue(scope, opps)

    assert "APPLY" in queue.selected_opportunities[0].selection_reason
    assert "91.0/100" in queue.selected_opportunities[0].selection_reason
    assert "REVIEW" in queue.selected_opportunities[1].selection_reason


# --- Immutability & Validation Tests ---

def test_opportunity_queue_immutability(pipeline_service):
    scope = ApplicationScope()
    opps = [create_mock_evaluated_opportunity()]
    queue = pipeline_service.select_daily_queue(scope, opps)

    with pytest.raises(FrozenInstanceError):
        queue.daily_target = 20  # type: ignore

    with pytest.raises(FrozenInstanceError):
        queue.selected_opportunities[0].ranking_position = 5  # type: ignore


def test_queued_opportunity_validation():
    with pytest.raises(ValueError, match="ranking_position must be positive"):
        QueuedOpportunity(
            document_id=uuid4(),
            recommendation=Recommendation.APPLY,
            opportunity_score=85.0,
            priority=PriorityTier.HIGH,
            confidence=0.9,
            ranking_position=0,
            selection_reason="Test",
        )
