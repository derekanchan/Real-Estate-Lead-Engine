from datetime import datetime, timezone
from unittest.mock import MagicMock
from uuid import UUID, uuid4

import pytest

from app.domain.application_scope import PriorityStrategy
from app.domain.opportunity import Opportunity, PipelineStatus
from app.domain.opportunity_outcome import (
    OpportunityOutcome,
    OutcomeDecisionSnapshot,
    OutcomeEvent,
    OutcomeEventType,
    OutcomeLifecycleStatus,
)
from app.domain.opportunity_queue import DailyOpportunityQueue, QueuedOpportunity
from app.domain.opportunity_recommendation import Recommendation
from app.domain.opportunity_review import (
    ReviewDecision,
    ReviewResult,
    ReviewVerdict,
)
from app.domain.opportunity_score import PriorityTier
from app.services.opportunity_review_service import OpportunityReviewService


class InMemoryOpportunityRepository:
    """In-memory test double for OpportunityRepository."""

    def __init__(self):
        self.opportunities: dict[UUID, Opportunity] = {}

    def save(self, opportunity: Opportunity) -> Opportunity:
        self.opportunities[opportunity.id] = opportunity
        return opportunity

    def get_by_id(self, opportunity_id: UUID | str) -> Opportunity | None:
        return self.opportunities.get(UUID(str(opportunity_id)))

    def get_by_source_document_id(self, source_document_id: UUID | str) -> list[Opportunity]:
        doc_id = UUID(str(source_document_id))
        return [o for o in self.opportunities.values() if o.source_document_id == doc_id]

    def update_pipeline_status(self, opportunity_id: UUID | str, status: PipelineStatus) -> Opportunity | None:
        opp = self.get_by_id(opportunity_id)
        if opp is None:
            return None
        updated = Opportunity(
            id=opp.id,
            source_document_id=opp.source_document_id,
            status=status,
            recommendation=opp.recommendation,
            opportunity_score=opp.opportunity_score,
            priority=opp.priority,
            recommendation_confidence=opp.recommendation_confidence,
            evaluated_at=opp.evaluated_at,
            selected_at=opp.selected_at,
            queue_position=opp.queue_position,
            created_at=opp.created_at,
            updated_at=datetime.now(timezone.utc),
        )
        self.opportunities[opp.id] = updated
        return updated

    def update_queue_state(
        self,
        opportunity_id: UUID | str,
        queue_position: int | None,
        selected_at: datetime | None,
        status: PipelineStatus = PipelineStatus.QUEUED,
    ) -> Opportunity | None:
        opp = self.get_by_id(opportunity_id)
        if opp is None:
            return None
        updated = Opportunity(
            id=opp.id,
            source_document_id=opp.source_document_id,
            status=status,
            recommendation=opp.recommendation,
            opportunity_score=opp.opportunity_score,
            priority=opp.priority,
            recommendation_confidence=opp.recommendation_confidence,
            evaluated_at=opp.evaluated_at,
            selected_at=selected_at,
            queue_position=queue_position,
            created_at=opp.created_at,
            updated_at=datetime.now(timezone.utc),
        )
        self.opportunities[opp.id] = updated
        return updated


class InMemoryOutcomeRepository:
    """In-memory test double for OpportunityOutcomeRepository."""

    def __init__(self):
        self.outcomes: dict[UUID, OpportunityOutcome] = {}
        self.events: list[OutcomeEvent] = []

    def save_outcome(self, outcome: OpportunityOutcome) -> OpportunityOutcome:
        self.outcomes[outcome.id] = outcome
        return outcome

    def update_outcome(self, outcome: OpportunityOutcome) -> OpportunityOutcome:
        self.outcomes[outcome.id] = outcome
        return outcome

    def get_outcome_by_id(self, outcome_id: UUID | str) -> OpportunityOutcome | None:
        return self.outcomes.get(UUID(str(outcome_id)))

    def get_outcome_by_opportunity_id(self, opportunity_id: UUID | str) -> OpportunityOutcome | None:
        opp_id = UUID(str(opportunity_id))
        for o in self.outcomes.values():
            if o.opportunity_id == opp_id:
                return o
        return None

    def record_event(self, event: OutcomeEvent) -> OutcomeEvent:
        self.events.append(event)
        return event

    def get_events_for_opportunity(self, opportunity_id: UUID | str) -> list[OutcomeEvent]:
        opp_id = UUID(str(opportunity_id))
        return [e for e in self.events if e.opportunity_id == opp_id]

    def list_outcomes(self) -> list[OpportunityOutcome]:
        return list(self.outcomes.values())


@pytest.fixture
def opp_repo():
    return InMemoryOpportunityRepository()


@pytest.fixture
def outcome_repo():
    return InMemoryOutcomeRepository()


@pytest.fixture
def review_service(opp_repo, outcome_repo):
    return OpportunityReviewService(
        opportunity_repository=opp_repo,
        outcome_repository=outcome_repo,
    )


