from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest

from app.domain.application_scope import PriorityStrategy
from app.domain.application_submission import (
    ApplicationSubmissionRequest,
    SubmissionChannel,
)
from app.domain.opportunity import Opportunity, PipelineStatus
from app.domain.opportunity_outcome import (
    OpportunityOutcome,
    OutcomeEvent,
    OutcomeEventType,
    OutcomeLifecycleStatus,
)
from app.domain.opportunity_queue import DailyOpportunityQueue, QueuedOpportunity
from app.domain.opportunity_recommendation import Recommendation
from app.domain.opportunity_review import ReviewDecision, ReviewVerdict
from app.domain.opportunity_score import PriorityTier
from app.domain.recruiter_response import (
    InterviewDetails,
    InterviewType,
    RecruiterResponseRequest,
    RecruiterResponseResult,
    ResponseType,
)
from app.services.application_submission_service import ApplicationSubmissionService
from app.services.historical_outcome_service import HistoricalOutcomeService
from app.services.opportunity_review_service import OpportunityReviewService
from app.services.recruiter_response_service import RecruiterResponseService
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


@pytest.fixture
def response_service(opp_repo, outcome_repo):
    return RecruiterResponseService(
        opportunity_repository=opp_repo,
        outcome_repository=outcome_repo,
    )


def create_and_apply_opportunity(
    review_service: OpportunityReviewService,
    submission_service: ApplicationSubmissionService,
    applied_time: datetime | None = None,
) -> UUID:
    doc_id = uuid4()
    queued = QueuedOpportunity(
        document_id=doc_id,
        recommendation=Recommendation.APPLY,
        opportunity_score=90.0,
        priority=PriorityTier.HIGH,
        confidence=0.95,
        ranking_position=1,
        selection_reason="Strong fit",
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
            reviewer="Alice",
        )
    )

    submission_service.submit_application(
        ApplicationSubmissionRequest(
            opportunity_id=opp_id,
            submission_channel=SubmissionChannel.GREENHOUSE,
            applied_at=applied_time or datetime(2026, 8, 24, 10, 0, 0, tzinfo=timezone.utc),
        )
    )
    return opp_id


def test_valid_general_response_after_applied(review_service, submission_service, response_service, opp_repo, outcome_repo):
    applied_time = datetime(2026, 8, 24, 10, 0, 0, tzinfo=timezone.utc)
    opp_id = create_and_apply_opportunity(review_service, submission_service, applied_time=applied_time)

    resp_time = datetime(2026, 8, 24, 14, 0, 0, tzinfo=timezone.utc)
    request = RecruiterResponseRequest(
        opportunity_id=opp_id,
        response_type=ResponseType.GENERAL_RESPONSE,
        responded_at=resp_time,
        recruiter_name="Sarah Connor",
        recruiter_email="sarah@techcorp.io",
        notes="Recruiter acknowledged application and asked for availability",
        external_reference="MSG-4412",
    )

    result = response_service.record_response(request)

    assert isinstance(result, RecruiterResponseResult)
    assert result.response_type == ResponseType.GENERAL_RESPONSE
    assert result.previous_outcome_status == "applied"
    assert result.resulting_outcome_status == "response_received"
    assert result.previous_pipeline_status == PipelineStatus.APPLIED
    assert result.resulting_pipeline_status == PipelineStatus.APPLIED

    # Check OpportunityOutcome updates
    outcome = outcome_repo.get_outcome_by_opportunity_id(opp_id)
    assert outcome.current_status == OutcomeLifecycleStatus.RESPONSE_RECEIVED
    assert outcome.first_response_at == resp_time
    assert outcome.response_time_hours == pytest.approx(4.0, 0.01)

    # Check OutcomeEvent
    events = outcome_repo.get_events_for_opportunity(opp_id)
    assert len(events) == 4
    assert events[-1].event_type == OutcomeEventType.RESPONSE_RECEIVED
    assert events[-1].metadata["recruiter_name"] == "Sarah Connor"
    assert events[-1].metadata["external_reference"] == "MSG-4412"


