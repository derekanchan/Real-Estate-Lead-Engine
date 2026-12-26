from datetime import datetime, timezone
from uuid import uuid4

import pytest

from app.domain.application_scope import ApplicationScope, PriorityStrategy
from app.domain.opportunity import PipelineStatus
from app.domain.opportunity_outcome import (
    OutcomeEventType,
    OutcomeLifecycleStatus,
)
from app.domain.opportunity_queue import DailyOpportunityQueue, QueuedOpportunity
from app.domain.opportunity_recommendation import (
    OpportunityRecommendationResult,
    Recommendation,
)
from app.domain.opportunity_review import (
    ReviewDecision,
    ReviewVerdict,
)
from app.domain.opportunity_score import OpportunityScoreResult, PriorityTier
from app.domain.raw_document import SourceType
from app.services.adaptive_opportunity_prioritizer import AdaptiveOpportunityPrioritizer
from app.services.application_scope_evaluator import EvaluationStatus
from app.services.historical_intelligence_provider import (
    DeterministicHistoricalIntelligenceProvider,
)
from app.services.historical_outcome_service import HistoricalOutcomeService
from app.services.opportunity_review_service import OpportunityReviewService
from app.tests.test_opportunity_review_service import (
    InMemoryOpportunityRepository,
    InMemoryOutcomeRepository,
)


