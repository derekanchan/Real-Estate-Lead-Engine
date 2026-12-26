from datetime import datetime, timezone
from uuid import uuid4

import pytest

from app.domain.opportunity import Opportunity, PipelineStatus
from app.domain.opportunity_outcome import (
    OpportunityOutcome,
    OutcomeDecisionSnapshot,
    OutcomeEvent,
    OutcomeEventType,
    OutcomeLifecycleStatus,
)
from app.domain.opportunity_recommendation import Recommendation
from app.domain.opportunity_review import (
    MaterializedOpportunity,
    QueueMaterializationSummary,
    ReviewDecision,
    ReviewResult,
    ReviewVerdict,
)
from app.domain.opportunity_score import PriorityTier


def test_review_verdict_values():
    assert ReviewVerdict.APPROVE.value == "approve"
    assert ReviewVerdict.REJECT.value == "reject"
    assert ReviewVerdict.HOLD.value == "hold"


def test_review_decision_creation_and_validation():
    opp_id = uuid4()
    decision = ReviewDecision(
        opportunity_id=opp_id,
        verdict=ReviewVerdict.APPROVE,
        reason="Strong match on core skills",
        notes="Tailor cover letter for senior Python role",
        reviewer="OperatorAlice",
    )

    assert decision.opportunity_id == opp_id
    assert decision.verdict == ReviewVerdict.APPROVE
    assert decision.reason == "Strong match on core skills"
    assert decision.notes == "Tailor cover letter for senior Python role"
    assert decision.reviewer == "OperatorAlice"
    assert isinstance(decision.reviewed_at, datetime)


def test_review_decision_invalid_types():
    with pytest.raises(ValueError, match="opportunity_id must be a UUID"):
        ReviewDecision(
            opportunity_id="not-a-uuid",  # type: ignore
            verdict=ReviewVerdict.APPROVE,
        )

    with pytest.raises(ValueError, match="verdict must be a ReviewVerdict"):
        ReviewDecision(
            opportunity_id=uuid4(),
            verdict="approve",  # type: ignore
        )


def test_materialized_opportunity_creation():
    opp_id = uuid4()
    doc_id = uuid4()
    now = datetime.now(timezone.utc)

    opp = Opportunity(
        id=opp_id,
        source_document_id=doc_id,
        status=PipelineStatus.QUEUED,
        recommendation=Recommendation.APPLY,
        opportunity_score=85.0,
        priority=PriorityTier.HIGH,
    )
    outcome = OpportunityOutcome(
        opportunity_id=opp_id,
        source_document_id=doc_id,
        decision_snapshot=OutcomeDecisionSnapshot(
            recommendation=Recommendation.APPLY,
            opportunity_score=85.0,
            priority=PriorityTier.HIGH,
        ),
        current_status=OutcomeLifecycleStatus.SELECTED,
    )

    mat = MaterializedOpportunity(
        opportunity=opp,
        outcome=outcome,
        is_newly_materialized=True,
    )

    assert mat.opportunity == opp
    assert mat.outcome == outcome
    assert mat.is_newly_materialized is True


def test_queue_materialization_summary():
    opp_id = uuid4()
    doc_id = uuid4()
    opp = Opportunity(
        id=opp_id,
        source_document_id=doc_id,
        status=PipelineStatus.QUEUED,
        recommendation=Recommendation.APPLY,
        opportunity_score=85.0,
        priority=PriorityTier.HIGH,
    )
    outcome = OpportunityOutcome(
        opportunity_id=opp_id,
        source_document_id=doc_id,
        decision_snapshot=OutcomeDecisionSnapshot(
            recommendation=Recommendation.APPLY,
            opportunity_score=85.0,
            priority=PriorityTier.HIGH,
        ),
        current_status=OutcomeLifecycleStatus.SELECTED,
    )
    item = MaterializedOpportunity(opportunity=opp, outcome=outcome, is_newly_materialized=True)

    summary = QueueMaterializationSummary(
        queue_total=1,
        materialized_count=1,
        existing_count=0,
        items=(item,),
    )

    assert summary.queue_total == 1
    assert summary.materialized_count == 1
    assert summary.existing_count == 0
    assert len(summary.items) == 1
    assert summary.items[0] == item


def test_review_result_creation():
    opp_id = uuid4()
    doc_id = uuid4()
    now = datetime.now(timezone.utc)

    opp = Opportunity(
        id=opp_id,
        source_document_id=doc_id,
        status=PipelineStatus.REVIEWED,
        recommendation=Recommendation.APPLY,
        opportunity_score=85.0,
        priority=PriorityTier.HIGH,
    )
    outcome = OpportunityOutcome(
        opportunity_id=opp_id,
        source_document_id=doc_id,
        decision_snapshot=OutcomeDecisionSnapshot(
            recommendation=Recommendation.APPLY,
            opportunity_score=85.0,
            priority=PriorityTier.HIGH,
        ),
        current_status=OutcomeLifecycleStatus.REVIEWED,
    )
    decision = ReviewDecision(
        opportunity_id=opp_id,
        verdict=ReviewVerdict.APPROVE,
        reason="Approved",
    )
    event = OutcomeEvent(
        opportunity_id=opp_id,
        source_document_id=doc_id,
        event_type=OutcomeEventType.REVIEWED,
        occurred_at=now,
        reason="Approved",
    )

    res = ReviewResult(
        opportunity=opp,
        outcome=outcome,
        event=event,
        decision=decision,
        previous_pipeline_status=PipelineStatus.QUEUED,
        resulting_pipeline_status=PipelineStatus.REVIEWED,
        previous_outcome_status="selected",
        resulting_outcome_status="reviewed",
    )

    assert res.opportunity == opp
    assert res.outcome == outcome
    assert res.event == event
    assert res.decision == decision
    assert res.previous_pipeline_status == PipelineStatus.QUEUED
    assert res.resulting_pipeline_status == PipelineStatus.REVIEWED
    assert res.previous_outcome_status == "selected"
    assert res.resulting_outcome_status == "reviewed"