def test_interview_request_with_details(review_service, submission_service, response_service, outcome_repo):
    applied_time = datetime(2026, 8, 24, 10, 0, 0, tzinfo=timezone.utc)
    opp_id = create_and_apply_opportunity(review_service, submission_service, applied_time=applied_time)

    interview_time = datetime(2026, 8, 26, 15, 0, 0, tzinfo=timezone.utc)
    resp_time = datetime(2026, 8, 24, 12, 30, 0, tzinfo=timezone.utc)

    details = InterviewDetails(
        interview_type=InterviewType.TECHNICAL_SCREEN,
        scheduled_at=interview_time,
        interviewer_names="John Doe, Lead Engineer",
        notes="Focus on distributed systems and Python",
        meeting_link="https://meet.google.com/abc-defg-hij",
        round_number=1,
    )

    request = RecruiterResponseRequest(
        opportunity_id=opp_id,
        response_type=ResponseType.INTERVIEW_REQUEST,
        responded_at=resp_time,
        recruiter_name="Tech Recruiter",
        interview_details=details,
    )

    result = response_service.record_response(request)

    assert result.resulting_outcome_status == "interview"
    assert result.outcome.current_status == OutcomeLifecycleStatus.INTERVIEW
    assert result.outcome.first_response_at == resp_time
    assert result.outcome.response_time_hours == pytest.approx(2.5, 0.01)

    events = outcome_repo.get_events_for_opportunity(opp_id)
    assert events[-1].event_type == OutcomeEventType.INTERVIEW
    assert events[-1].metadata["interview"]["interview_type"] == "technical_screen"
    assert events[-1].metadata["interview"]["meeting_link"] == "https://meet.google.com/abc-defg-hij"
    assert events[-1].metadata["interview"]["round_number"] == 1


def test_recruiter_rejection_after_applied(review_service, submission_service, response_service, opp_repo, outcome_repo):
    applied_time = datetime(2026, 8, 24, 10, 0, 0, tzinfo=timezone.utc)
    opp_id = create_and_apply_opportunity(review_service, submission_service, applied_time=applied_time)

    resp_time = datetime(2026, 8, 25, 10, 0, 0, tzinfo=timezone.utc)
    request = RecruiterResponseRequest(
        opportunity_id=opp_id,
        response_type=ResponseType.REJECTION,
        responded_at=resp_time,
        notes="Position closed due to headcount changes",
    )

    result = response_service.record_response(request)

    assert result.resulting_pipeline_status == PipelineStatus.REJECTED
    assert result.resulting_outcome_status == "rejected"
    assert opp_repo.get_by_id(opp_id).status == PipelineStatus.REJECTED
    assert outcome_repo.get_outcome_by_opportunity_id(opp_id).current_status == OutcomeLifecycleStatus.REJECTED
    assert result.outcome.closed_at == resp_time

    events = outcome_repo.get_events_for_opportunity(opp_id)
    assert events[-1].event_type == OutcomeEventType.REJECTED


