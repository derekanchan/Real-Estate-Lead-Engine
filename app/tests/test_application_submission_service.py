from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest

from app.domain.application_scope import PriorityStrategy
from app.domain.application_submission import (
    ApplicationSubmissionRequest,
    ApplicationSubmissionResult,
    SubmissionChannel,
)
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
from app.domain.opportunity_review import ReviewDecision, ReviewVerdict
from app.domain.opportunity_score import PriorityTier
from app.services.application_submission_service import ApplicationSubmissionService
from app.services.historical_outcome_service import HistoricalOutcomeService
from app.services.opportunity_review_service import OpportunityReviewService
from app.tests.test_opportunity_review_service import (
    InMemoryOpportunityRepository,
    InMemoryOutcomeRepository,
)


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


@pytest.fixture
def submission_service(opp_repo, outcome_repo):
    return ApplicationSubmissionService(
        opportunity_repository=opp_repo,
        outcome_repository=outcome_repo,
    )


def create_and_approve_sample_opportunity(review_service) -> UUID:
    doc_id = uuid4()
    queued = QueuedOpportunity(
        document_id=doc_id,
        recommendation=Recommendation.APPLY,
        opportunity_score=88.0,
        priority=PriorityTier.HIGH,
        confidence=0.95,
        ranking_position=1,
        selection_reason="Top match for Senior Backend Engineer",
        supporting_evidence_ids=(uuid4(),),
    )
    queue = DailyOpportunityQueue(
        selected_opportunities=(queued,),
        daily_target=5,
        total_considered=10,
        total_qualifying=1,
        apply_count=1,
        review_count=0,
        skipped_count=0,
        priority_strategy=PriorityStrategy.BALANCED,
    )
    summary = review_service.materialize_daily_queue(queue)
    opp_id = summary.items[0].opportunity.id

    review_service.review_opportunity(
        ReviewDecision(
            opportunity_id=opp_id,
            verdict=ReviewVerdict.APPROVE,
            reason="Approved for application",
            reviewer="Alice",
        )
    )
    return opp_id


def test_valid_submission_from_reviewed(review_service, submission_service, opp_repo, outcome_repo):
    opp_id = create_and_approve_sample_opportunity(review_service)
    applied_time = datetime(2026, 8, 24, 14, 30, 0, tzinfo=timezone.utc)

    request = ApplicationSubmissionRequest(
        opportunity_id=opp_id,
        submission_channel=SubmissionChannel.GREENHOUSE,
        applied_at=applied_time,
        confirmation_reference="GH-CONF-98765",
        customized_notes="Tailored cover letter v2 attached",
        applicant="Alice",
    )

    result = submission_service.submit_application(request)

    # 1. Resulting state checks
    assert isinstance(result, ApplicationSubmissionResult)
    assert result.submission_channel == "greenhouse"
    assert result.applied_at == applied_time
    assert result.confirmation_reference == "GH-CONF-98765"
    assert result.customized_notes == "Tailored cover letter v2 attached"
    assert result.applicant == "Alice"

    # 2. Opportunity state transition: REVIEWED -> APPLIED
    assert result.opportunity.status == PipelineStatus.APPLIED
    persisted_opp = opp_repo.get_by_id(opp_id)
    assert persisted_opp is not None
    assert persisted_opp.status == PipelineStatus.APPLIED

    # 3. Outcome state transition: REVIEWED -> APPLIED & applied_at set
    assert result.outcome.current_status == OutcomeLifecycleStatus.APPLIED
    assert result.outcome.applied_at == applied_time
    persisted_outcome = outcome_repo.get_outcome_by_opportunity_id(opp_id)
    assert persisted_outcome is not None
    assert persisted_outcome.current_status == OutcomeLifecycleStatus.APPLIED
    assert persisted_outcome.applied_at == applied_time

    # 4. Audit Event verification
    events = outcome_repo.get_events_for_opportunity(opp_id)
    assert len(events) == 3
    assert events[0].event_type == OutcomeEventType.SELECTED
    assert events[1].event_type == OutcomeEventType.REVIEWED
    assert events[2].event_type == OutcomeEventType.APPLIED
    assert events[2].occurred_at == applied_time
    assert events[2].metadata["submission_channel"] == "greenhouse"
    assert events[2].metadata["confirmation_reference"] == "GH-CONF-98765"
    assert events[2].metadata["customized_notes"] == "Tailored cover letter v2 attached"
    assert events[2].metadata["applicant"] == "Alice"
    assert events[2].metadata["previous_pipeline_status"] == "reviewed"
    assert events[2].metadata["resulting_pipeline_status"] == "applied"
    assert events[2].metadata["previous_outcome_status"] == "reviewed"
    assert events[2].metadata["resulting_outcome_status"] == "applied"


