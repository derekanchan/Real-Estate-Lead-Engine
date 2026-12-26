from datetime import datetime, timezone
from unittest.mock import MagicMock
from uuid import uuid4

from fastapi import status
from fastapi.testclient import TestClient
import pytest

from app.domain.application_scope import LocationType, WorkArrangement
from app.domain.opportunity import Opportunity, PipelineStatus
from app.domain.opportunity_outcome import (
    OpportunityOutcome,
    OutcomeDecisionSnapshot,
    OutcomeEvent,
    OutcomeEventType,
    OutcomeLifecycleStatus,
)
from app.domain.opportunity_recommendation import Recommendation
from app.domain.opportunity_score import PriorityTier
from app.domain.raw_document import SourceType
from app.main import (
    app,
    get_historical_outcome_service,
    get_opportunity_outcome_repository,
    get_opportunity_persistence_service,
    get_opportunity_repository,
)
from app.repositories.opportunity_outcome_repository import OpportunityOutcomeRepository
from app.repositories.opportunity_repository import OpportunityRepository
from app.services.historical_outcome_service import HistoricalOutcomeService
from app.services.opportunity_persistence_service import (
    OpportunityDetail,
    OpportunityPersistenceService,
)


@pytest.fixture
def mock_outcome_repo():
    return MagicMock(spec=OpportunityOutcomeRepository)


@pytest.fixture
def mock_opp_service():
    return MagicMock(spec=OpportunityPersistenceService)


@pytest.fixture
def mock_opp_repo():
    return MagicMock(spec=OpportunityRepository)


@pytest.fixture
def client(mock_outcome_repo, mock_opp_service, mock_opp_repo):
    app.dependency_overrides[get_opportunity_outcome_repository] = lambda: mock_outcome_repo
    app.dependency_overrides[get_opportunity_persistence_service] = lambda: mock_opp_service
    app.dependency_overrides[get_opportunity_repository] = lambda: mock_opp_repo
    app.dependency_overrides[get_historical_outcome_service] = lambda: HistoricalOutcomeService()
    yield TestClient(app)
    app.dependency_overrides.clear()


def make_sample_opportunity_detail(opp_id, doc_id):
    opp = Opportunity(
        id=opp_id,
        source_document_id=doc_id,
        status=PipelineStatus.QUEUED,
        recommendation=Recommendation.APPLY,
        opportunity_score=89.0,
        priority=PriorityTier.HIGH,
        queue_position=1,
    )
    return OpportunityDetail(
        opportunity=opp,
        job_title="Senior Python Engineer",
        company="TechCorp",
        supporting_evidence_ids=(),
    )


def make_sample_outcome(opp_id, doc_id, current_status=OutcomeLifecycleStatus.SELECTED):
    snap = OutcomeDecisionSnapshot(
        recommendation=Recommendation.APPLY,
        opportunity_score=89.0,
        priority=PriorityTier.HIGH,
        work_arrangement=WorkArrangement.CONTRACT,
        location_type=LocationType.REMOTE,
        source=SourceType.LINKEDIN,
        skill_matches=("python",),
        captured_at=datetime(2026, 8, 21, 10, 0, 0, tzinfo=timezone.utc),
    )
    return OpportunityOutcome(
        opportunity_id=opp_id,
        source_document_id=doc_id,
        decision_snapshot=snap,
        current_status=current_status,
        selected_at=datetime(2026, 8, 21, 10, 0, 0, tzinfo=timezone.utc),
    )


# --- Record Outcome Event Tests ---

def test_record_outcome_event_creates_initial_and_records(client, mock_outcome_repo, mock_opp_service):
    opp_id = uuid4()
    doc_id = uuid4()
    detail = make_sample_opportunity_detail(opp_id, doc_id)
    mock_opp_service.get_opportunity_by_id.return_value = detail

    initial_outcome = make_sample_outcome(opp_id, doc_id, OutcomeLifecycleStatus.SELECTED)
    mock_outcome_repo.get_outcome_by_opportunity_id.return_value = None
    mock_outcome_repo.save_outcome.return_value = initial_outcome

    applied_outcome = initial_outcome.transition_to(OutcomeLifecycleStatus.APPLIED)
    mock_outcome_repo.update_outcome.return_value = applied_outcome

    event = OutcomeEvent(
        outcome_id=initial_outcome.id,
        opportunity_id=opp_id,
        source_document_id=doc_id,
        event_type=OutcomeEventType.APPLIED,
    )
    mock_outcome_repo.record_event.return_value = event
    mock_outcome_repo.get_events_for_opportunity.return_value = [event]

    resp = client.post(
        f"/opportunities/{opp_id}/outcomes/events",
        json={"event_type": "applied", "reason": "Applied through company portal"},
    )

    assert resp.status_code == status.HTTP_201_CREATED
    data = resp.json()
    assert data["outcome"]["current_status"] == "applied"
    assert len(data["events"]) == 1
    assert data["events"][0]["event_type"] == "applied"


