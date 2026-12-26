from datetime import datetime, timedelta, timezone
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
    RecruiterResponseRequest,
    ResponseType,
)
from app.domain.stale_application import (
    FollowUpConfig,
    FollowUpRecordRequest,
    FollowUpRecordResult,
    StaleAssessment,
    StaleScanSummary,
)
from app.services.application_submission_service import ApplicationSubmissionService
from app.services.historical_outcome_service import HistoricalOutcomeService
from app.services.opportunity_review_service import OpportunityReviewService
from app.services.recruiter_response_service import RecruiterResponseService
from app.services.stale_application_service import StaleApplicationService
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


@pytest.fixture
def stale_service(opp_repo, outcome_repo):
    return StaleApplicationService(
        opportunity_repository=opp_repo,
        outcome_repository=outcome_repo,
    )


def create_applied_opportunity(
    review_service: OpportunityReviewService,
    submission_service: ApplicationSubmissionService,
    applied_time: datetime,
) -> UUID:
    doc_id = uuid4()
    queued = QueuedOpportunity(
        document_id=doc_id,
        recommendation=Recommendation.APPLY,
        opportunity_score=89.0,
        priority=PriorityTier.HIGH,
        confidence=0.95,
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
            applied_at=applied_time,
        )
    )
    return opp_id


def test_detect_stale_applications_threshold(review_service, submission_service, stale_service):
    t0 = datetime(2026, 8, 10, 10, 0, 0, tzinfo=timezone.utc)
    opp_id = create_applied_opportunity(review_service, submission_service, applied_time=t0)

    config = FollowUpConfig(stale_threshold_days=7.0)

    # 1. Exactly at threshold (7 days later)
    t_exact = t0 + timedelta(days=7.0)
    assessment_exact = stale_service.evaluate_opportunity_staleness(opp_id, now=t_exact, config=config)
    assert assessment_exact.is_stale is True
    assert assessment_exact.is_eligible_for_follow_up is True
    assert assessment_exact.age_days == pytest.approx(7.0, 0.01)

    # 2. Beyond threshold (10 days later)
    t_beyond = t0 + timedelta(days=10.0)
    assessment_beyond = stale_service.evaluate_opportunity_staleness(opp_id, now=t_beyond, config=config)
    assert assessment_beyond.is_stale is True
    assert assessment_beyond.is_eligible_for_follow_up is True
    assert assessment_beyond.age_days == pytest.approx(10.0, 0.01)


def test_exclude_fresh_applications(review_service, submission_service, stale_service):
    t0 = datetime(2026, 8, 20, 10, 0, 0, tzinfo=timezone.utc)
    opp_id = create_applied_opportunity(review_service, submission_service, applied_time=t0)

    config = FollowUpConfig(stale_threshold_days=7.0)

    # Evaluated 3 days later
    t_fresh = t0 + timedelta(days=3.0)
    assessment = stale_service.evaluate_opportunity_staleness(opp_id, now=t_fresh, config=config)
    assert assessment.is_stale is False
    assert assessment.is_eligible_for_follow_up is False
    assert "fresh" in assessment.eligibility_reason


def test_exclude_responded_and_interview_applications(
    review_service, submission_service, response_service, stale_service
):
    t0 = datetime(2026, 8, 1, 10, 0, 0, tzinfo=timezone.utc)
    opp_id = create_applied_opportunity(review_service, submission_service, applied_time=t0)

    # Recruiter response recorded 2 days later
    t_resp = t0 + timedelta(days=2.0)
    response_service.record_response(
        RecruiterResponseRequest(
            opportunity_id=opp_id,
            response_type=ResponseType.GENERAL_RESPONSE,
            responded_at=t_resp,
        )
    )

    # Evaluated 15 days later (would be stale if unresponded)
    t_check = t0 + timedelta(days=15.0)
    assessment = stale_service.evaluate_opportunity_staleness(opp_id, now=t_check)
    assert assessment.is_stale is False
    assert assessment.is_eligible_for_follow_up is False
    assert "not in an active un-responded APPLIED state" in assessment.eligibility_reason


def test_exclude_terminal_applications(
    review_service, submission_service, response_service, stale_service
):
    t0 = datetime(2026, 8, 1, 10, 0, 0, tzinfo=timezone.utc)
    opp_id = create_applied_opportunity(review_service, submission_service, applied_time=t0)

    # Recruiter rejection recorded
    response_service.record_response(
        RecruiterResponseRequest(
            opportunity_id=opp_id,
            response_type=ResponseType.REJECTION,
            responded_at=t0 + timedelta(days=3.0),
        )
    )

    assessment = stale_service.evaluate_opportunity_staleness(opp_id, now=t0 + timedelta(days=20.0))
    assert assessment.is_stale is False
    assert assessment.is_eligible_for_follow_up is False