def test_end_to_end_step2_lifecycle_and_intelligence_integration():
    """
    Verify complete Step 2 downstream lifecycle:
    1. DailyOpportunityQueue generated
    2. Queue materialization into persistent Opportunity and OpportunityOutcome entities
    3. Operator Review decisions: APPROVE, REJECT, HOLD
    4. Append-only outcome events logged
    5. Outcomes fed into existing HistoricalOutcomeService
    6. Historical intelligence provider consumed by AdaptiveOpportunityPrioritizer
    """
    # 1. Setup in-memory repositories and services
    opp_repo = InMemoryOpportunityRepository()
    outcome_repo = InMemoryOutcomeRepository()
    review_service = OpportunityReviewService(
        opportunity_repository=opp_repo,
        outcome_repository=outcome_repo,
    )
    historical_service = HistoricalOutcomeService()
    prioritizer = AdaptiveOpportunityPrioritizer()

    # 2. Build DailyOpportunityQueue with 3 candidates
    doc1 = uuid4()
    doc2 = uuid4()
    doc3 = uuid4()

    q_opp1 = QueuedOpportunity(
        document_id=doc1,
        recommendation=Recommendation.APPLY,
        opportunity_score=92.0,
        priority=PriorityTier.HIGH,
        confidence=0.95,
        ranking_position=1,
        selection_reason="Rank #1 AI Engineer with Python & FastAPI",
        supporting_evidence_ids=(uuid4(),),
        adaptive_score=94.0,
        historical_adjustment=2.0,
    )
    q_opp2 = QueuedOpportunity(
        document_id=doc2,
        recommendation=Recommendation.APPLY,
        opportunity_score=85.0,
        priority=PriorityTier.HIGH,
        confidence=0.90,
        ranking_position=2,
        selection_reason="Rank #2 Backend Engineer",
        supporting_evidence_ids=(uuid4(),),
        adaptive_score=85.0,
        historical_adjustment=0.0,
    )
    q_opp3 = QueuedOpportunity(
        document_id=doc3,
        recommendation=Recommendation.REVIEW,
        opportunity_score=72.0,
        priority=PriorityTier.MEDIUM,
        confidence=0.85,
        ranking_position=3,
        selection_reason="Rank #3 Fullstack Engineer",
        supporting_evidence_ids=(uuid4(),),
        adaptive_score=72.0,
        historical_adjustment=0.0,
    )

    daily_queue = DailyOpportunityQueue(
        selected_opportunities=(q_opp1, q_opp2, q_opp3),
        daily_target=5,
        total_considered=15,
        total_qualifying=3,
        apply_count=2,
        review_count=1,
        skipped_count=0,
        priority_strategy=PriorityStrategy.BALANCED,
    )

    # 3. Materialize Daily Queue
    summary = review_service.materialize_daily_queue(daily_queue)
    assert summary.queue_total == 3
    assert summary.materialized_count == 3
    assert summary.existing_count == 0

    opp1_id = summary.items[0].opportunity.id
    opp2_id = summary.items[1].opportunity.id
    opp3_id = summary.items[2].opportunity.id

    # Verify initial states
    assert opp_repo.get_by_id(opp1_id).status == PipelineStatus.QUEUED
    assert outcome_repo.get_outcome_by_opportunity_id(opp1_id).current_status == OutcomeLifecycleStatus.SELECTED

    # 4. Operator Review actions
    # Candidate 1 -> APPROVE
    res1 = review_service.review_opportunity(
        ReviewDecision(
            opportunity_id=opp1_id,
            verdict=ReviewVerdict.APPROVE,
            reason="Approved by Lead Recruiter",
            reviewer="Alice",
        )
    )
    assert res1.resulting_pipeline_status == PipelineStatus.REVIEWED
    assert res1.resulting_outcome_status == "reviewed"
    assert opp_repo.get_by_id(opp1_id).status == PipelineStatus.REVIEWED
    assert outcome_repo.get_outcome_by_opportunity_id(opp1_id).current_status == OutcomeLifecycleStatus.REVIEWED

    # Candidate 2 -> REJECT
    res2 = review_service.review_opportunity(
        ReviewDecision(
            opportunity_id=opp2_id,
            verdict=ReviewVerdict.REJECT,
            reason="Position requires onsite presence outside region",
            reviewer="Alice",
        )
    )
    assert res2.resulting_pipeline_status == PipelineStatus.REJECTED
    assert res2.resulting_outcome_status == "rejected"
    assert opp_repo.get_by_id(opp2_id).status == PipelineStatus.REJECTED
    assert outcome_repo.get_outcome_by_opportunity_id(opp2_id).current_status == OutcomeLifecycleStatus.REJECTED

    # Candidate 3 -> HOLD
    res3 = review_service.review_opportunity(
        ReviewDecision(
            opportunity_id=opp3_id,
            verdict=ReviewVerdict.HOLD,
            reason="Holding pending clarification on salary band",
            notes="Checking with hiring team",
            reviewer="Bob",
        )
    )
    assert res3.resulting_pipeline_status == PipelineStatus.QUEUED
    assert res3.resulting_outcome_status == "reviewed"
    assert opp_repo.get_by_id(opp3_id).status == PipelineStatus.QUEUED
    assert outcome_repo.get_outcome_by_opportunity_id(opp3_id).current_status == OutcomeLifecycleStatus.REVIEWED

    # 5. Audit Event Log Verification
    events1 = outcome_repo.get_events_for_opportunity(opp1_id)
    assert len(events1) == 2
    assert events1[0].event_type == OutcomeEventType.SELECTED
    assert events1[1].event_type == OutcomeEventType.REVIEWED
    assert events1[1].metadata["decision"] == "approve"

    events2 = outcome_repo.get_events_for_opportunity(opp2_id)
    assert len(events2) == 2
    assert events2[0].event_type == OutcomeEventType.SELECTED
    assert events2[1].event_type == OutcomeEventType.REJECTED
    assert events2[1].metadata["decision"] == "reject"

    events3 = outcome_repo.get_events_for_opportunity(opp3_id)
    assert len(events3) == 2
    assert events3[0].event_type == OutcomeEventType.SELECTED
    assert events3[1].event_type == OutcomeEventType.REVIEWED
    assert events3[1].metadata["decision"] == "hold"
    assert events3[1].metadata["notes"] == "Checking with hiring team"

    # 6. Feed Outcomes into HistoricalOutcomeService
    all_outcomes = outcome_repo.list_outcomes()
    assert len(all_outcomes) == 3

    metrics = historical_service.calculate_metrics(all_outcomes)
    assert metrics.total_opportunities == 3
    assert metrics.opportunities_selected == 3

    # 7. Feed Outcomes into DeterministicHistoricalIntelligenceProvider & AdaptiveOpportunityPrioritizer
    intelligence_provider = DeterministicHistoricalIntelligenceProvider(
        historical_outcomes=all_outcomes,
    )

    score_result = OpportunityScoreResult(
        overall_score=summary.items[0].opportunity.opportunity_score,
        priority=summary.items[0].opportunity.priority,
        is_eligible=True,
        dimension_scores=(),
        positive_factors=(),
        negative_factors=(),
        unknown_factors=(),
        daily_opportunity_target=5,
        priority_strategy=PriorityStrategy.BALANCED,
        explanation="Test score explanation",
    )
    rec_result = OpportunityRecommendationResult(
        recommendation=summary.items[0].opportunity.recommendation,
        opportunity_score=summary.items[0].opportunity.opportunity_score,
        priority=summary.items[0].opportunity.priority,
        eligibility_status=EvaluationStatus.ELIGIBLE,
        confidence=summary.items[0].opportunity.recommendation_confidence,
        summary_reason="Test rec reason",
    )

    assessment = prioritizer.assess_opportunity(
        document_id=doc1,
        score_result=score_result,
        recommendation_result=rec_result,
        intelligence_provider=intelligence_provider,
    )
    assert assessment is not None
    assert assessment.document_id == doc1
    assert assessment.base_score == 92.0