def test_record_outcome_event_opportunity_not_found(client, mock_outcome_repo, mock_opp_service):
    opp_id = uuid4()
    mock_outcome_repo.get_outcome_by_opportunity_id.return_value = None
    mock_opp_service.get_opportunity_by_id.return_value = None

    resp = client.post(
        f"/opportunities/{opp_id}/outcomes/events",
        json={"event_type": "applied"},
    )

    assert resp.status_code == status.HTTP_404_NOT_FOUND


def test_record_outcome_event_invalid_event_type(client):
    opp_id = uuid4()
    resp = client.post(
        f"/opportunities/{opp_id}/outcomes/events",
        json={"event_type": "invalid_event_xyz"},
    )
    assert resp.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY


# --- Get Opportunity History Tests ---

def test_get_opportunity_history_found(client, mock_outcome_repo):
    opp_id = uuid4()
    doc_id = uuid4()
    outcome = make_sample_outcome(opp_id, doc_id, OutcomeLifecycleStatus.WON)
    event = OutcomeEvent(
        outcome_id=outcome.id,
        opportunity_id=opp_id,
        source_document_id=doc_id,
        event_type=OutcomeEventType.WON,
    )
    mock_outcome_repo.get_outcome_by_opportunity_id.return_value = outcome
    mock_outcome_repo.get_events_for_opportunity.return_value = [event]

    resp = client.get(f"/opportunities/{opp_id}/history")
    assert resp.status_code == status.HTTP_200_OK
    data = resp.json()
    assert data["outcome"]["current_status"] == "won"
    assert len(data["events"]) == 1


def test_get_opportunity_history_not_found(client, mock_outcome_repo):
    opp_id = uuid4()
    mock_outcome_repo.get_outcome_by_opportunity_id.return_value = None

    resp = client.get(f"/opportunities/{opp_id}/history")
    assert resp.status_code == status.HTTP_404_NOT_FOUND


# --- Historical Metrics Endpoint Tests ---

def test_get_historical_metrics(client, mock_outcome_repo):
    opp_id = uuid4()
    doc_id = uuid4()
    outcome = make_sample_outcome(opp_id, doc_id, OutcomeLifecycleStatus.WON)
    mock_outcome_repo.list_outcomes.return_value = [outcome]

    resp = client.get("/opportunities/history/metrics")
    assert resp.status_code == status.HTTP_200_OK
    data = resp.json()
    assert data["total_opportunities"] == 1
    assert data["reliability"] == "insufficient_data"


# --- Phase 3D Post-Application Lifecycle State Transition Tests ---

def test_applied_to_response_received(client, mock_outcome_repo):
    opp_id = uuid4()
    doc_id = uuid4()
    applied_outcome = make_sample_outcome(opp_id, doc_id, OutcomeLifecycleStatus.APPLIED)
    mock_outcome_repo.get_outcome_by_opportunity_id.return_value = applied_outcome

    resp_outcome = applied_outcome.transition_to(OutcomeLifecycleStatus.RESPONSE_RECEIVED)
    mock_outcome_repo.update_outcome.return_value = resp_outcome

    event = OutcomeEvent(
        outcome_id=applied_outcome.id,
        opportunity_id=opp_id,
        source_document_id=doc_id,
        event_type=OutcomeEventType.RESPONSE_RECEIVED,
        reason="Recruiter reached out on LinkedIn",
    )
    mock_outcome_repo.record_event.return_value = event
    mock_outcome_repo.get_events_for_opportunity.return_value = [event]

    resp = client.post(
        f"/opportunities/{opp_id}/outcomes/events",
        json={"event_type": "response_received", "reason": "Recruiter reached out on LinkedIn"},
    )
    assert resp.status_code == status.HTTP_201_CREATED
    assert resp.json()["outcome"]["current_status"] == "response_received"