def test_follow_up_eligibility_and_cooldown(review_service, submission_service, stale_service):
    t0 = datetime(2026, 8, 1, 10, 0, 0, tzinfo=timezone.utc)
    opp_id = create_applied_opportunity(review_service, submission_service, applied_time=t0)

    config = FollowUpConfig(stale_threshold_days=7.0, follow_up_cooldown_days=5.0, max_follow_up_attempts=2)

    # Day 8: First follow-up is eligible and recorded
    t_fu1 = t0 + timedelta(days=8.0)
    res1 = stale_service.record_follow_up(
        FollowUpRecordRequest(opportunity_id=opp_id, channel="email", sent_at=t_fu1),
        config=config,
    )
    assert res1.attempt_number == 1

    # Day 10 (2 days after follow-up #1): Cooldown is active, ineligible
    t_fu2_early = t0 + timedelta(days=10.0)
    assessment_cooldown = stale_service.evaluate_opportunity_staleness(opp_id, now=t_fu2_early, config=config)
    assert assessment_cooldown.is_stale is True
    assert assessment_cooldown.is_eligible_for_follow_up is False
    assert "Cooldown active" in assessment_cooldown.eligibility_reason

    with pytest.raises(ValueError, match="Cooldown active"):
        stale_service.record_follow_up(
            FollowUpRecordRequest(opportunity_id=opp_id, sent_at=t_fu2_early),
            config=config,
        )

    # Day 14 (6 days after follow-up #1): Cooldown expired, second follow-up is eligible
    t_fu2_ok = t0 + timedelta(days=14.0)
    assessment_ready = stale_service.evaluate_opportunity_staleness(opp_id, now=t_fu2_ok, config=config)
    assert assessment_ready.is_eligible_for_follow_up is True

    res2 = stale_service.record_follow_up(
        FollowUpRecordRequest(opportunity_id=opp_id, channel="email", sent_at=t_fu2_ok),
        config=config,
    )
    assert res2.attempt_number == 2


def test_max_follow_up_attempts_exhaustion(review_service, submission_service, stale_service):
    t0 = datetime(2026, 8, 1, 10, 0, 0, tzinfo=timezone.utc)
    opp_id = create_applied_opportunity(review_service, submission_service, applied_time=t0)

    config = FollowUpConfig(stale_threshold_days=5.0, follow_up_cooldown_days=3.0, max_follow_up_attempts=2)

    # Attempt 1 (Day 6)
    stale_service.record_follow_up(
        FollowUpRecordRequest(opportunity_id=opp_id, sent_at=t0 + timedelta(days=6.0)),
        config=config,
    )

    # Attempt 2 (Day 10)
    stale_service.record_follow_up(
        FollowUpRecordRequest(opportunity_id=opp_id, sent_at=t0 + timedelta(days=10.0)),
        config=config,
    )

    # Attempt 3 (Day 15): Max attempts reached, ineligible
    t_fu3 = t0 + timedelta(days=15.0)
    assessment = stale_service.evaluate_opportunity_staleness(opp_id, now=t_fu3, config=config)
    assert assessment.is_stale is True
    assert assessment.is_eligible_for_follow_up is False
    assert "Max follow-up attempts reached" in assessment.eligibility_reason

    with pytest.raises(ValueError, match="Max follow-up attempts reached"):
        stale_service.record_follow_up(
            FollowUpRecordRequest(opportunity_id=opp_id, sent_at=t_fu3),
            config=config,
        )


def test_record_follow_up_audit_event(review_service, submission_service, stale_service, outcome_repo):
    t0 = datetime(2026, 8, 1, 10, 0, 0, tzinfo=timezone.utc)
    opp_id = create_applied_opportunity(review_service, submission_service, applied_time=t0)

    t_fu = t0 + timedelta(days=8.0)
    result = stale_service.record_follow_up(
        FollowUpRecordRequest(
            opportunity_id=opp_id,
            channel="recruiter_message",
            notes="Followed up with hiring lead directly",
            performed_by="OperatorJane",
            sent_at=t_fu,
        )
    )

    assert isinstance(result, FollowUpRecordResult)
    assert result.attempt_number == 1
    assert result.channel == "recruiter_message"
    assert result.performed_by == "OperatorJane"
    assert result.sent_at == t_fu

    # Verify event
    events = outcome_repo.get_events_for_opportunity(opp_id)
    assert len(events) == 4
    fu_event = events[-1]
    assert fu_event.event_type == OutcomeEventType.NOTE_ADDED
    assert fu_event.occurred_at == t_fu
    assert fu_event.metadata["action"] == "follow_up"
    assert fu_event.metadata["attempt_number"] == 1
    assert fu_event.metadata["channel"] == "recruiter_message"
    assert fu_event.metadata["performed_by"] == "OperatorJane"


def test_follow_up_does_not_mutate_application_state(
    review_service, submission_service, stale_service, opp_repo, outcome_repo
):
    t0 = datetime(2026, 8, 1, 10, 0, 0, tzinfo=timezone.utc)
    opp_id = create_applied_opportunity(review_service, submission_service, applied_time=t0)

    outcome_before = outcome_repo.get_outcome_by_opportunity_id(opp_id)
    opp_before = opp_repo.get_by_id(opp_id)

    stale_service.record_follow_up(
        FollowUpRecordRequest(opportunity_id=opp_id, sent_at=t0 + timedelta(days=8.0))
    )

    outcome_after = outcome_repo.get_outcome_by_opportunity_id(opp_id)
    opp_after = opp_repo.get_by_id(opp_id)

    assert opp_after.status == PipelineStatus.APPLIED
    assert outcome_after.current_status == OutcomeLifecycleStatus.APPLIED
    assert outcome_after.applied_at == outcome_before.applied_at
    assert outcome_after.first_response_at is None
    assert outcome_after.closed_at is None