def test_invalid_response_before_applied_raises_error(review_service, response_service):
    doc_id = uuid4()
    queued = QueuedOpportunity(
        document_id=doc_id,
        recommendation=Recommendation.APPLY,
        opportunity_score=85.0,
        priority=PriorityTier.HIGH,
        confidence=0.9,
        ranking_position=1,
        selection_reason="Queued",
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

    request = RecruiterResponseRequest(
        opportunity_id=opp_id,
        response_type=ResponseType.GENERAL_RESPONSE,
    )

    with pytest.raises(ValueError, match="Opportunity must be in an active applied state"):
        response_service.record_response(request)


def test_invalid_transition_from_terminal_rejected_state(review_service, submission_service, response_service):
    opp_id = create_and_apply_opportunity(review_service, submission_service)

    # First record rejection
    response_service.record_response(
        RecruiterResponseRequest(
            opportunity_id=opp_id,
            response_type=ResponseType.REJECTION,
        )
    )

    # Attempting to record an interview after rejection must fail
    with pytest.raises(ValueError, match="Cannot record recruiter response"):
        response_service.record_response(
            RecruiterResponseRequest(
                opportunity_id=opp_id,
                response_type=ResponseType.INTERVIEW_REQUEST,
            )
        )


def test_duplicate_response_event_idempotency_guard(review_service, submission_service, response_service):
    opp_id = create_and_apply_opportunity(review_service, submission_service)
    resp_time = datetime(2026, 8, 24, 15, 0, 0, tzinfo=timezone.utc)

    request = RecruiterResponseRequest(
        opportunity_id=opp_id,
        response_type=ResponseType.GENERAL_RESPONSE,
        responded_at=resp_time,
    )

    response_service.record_response(request)

    with pytest.raises(ValueError, match="Duplicate event"):
        response_service.record_response(request)


def test_historical_outcome_metrics_observability(review_service, submission_service, response_service, outcome_repo):
    historical_service = HistoricalOutcomeService()
    applied_time = datetime(2026, 8, 24, 9, 0, 0, tzinfo=timezone.utc)
    opp_id = create_and_apply_opportunity(review_service, submission_service, applied_time=applied_time)

    # 1. Metric after APPLIED
    outcomes1 = outcome_repo.list_outcomes()
    m1 = historical_service.calculate_metrics(outcomes1)
    assert m1.applications_made == 1
    assert m1.responses_received == 0
    assert m1.interviews_held == 0

    # 2. Record Recruiter Interview Request 3 hours later
    resp_time = datetime(2026, 8, 24, 12, 0, 0, tzinfo=timezone.utc)
    response_service.record_response(
        RecruiterResponseRequest(
            opportunity_id=opp_id,
            response_type=ResponseType.INTERVIEW_REQUEST,
            responded_at=resp_time,
            interview_details=InterviewDetails(interview_type=InterviewType.VIDEO_CALL),
        )
    )

    # 3. Metric after INTERVIEW
    outcomes2 = outcome_repo.list_outcomes()
    m2 = historical_service.calculate_metrics(outcomes2)
    assert m2.applications_made == 1
    assert m2.responses_received == 1
    assert m2.interviews_held == 1
    assert m2.overall_response_rate == 1.0
    assert m2.overall_interview_rate == 1.0
    assert m2.avg_response_time_hours == pytest.approx(3.0, 0.01)


def test_full_lifecycle_end_to_end(review_service, submission_service, response_service, opp_repo, outcome_repo):
    doc_id = uuid4()
    queued = QueuedOpportunity(
        document_id=doc_id,
        recommendation=Recommendation.APPLY,
        opportunity_score=92.0,
        priority=PriorityTier.HIGH,
        confidence=0.96,
        ranking_position=1,
        selection_reason="Tier 1 target",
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

    # Step 2: Materialize & Approve
    summary = review_service.materialize_daily_queue(queue)
    opp_id = summary.items[0].opportunity.id
    review_service.review_opportunity(
        ReviewDecision(
            opportunity_id=opp_id,
            verdict=ReviewVerdict.APPROVE,
            reviewer="Alice",
        )
    )

    # Step 3: Apply
    applied_time = datetime(2026, 8, 24, 8, 0, 0, tzinfo=timezone.utc)
    submission_service.submit_application(
        ApplicationSubmissionRequest(
            opportunity_id=opp_id,
            submission_channel=SubmissionChannel.LEVER,
            applied_at=applied_time,
        )
    )

    # Step 4: Recruiter General Response
    t1 = datetime(2026, 8, 24, 11, 0, 0, tzinfo=timezone.utc)
    response_service.record_response(
        RecruiterResponseRequest(
            opportunity_id=opp_id,
            response_type=ResponseType.GENERAL_RESPONSE,
            responded_at=t1,
            recruiter_name="Bob Recruiter",
        )
    )

    # Step 4: Subsequent Interview Scheduled
    t2 = datetime(2026, 8, 24, 15, 0, 0, tzinfo=timezone.utc)
    response_service.record_response(
        RecruiterResponseRequest(
            opportunity_id=opp_id,
            response_type=ResponseType.TECHNICAL_INTERVIEW,
            responded_at=t2,
            interview_details=InterviewDetails(
                interview_type=InterviewType.TECHNICAL_SCREEN,
                round_number=2,
            ),
        )
    )

    # Verification
    opp = opp_repo.get_by_id(opp_id)
    outcome = outcome_repo.get_outcome_by_opportunity_id(opp_id)
    assert opp.status == PipelineStatus.APPLIED
    assert outcome.current_status == OutcomeLifecycleStatus.INTERVIEW
    assert outcome.first_response_at == t1
    assert outcome.response_time_hours == pytest.approx(3.0, 0.01)

    events = outcome_repo.get_events_for_opportunity(opp_id)
    assert len(events) == 5
    assert [e.event_type for e in events] == [
        OutcomeEventType.SELECTED,
        OutcomeEventType.REVIEWED,
        OutcomeEventType.APPLIED,
        OutcomeEventType.RESPONSE_RECEIVED,
        OutcomeEventType.INTERVIEW,
    ]