def test_applied_to_interview_and_multiple_rounds(client, mock_outcome_repo):
    opp_id = uuid4()
    doc_id = uuid4()
    applied_outcome = make_sample_outcome(opp_id, doc_id, OutcomeLifecycleStatus.APPLIED)
    mock_outcome_repo.get_outcome_by_opportunity_id.return_value = applied_outcome

    # First interview round
    interview_outcome = applied_outcome.transition_to(OutcomeLifecycleStatus.INTERVIEW)
    mock_outcome_repo.update_outcome.return_value = interview_outcome

    event1 = OutcomeEvent(
        outcome_id=applied_outcome.id,
        opportunity_id=opp_id,
        source_document_id=doc_id,
        event_type=OutcomeEventType.INTERVIEW,
        reason="Round 1: Screening",
    )
    mock_outcome_repo.record_event.return_value = event1
    mock_outcome_repo.get_events_for_opportunity.return_value = [event1]

    resp = client.post(
        f"/opportunities/{opp_id}/outcomes/events",
        json={"event_type": "interview", "reason": "Round 1: Screening"},
    )
    assert resp.status_code == status.HTTP_201_CREATED
    assert resp.json()["outcome"]["current_status"] == "interview"

    # Second interview round (INTERVIEW -> INTERVIEW)
    mock_outcome_repo.get_outcome_by_opportunity_id.return_value = interview_outcome
    event2 = OutcomeEvent(
        outcome_id=applied_outcome.id,
        opportunity_id=opp_id,
        source_document_id=doc_id,
        event_type=OutcomeEventType.INTERVIEW,
        reason="Round 2: Technical Assessment",
    )
    mock_outcome_repo.get_events_for_opportunity.return_value = [event1, event2]

    resp2 = client.post(
        f"/opportunities/{opp_id}/outcomes/events",
        json={"event_type": "interview", "reason": "Round 2: Technical Assessment"},
    )
    assert resp2.status_code == status.HTTP_201_CREATED
    assert resp2.json()["outcome"]["current_status"] == "interview"
    assert len(resp2.json()["events"]) == 2


def test_interview_to_offer_and_won(client, mock_outcome_repo):
    opp_id = uuid4()
    doc_id = uuid4()
    interview_outcome = make_sample_outcome(opp_id, doc_id, OutcomeLifecycleStatus.INTERVIEW)
    mock_outcome_repo.get_outcome_by_opportunity_id.return_value = interview_outcome

    # Advance to OFFER
    offer_outcome = interview_outcome.transition_to(OutcomeLifecycleStatus.OFFER, earned_compensation=150000.0)
    mock_outcome_repo.update_outcome.return_value = offer_outcome

    event_offer = OutcomeEvent(
        outcome_id=interview_outcome.id,
        opportunity_id=opp_id,
        source_document_id=doc_id,
        event_type=OutcomeEventType.OFFER,
        reason="Formal offer extended",
    )
    mock_outcome_repo.record_event.return_value = event_offer
    mock_outcome_repo.get_events_for_opportunity.return_value = [event_offer]

    resp = client.post(
        f"/opportunities/{opp_id}/outcomes/events",
        json={"event_type": "offer", "reason": "Formal offer extended", "earned_compensation": 150000.0},
    )
    assert resp.status_code == status.HTTP_201_CREATED
    assert resp.json()["outcome"]["current_status"] == "offer"

    # Advance to WON
    mock_outcome_repo.get_outcome_by_opportunity_id.return_value = offer_outcome
    won_outcome = offer_outcome.transition_to(OutcomeLifecycleStatus.WON)
    mock_outcome_repo.update_outcome.return_value = won_outcome

    event_won = OutcomeEvent(
        outcome_id=interview_outcome.id,
        opportunity_id=opp_id,
        source_document_id=doc_id,
        event_type=OutcomeEventType.WON,
        reason="Offer accepted",
    )
    mock_outcome_repo.get_events_for_opportunity.return_value = [event_offer, event_won]

    resp2 = client.post(
        f"/opportunities/{opp_id}/outcomes/events",
        json={"event_type": "won", "reason": "Offer accepted"},
    )
    assert resp2.status_code == status.HTTP_201_CREATED
    assert resp2.json()["outcome"]["current_status"] == "won"