def test_auto_timeout_to_no_response(
    review_service, submission_service, stale_service, opp_repo, outcome_repo
):
    t0 = datetime(2026, 8, 1, 10, 0, 0, tzinfo=timezone.utc)
    opp_id = create_applied_opportunity(review_service, submission_service, applied_time=t0)

    t_timeout = t0 + timedelta(days=35.0)
    timed_out_outcome = stale_service.finalize_no_response_timeout(
        opportunity_id=opp_id,
        timed_out_at=t_timeout,
        reason="Automated 30-day non-response timeout",
    )

    assert timed_out_outcome.current_status == OutcomeLifecycleStatus.NO_RESPONSE
    assert timed_out_outcome.closed_at == t_timeout
    assert opp_repo.get_by_id(opp_id).status == PipelineStatus.COMPLETED

    events = outcome_repo.get_events_for_opportunity(opp_id)
    assert events[-1].event_type == OutcomeEventType.NO_RESPONSE
    assert events[-1].occurred_at == t_timeout


def test_historical_metrics_observability_on_no_response(
    review_service, submission_service, stale_service, outcome_repo
):
    historical_service = HistoricalOutcomeService()
    t0 = datetime(2026, 8, 1, 10, 0, 0, tzinfo=timezone.utc)
    opp_id = create_applied_opportunity(review_service, submission_service, applied_time=t0)

    # Before timeout
    m_before = historical_service.calculate_metrics(outcome_repo.list_outcomes())
    assert m_before.applications_made == 1
    assert m_before.no_responses_recorded == 0

    # Finalize timeout
    stale_service.finalize_no_response_timeout(opp_id, timed_out_at=t0 + timedelta(days=30.0))

    # After timeout
    m_after = historical_service.calculate_metrics(outcome_repo.list_outcomes())
    assert m_after.applications_made == 1
    assert m_after.no_responses_recorded == 1
    assert m_after.overall_no_response_rate == 1.0


def test_repeated_scan_is_idempotent(review_service, submission_service, stale_service, outcome_repo):
    t0 = datetime(2026, 8, 1, 10, 0, 0, tzinfo=timezone.utc)
    create_applied_opportunity(review_service, submission_service, applied_time=t0)

    t_scan = t0 + timedelta(days=10.0)

    summary1 = stale_service.scan_stale_applications(now=t_scan)
    events_count1 = len(outcome_repo.events)

    summary2 = stale_service.scan_stale_applications(now=t_scan)
    events_count2 = len(outcome_repo.events)

    assert summary1.total_scanned == summary2.total_scanned
    assert summary1.stale_count == summary2.stale_count
    assert summary1.eligible_count == summary2.eligible_count
    assert events_count1 == events_count2  # Zero event or state mutations during scans


def test_full_lifecycle_materialize_approve_apply_stale_followup(
    review_service, submission_service, stale_service, opp_repo, outcome_repo
):
    # 1. Step 2 Materialize & Approve
    doc_id = uuid4()
    queued = QueuedOpportunity(
        document_id=doc_id,
        recommendation=Recommendation.APPLY,
        opportunity_score=94.0,
        priority=PriorityTier.HIGH,
        confidence=0.97,
        ranking_position=1,
        selection_reason="Strategic target",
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

    # 2. Step 3 Apply
    t0 = datetime(2026, 8, 1, 8, 0, 0, tzinfo=timezone.utc)
    submission_service.submit_application(
        ApplicationSubmissionRequest(
            opportunity_id=opp_id,
            submission_channel=SubmissionChannel.ASHBY,
            applied_at=t0,
        )
    )

    # 3. Advance time and scan
    t_check = t0 + timedelta(days=8.0)
    scan = stale_service.scan_stale_applications(now=t_check)
    assert scan.stale_count == 1
    assert scan.eligible_count == 1

    # 4. Record Follow-Up
    fu_res = stale_service.record_follow_up(
        FollowUpRecordRequest(
            opportunity_id=opp_id,
            channel="email",
            notes="Checking status of application with recruiting team",
            sent_at=t_check,
        )
    )
    assert fu_res.attempt_number == 1
    assert opp_repo.get_by_id(opp_id).status == PipelineStatus.APPLIED
    assert outcome_repo.get_outcome_by_opportunity_id(opp_id).current_status == OutcomeLifecycleStatus.APPLIED

    events = outcome_repo.get_events_for_opportunity(opp_id)
    assert [e.event_type for e in events] == [
        OutcomeEventType.SELECTED,
        OutcomeEventType.REVIEWED,
        OutcomeEventType.APPLIED,
        OutcomeEventType.NOTE_ADDED,
    ]