def test_submission_default_applied_at_when_omitted(review_service, submission_service, outcome_repo):
    opp_id = create_and_approve_sample_opportunity(review_service)

    request = ApplicationSubmissionRequest(
        opportunity_id=opp_id,
        submission_channel="email",
    )

    result = submission_service.submit_application(request)

    assert result.submission_channel == "email"
    assert isinstance(result.applied_at, datetime)
    assert result.outcome.applied_at == result.applied_at


def test_unreviewed_selected_opportunity_cannot_be_submitted(review_service, submission_service, opp_repo, outcome_repo):
    doc_id = uuid4()
    queued = QueuedOpportunity(
        document_id=doc_id,
        recommendation=Recommendation.APPLY,
        opportunity_score=85.0,
        priority=PriorityTier.HIGH,
        confidence=0.9,
        ranking_position=1,
        selection_reason="Match",
    )
    queue = DailyOpportunityQueue(
        selected_opportunities=(queued,),
        daily_target=5,
        total_considered=5,
        total_qualifying=1,
        apply_count=1,
        review_count=0,
        skipped_count=0,
        priority_strategy=PriorityStrategy.BALANCED,
    )
    summary = review_service.materialize_daily_queue(queue)
    opp_id = summary.items[0].opportunity.id

    request = ApplicationSubmissionRequest(
        opportunity_id=opp_id,
        submission_channel=SubmissionChannel.COMPANY_PORTAL,
    )

    with pytest.raises(ValueError, match="Opportunity must be in 'reviewed' status"):
        submission_service.submit_application(request)

    # Verify no partial state mutation
    assert opp_repo.get_by_id(opp_id).status == PipelineStatus.QUEUED
    assert outcome_repo.get_outcome_by_opportunity_id(opp_id).current_status == OutcomeLifecycleStatus.SELECTED
    assert len(outcome_repo.get_events_for_opportunity(opp_id)) == 1


def test_held_opportunity_cannot_be_submitted_without_approval(review_service, submission_service, opp_repo, outcome_repo):
    doc_id = uuid4()
    queued = QueuedOpportunity(
        document_id=doc_id,
        recommendation=Recommendation.APPLY,
        opportunity_score=85.0,
        priority=PriorityTier.HIGH,
        confidence=0.9,
        ranking_position=1,
        selection_reason="Match",
    )
    queue = DailyOpportunityQueue(
        selected_opportunities=(queued,),
        daily_target=5,
        total_considered=5,
        total_qualifying=1,
        apply_count=1,
        review_count=0,
        skipped_count=0,
        priority_strategy=PriorityStrategy.BALANCED,
    )
    summary = review_service.materialize_daily_queue(queue)
    opp_id = summary.items[0].opportunity.id

    # Place on HOLD
    review_service.review_opportunity(
        ReviewDecision(
            opportunity_id=opp_id,
            verdict=ReviewVerdict.HOLD,
            reason="Hold for review",
        )
    )

    request = ApplicationSubmissionRequest(
        opportunity_id=opp_id,
        submission_channel=SubmissionChannel.LEVER,
    )

    with pytest.raises(ValueError, match="Opportunity must be in 'reviewed' status"):
        submission_service.submit_application(request)

    assert opp_repo.get_by_id(opp_id).status == PipelineStatus.QUEUED


def test_rejected_opportunity_cannot_be_submitted(review_service, submission_service, opp_repo, outcome_repo):
    doc_id = uuid4()
    queued = QueuedOpportunity(
        document_id=doc_id,
        recommendation=Recommendation.APPLY,
        opportunity_score=85.0,
        priority=PriorityTier.HIGH,
        confidence=0.9,
        ranking_position=1,
        selection_reason="Match",
    )
    queue = DailyOpportunityQueue(
        selected_opportunities=(queued,),
        daily_target=5,
        total_considered=5,
        total_qualifying=1,
        apply_count=1,
        review_count=0,
        skipped_count=0,
        priority_strategy=PriorityStrategy.BALANCED,
    )
    summary = review_service.materialize_daily_queue(queue)
    opp_id = summary.items[0].opportunity.id

    # Reject
    review_service.review_opportunity(
        ReviewDecision(
            opportunity_id=opp_id,
            verdict=ReviewVerdict.REJECT,
            reason="Comp out of band",
        )
    )

    request = ApplicationSubmissionRequest(
        opportunity_id=opp_id,
        submission_channel=SubmissionChannel.ASHBY,
    )

    with pytest.raises(ValueError, match="Opportunity must be in 'reviewed' status"):
        submission_service.submit_application(request)

    assert opp_repo.get_by_id(opp_id).status == PipelineStatus.REJECTED