def test_applied_to_rejection_and_withdrawn(client, mock_outcome_repo):
    opp_id = uuid4()
    doc_id = uuid4()
    applied_outcome = make_sample_outcome(opp_id, doc_id, OutcomeLifecycleStatus.APPLIED)
    mock_outcome_repo.get_outcome_by_opportunity_id.return_value = applied_outcome

    rejected_outcome = applied_outcome.transition_to(OutcomeLifecycleStatus.REJECTED)
    mock_outcome_repo.update_outcome.return_value = rejected_outcome

    event = OutcomeEvent(
        outcome_id=applied_outcome.id,
        opportunity_id=opp_id,
        source_document_id=doc_id,
        event_type=OutcomeEventType.REJECTED,
        reason="Position filled internally",
    )
    mock_outcome_repo.record_event.return_value = event
    mock_outcome_repo.get_events_for_opportunity.return_value = [event]

    resp = client.post(
        f"/opportunities/{opp_id}/outcomes/events",
        json={"event_type": "rejected", "reason": "Position filled internally"},
    )
    assert resp.status_code == status.HTTP_201_CREATED
    assert resp.json()["outcome"]["current_status"] == "rejected"


def test_terminal_state_mutation_rejected(client, mock_outcome_repo):
    opp_id = uuid4()
    doc_id = uuid4()
    won_outcome = make_sample_outcome(opp_id, doc_id, OutcomeLifecycleStatus.WON)
    mock_outcome_repo.get_outcome_by_opportunity_id.return_value = won_outcome

    # Attempting to transition from WON -> INTERVIEW must return 422
    resp = client.post(
        f"/opportunities/{opp_id}/outcomes/events",
        json={"event_type": "interview"},
    )
    assert resp.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
    assert "Invalid lifecycle transition" in resp.json()["detail"]


def test_record_outcome_event_synchronizes_opportunity_pipeline_status_to_reviewed(
    client, mock_outcome_repo, mock_opp_service, mock_opp_repo
):
    """
    Stage 15C.02 Focused Test:
    Verifies that POST /opportunities/{id}/outcomes/events with event_type='reviewed'
    automatically synchronizes opportunities.status to PipelineStatus.REVIEWED
    without any manual out-of-band opp_repo.update_pipeline_status call.
    """
    opp_id = uuid4()
    doc_id = uuid4()
    detail = make_sample_opportunity_detail(opp_id, doc_id)
    assert detail.opportunity.status == PipelineStatus.QUEUED

    mock_opp_service.get_opportunity_by_id.return_value = detail
    initial_outcome = make_sample_outcome(opp_id, doc_id, OutcomeLifecycleStatus.SELECTED)
    mock_outcome_repo.get_outcome_by_opportunity_id.return_value = None
    mock_outcome_repo.save_outcome.return_value = initial_outcome

    reviewed_outcome = initial_outcome.transition_to(OutcomeLifecycleStatus.REVIEWED)
    mock_outcome_repo.update_outcome.return_value = reviewed_outcome

    event = OutcomeEvent(
        outcome_id=initial_outcome.id,
        opportunity_id=opp_id,
        source_document_id=doc_id,
        event_type=OutcomeEventType.REVIEWED,
    )
    mock_outcome_repo.record_event.return_value = event
    mock_outcome_repo.get_events_for_opportunity.return_value = [event]

    # POST review event
    resp = client.post(
        f"/opportunities/{opp_id}/outcomes/events",
        json={"event_type": "reviewed", "reason": "Approved by human operator"},
    )

    assert resp.status_code == status.HTTP_201_CREATED
    assert resp.json()["outcome"]["current_status"] == "reviewed"
    assert len(resp.json()["events"]) == 1
    assert resp.json()["events"][0]["event_type"] == "reviewed"

    # Crucial assertion: opp_repo.update_pipeline_status was called automatically
    # with PipelineStatus.REVIEWED, establishing the submission precondition!
    mock_opp_repo.update_pipeline_status.assert_called_once_with(
        opp_id, PipelineStatus.REVIEWED
    )