def create_sample_queue(count: int = 2) -> DailyOpportunityQueue:
    queued_list = []
    for i in range(1, count + 1):
        queued_list.append(
            QueuedOpportunity(
                document_id=uuid4(),
                recommendation=Recommendation.APPLY,
                opportunity_score=80.0 + i * 5.0,
                priority=PriorityTier.HIGH,
                confidence=0.9,
                ranking_position=i,
                selection_reason=f"Top candidate rank #{i}",
                supporting_evidence_ids=(uuid4(),),
                adaptive_score=82.0 + i * 5.0,
                historical_adjustment=2.0,
            )
        )
    return DailyOpportunityQueue(
        selected_opportunities=tuple(queued_list),
        daily_target=10,
        total_considered=10,
        total_qualifying=count,
        apply_count=count,
        review_count=0,
        skipped_count=0,
        priority_strategy=PriorityStrategy.BALANCED,
    )


def test_materialize_daily_queue_success(review_service, opp_repo, outcome_repo):
    queue = create_sample_queue(count=2)
    summary = review_service.materialize_daily_queue(queue)

    assert summary.queue_total == 2
    assert summary.materialized_count == 2
    assert summary.existing_count == 0
    assert len(summary.items) == 2

    for item in summary.items:
        assert item.is_newly_materialized is True
        assert item.opportunity.status == PipelineStatus.QUEUED
        assert item.outcome.current_status == OutcomeLifecycleStatus.SELECTED
        assert item.opportunity.id == item.outcome.opportunity_id

        # Verify persisted in repositories
        persisted_opp = opp_repo.get_by_id(item.opportunity.id)
        assert persisted_opp is not None
        assert persisted_opp.opportunity_score == item.opportunity.opportunity_score

        persisted_outcome = outcome_repo.get_outcome_by_opportunity_id(item.opportunity.id)
        assert persisted_outcome is not None
        assert persisted_outcome.decision_snapshot.recommendation == item.opportunity.recommendation

        # Verify initial OutcomeEvent
        events = outcome_repo.get_events_for_opportunity(item.opportunity.id)
        assert len(events) == 1
        assert events[0].event_type == OutcomeEventType.SELECTED
        assert "Top candidate" in events[0].reason


def test_materialize_daily_queue_idempotency(review_service, opp_repo, outcome_repo):
    queue = create_sample_queue(count=2)

    # First run
    summary1 = review_service.materialize_daily_queue(queue)
    assert summary1.materialized_count == 2
    assert summary1.existing_count == 0

    # Second run with exact same queue
    summary2 = review_service.materialize_daily_queue(queue)
    assert summary2.materialized_count == 0
    assert summary2.existing_count == 2
    assert len(opp_repo.opportunities) == 2
    assert len(outcome_repo.outcomes) == 2

    # Events should not duplicate initial selected event on second materialization
    for item in summary2.items:
        assert item.is_newly_materialized is False
        events = outcome_repo.get_events_for_opportunity(item.opportunity.id)
        assert len(events) == 1


def test_operator_review_approve(review_service, outcome_repo):
    queue = create_sample_queue(count=1)
    summary = review_service.materialize_daily_queue(queue)
    mat_opp = summary.items[0]

    decision = ReviewDecision(
        opportunity_id=mat_opp.opportunity.id,
        verdict=ReviewVerdict.APPROVE,
        reason="Approved after resume alignment check",
        notes="Submit via Greenhouse portal",
        reviewer="OperatorBob",
    )

    result = review_service.review_opportunity(decision)

    assert result.previous_pipeline_status == PipelineStatus.QUEUED
    assert result.resulting_pipeline_status == PipelineStatus.REVIEWED
    assert result.previous_outcome_status == "selected"
    assert result.resulting_outcome_status == "reviewed"
    assert result.opportunity.status == PipelineStatus.REVIEWED
    assert result.outcome.current_status == OutcomeLifecycleStatus.REVIEWED

    # Audit events check
    events = outcome_repo.get_events_for_opportunity(mat_opp.opportunity.id)
    assert len(events) == 2
    assert events[0].event_type == OutcomeEventType.SELECTED
    assert events[1].event_type == OutcomeEventType.REVIEWED
    assert events[1].reason == "Approved after resume alignment check"
    assert events[1].metadata["reviewer"] == "OperatorBob"
    assert events[1].metadata["decision"] == "approve"