def test_already_applied_opportunity_cannot_duplicate_submission(review_service, submission_service):
    opp_id = create_and_approve_sample_opportunity(review_service)

    request = ApplicationSubmissionRequest(
        opportunity_id=opp_id,
        submission_channel=SubmissionChannel.COMPANY_PORTAL,
    )

    # First submission succeeds
    submission_service.submit_application(request)

    # Second submission attempt is rejected
    with pytest.raises(ValueError, match="has already been submitted"):
        submission_service.submit_application(request)


def test_submission_request_validation_errors():
    with pytest.raises(ValueError, match="opportunity_id must be a UUID"):
        ApplicationSubmissionRequest(
            opportunity_id="invalid-id",  # type: ignore
            submission_channel=SubmissionChannel.EMAIL,
        )

    with pytest.raises(ValueError, match="submission_channel must be a valid SubmissionChannel"):
        ApplicationSubmissionRequest(
            opportunity_id=uuid4(),
            submission_channel="",
        )


def test_submission_reflected_in_historical_outcome_service(review_service, submission_service, outcome_repo):
    historical_service = HistoricalOutcomeService()
    opp_id = create_and_approve_sample_opportunity(review_service)
    applied_time = datetime(2026, 8, 24, 15, 0, 0, tzinfo=timezone.utc)

    # Initial metrics before submission
    outcomes_before = outcome_repo.list_outcomes()
    metrics_before = historical_service.calculate_metrics(outcomes_before)
    assert metrics_before.total_opportunities == 1
    assert metrics_before.applications_made == 0

    # Submit application
    submission_service.submit_application(
        ApplicationSubmissionRequest(
            opportunity_id=opp_id,
            submission_channel=SubmissionChannel.MANUAL,
            applied_at=applied_time,
        )
    )

    # Metrics after submission naturally observe the new APPLIED outcome
    outcomes_after = outcome_repo.list_outcomes()
    metrics_after = historical_service.calculate_metrics(outcomes_after)
    assert metrics_after.total_opportunities == 1
    assert metrics_after.applications_made == 1
    assert metrics_after.opportunities_selected == 1


def test_end_to_end_materialize_review_apply_flow(review_service, submission_service, opp_repo, outcome_repo):
    doc_id = uuid4()
    queued = QueuedOpportunity(
        document_id=doc_id,
        recommendation=Recommendation.APPLY,
        opportunity_score=95.0,
        priority=PriorityTier.HIGH,
        confidence=0.98,
        ranking_position=1,
        selection_reason="Target match",
    )
    queue = DailyOpportunityQueue(
        selected_opportunities=(queued,),
        daily_target=5,
        total_considered=10,
        total_qualifying=1,
        apply_count=1,
        review_count=0,
        skipped_count=0,
        priority_strategy=PriorityStrategy.BALANCED,
    )

    # 1. Step 2 Materialization
    summary = review_service.materialize_daily_queue(queue)
    opp_id = summary.items[0].opportunity.id
    assert opp_repo.get_by_id(opp_id).status == PipelineStatus.QUEUED
    assert outcome_repo.get_outcome_by_opportunity_id(opp_id).current_status == OutcomeLifecycleStatus.SELECTED

    # 2. Step 2 Operator Review (APPROVE)
    rev_res = review_service.review_opportunity(
        ReviewDecision(
            opportunity_id=opp_id,
            verdict=ReviewVerdict.APPROVE,
            reason="Approved",
            reviewer="Alice",
        )
    )
    assert opp_repo.get_by_id(opp_id).status == PipelineStatus.REVIEWED
    assert outcome_repo.get_outcome_by_opportunity_id(opp_id).current_status == OutcomeLifecycleStatus.REVIEWED

    # 3. Step 3 Application Submission
    applied_time = datetime(2026, 8, 24, 16, 0, 0, tzinfo=timezone.utc)
    sub_res = submission_service.submit_application(
        ApplicationSubmissionRequest(
            opportunity_id=opp_id,
            submission_channel=SubmissionChannel.ASHBY,
            applied_at=applied_time,
            confirmation_reference="ASH-9912",
            customized_notes="Resume v3 with cloud certs",
            applicant="Alice",
        )
    )

    # 4. Final verification
    assert sub_res.opportunity.status == PipelineStatus.APPLIED
    assert sub_res.outcome.current_status == OutcomeLifecycleStatus.APPLIED
    assert sub_res.outcome.applied_at == applied_time
    assert opp_repo.get_by_id(opp_id).status == PipelineStatus.APPLIED
    assert outcome_repo.get_outcome_by_opportunity_id(opp_id).current_status == OutcomeLifecycleStatus.APPLIED

    events = outcome_repo.get_events_for_opportunity(opp_id)
    assert len(events) == 3
    assert events[0].event_type == OutcomeEventType.SELECTED
    assert events[1].event_type == OutcomeEventType.REVIEWED
    assert events[2].event_type == OutcomeEventType.APPLIED
    assert events[2].metadata["confirmation_reference"] == "ASH-9912"