def test_operator_review_reject(review_service, outcome_repo):
    queue = create_sample_queue(count=1)
    summary = review_service.materialize_daily_queue(queue)
    mat_opp = summary.items[0]

    decision = ReviewDecision(
        opportunity_id=mat_opp.opportunity.id,
        verdict=ReviewVerdict.REJECT,
        reason="Company compensation band is too low",
        reviewer="OperatorBob",
    )

    result = review_service.review_opportunity(decision)

    assert result.resulting_pipeline_status == PipelineStatus.REJECTED
    assert result.resulting_outcome_status == "rejected"
    assert result.opportunity.status == PipelineStatus.REJECTED
    assert result.outcome.current_status == OutcomeLifecycleStatus.REJECTED

    events = outcome_repo.get_events_for_opportunity(mat_opp.opportunity.id)
    assert len(events) == 2
    assert events[1].event_type == OutcomeEventType.REJECTED
    assert events[1].reason == "Company compensation band is too low"


def test_operator_review_hold(review_service, outcome_repo):
    queue = create_sample_queue(count=1)
    summary = review_service.materialize_daily_queue(queue)
    mat_opp = summary.items[0]

    # Verify initial unreviewed state is SELECTED
    assert mat_opp.outcome.current_status == OutcomeLifecycleStatus.SELECTED
    assert mat_opp.opportunity.status == PipelineStatus.QUEUED

    decision = ReviewDecision(
        opportunity_id=mat_opp.opportunity.id,
        verdict=ReviewVerdict.HOLD,
        reason="Need to verify visa sponsorship policy",
        notes="Awaiting recruiter response",
        reviewer="OperatorBob",
    )

    result = review_service.review_opportunity(decision)

    # Opportunity remains in QUEUED status while Outcome advances to REVIEWED (distinguishable from unreviewed SELECTED)
    assert result.previous_pipeline_status == PipelineStatus.QUEUED
    assert result.resulting_pipeline_status == PipelineStatus.QUEUED
    assert result.previous_outcome_status == "selected"
    assert result.resulting_outcome_status == "reviewed"
    assert result.opportunity.status == PipelineStatus.QUEUED
    assert result.outcome.current_status == OutcomeLifecycleStatus.REVIEWED

    events = outcome_repo.get_events_for_opportunity(mat_opp.opportunity.id)
    assert len(events) == 2
    assert events[0].event_type == OutcomeEventType.SELECTED
    assert events[1].event_type == OutcomeEventType.REVIEWED
    assert events[1].metadata["decision"] == "hold"
    assert events[1].metadata["notes"] == "Awaiting recruiter response"
    assert events[1].metadata["reviewer"] == "OperatorBob"


def test_held_opportunity_can_later_be_approved_or_rejected(review_service, outcome_repo):
    queue = create_sample_queue(count=1)
    summary = review_service.materialize_daily_queue(queue)
    mat_opp = summary.items[0]

    # 1. Place on HOLD
    hold_decision = ReviewDecision(
        opportunity_id=mat_opp.opportunity.id,
        verdict=ReviewVerdict.HOLD,
        reason="Hold for comp check",
        reviewer="OperatorAlice",
    )
    res_hold = review_service.review_opportunity(hold_decision)
    assert res_hold.resulting_pipeline_status == PipelineStatus.QUEUED
    assert res_hold.resulting_outcome_status == "reviewed"

    # 2. Later review: APPROVE
    approve_decision = ReviewDecision(
        opportunity_id=mat_opp.opportunity.id,
        verdict=ReviewVerdict.APPROVE,
        reason="Comp verified and approved",
        reviewer="OperatorAlice",
    )
    res_approve = review_service.review_opportunity(approve_decision)
    assert res_approve.resulting_pipeline_status == PipelineStatus.REVIEWED
    assert res_approve.resulting_outcome_status == "reviewed"

    events = outcome_repo.get_events_for_opportunity(mat_opp.opportunity.id)
    assert len(events) == 3
    assert events[0].event_type == OutcomeEventType.SELECTED
    assert events[1].event_type == OutcomeEventType.REVIEWED
    assert events[1].metadata["decision"] == "hold"
    assert events[2].event_type == OutcomeEventType.REVIEWED
    assert events[2].metadata["decision"] == "approve"


def test_review_opportunity_not_found(review_service):
    decision = ReviewDecision(
        opportunity_id=uuid4(),
        verdict=ReviewVerdict.APPROVE,
    )
    with pytest.raises(ValueError, match="not found"):
        review_service.review_opportunity(decision)


def test_review_opportunity_invalid_transition_when_already_rejected(review_service):
    queue = create_sample_queue(count=1)
    summary = review_service.materialize_daily_queue(queue)
    mat_opp = summary.items[0]

    # First review: Reject
    review_service.review_opportunity(
        ReviewDecision(
            opportunity_id=mat_opp.opportunity.id,
            verdict=ReviewVerdict.REJECT,
            reason="Rejected",
        )
    )

    # Attempting to review again after rejection must raise ValueError
    with pytest.raises(ValueError, match="Cannot review opportunity"):
        review_service.review_opportunity(
            ReviewDecision(
                opportunity_id=mat_opp.opportunity.id,
                verdict=ReviewVerdict.APPROVE,
                reason="Attempting to approve rejected opp",
            )
        )
