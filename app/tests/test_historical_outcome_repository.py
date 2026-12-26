from datetime import datetime, timezone
from unittest.mock import MagicMock
from uuid import uuid4

import pytest

from app.domain.application_scope import LocationType, WorkArrangement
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
from app.repositories.exceptions import RepositoryError
from app.repositories.opportunity_outcome_repository import OpportunityOutcomeRepository


@pytest.fixture
def mock_supabase():
    return MagicMock()


@pytest.fixture
def repository(mock_supabase):
    return OpportunityOutcomeRepository(client=mock_supabase)


def create_sample_outcome_entity(
    opp_id=None,
    doc_id=None,
    outcome_id=None,
    status=OutcomeLifecycleStatus.SELECTED,
):
    snapshot = OutcomeDecisionSnapshot(
        recommendation=Recommendation.APPLY,
        opportunity_score=88.5,
        priority=PriorityTier.HIGH,
        work_arrangement=WorkArrangement.CONTRACT,
        location_type=LocationType.REMOTE,
        compensation_type="hourly",
        expected_compensation=120.0,
        source=SourceType.LINKEDIN,
        skill_matches=("python", "docker"),
        scope_version="v2",
        recommendation_confidence=0.92,
        captured_at=datetime(2026, 8, 21, 12, 0, 0, tzinfo=timezone.utc),
    )
    return OpportunityOutcome(
        id=outcome_id or uuid4(),
        opportunity_id=opp_id or uuid4(),
        source_document_id=doc_id or uuid4(),
        decision_snapshot=snapshot,
        current_status=status,
        selected_at=datetime(2026, 8, 21, 12, 0, 0, tzinfo=timezone.utc),
        created_at=datetime(2026, 8, 21, 12, 0, 0, tzinfo=timezone.utc),
        updated_at=datetime(2026, 8, 21, 12, 0, 0, tzinfo=timezone.utc),
    )


# --- Serialization & Mapping ---

def test_entity_to_payload_mapping(repository):
    outcome = create_sample_outcome_entity()
    payload = repository._entity_to_payload(outcome)

    assert payload["id"] == str(outcome.id)
    assert payload["opportunity_id"] == str(outcome.opportunity_id)
    assert payload["source_document_id"] == str(outcome.source_document_id)
    assert payload["current_status"] == "selected"
    assert payload["decision_snapshot"]["recommendation"] == "apply"
    assert payload["decision_snapshot"]["opportunity_score"] == 88.5
    assert payload["decision_snapshot"]["work_arrangement"] == "contract"
    assert payload["decision_snapshot"]["source"] == "linkedin"
    assert payload["decision_snapshot"]["skill_matches"] == ["python", "docker"]


def test_row_to_entity_mapping(repository):
    out_id = uuid4()
    opp_id = uuid4()
    doc_id = uuid4()
    row = {
        "id": str(out_id),
        "opportunity_id": str(opp_id),
        "source_document_id": str(doc_id),
        "current_status": "won",
        "decision_snapshot": {
            "recommendation": "apply",
            "opportunity_score": 95.0,
            "priority": "high",
            "work_arrangement": "contract",
            "location_type": "remote",
            "compensation_type": "fixed",
            "expected_compensation": 5000.0,
            "source": "linkedin",
            "skill_matches": ["python"],
            "scope_version": "v1",
            "recommendation_confidence": 0.99,
            "captured_at": "2026-08-21T12:00:00+00:00",
        },
        "selected_at": "2026-08-21T12:00:00+00:00",
        "applied_at": "2026-08-21T13:00:00+00:00",
        "first_response_at": "2026-08-21T15:00:00+00:00",
        "closed_at": "2026-08-22T10:00:00+00:00",
        "response_time_hours": 2.0,
        "earned_compensation": 5000.0,
        "supporting_evidence_ids": [],
        "notes": "Great client",
        "created_at": "2026-08-21T12:00:00+00:00",
        "updated_at": "2026-08-22T10:00:00+00:00",
    }

    entity = repository._row_to_entity(row)
    assert entity.id == out_id
    assert entity.current_status == OutcomeLifecycleStatus.WON
    assert entity.decision_snapshot.opportunity_score == 95.0
    assert entity.decision_snapshot.work_arrangement == WorkArrangement.CONTRACT
    assert entity.response_time_hours == 2.0
    assert entity.earned_compensation == 5000.0


# --- Repository CRUD Tests ---

def test_save_outcome_success(repository, mock_supabase):
    outcome = create_sample_outcome_entity()
    payload = repository._entity_to_payload(outcome)

    table_mock = MagicMock()
    mock_supabase.table.return_value = table_mock
    table_mock.insert.return_value.execute.return_value.data = [payload]

    saved = repository.save_outcome(outcome)
    assert saved.id == outcome.id
    mock_supabase.table.assert_called_with("opportunity_outcomes")


def test_update_outcome_success(repository, mock_supabase):
    outcome = create_sample_outcome_entity()
    payload = repository._entity_to_payload(outcome)

    table_mock = MagicMock()
    mock_supabase.table.return_value = table_mock
    table_mock.update.return_value.eq.return_value.execute.return_value.data = [payload]

    updated = repository.update_outcome(outcome)
    assert updated.id == outcome.id


def test_get_outcome_by_id(repository, mock_supabase):
    outcome = create_sample_outcome_entity()
    payload = repository._entity_to_payload(outcome)

    table_mock = MagicMock()
    mock_supabase.table.return_value = table_mock
    table_mock.select.return_value.eq.return_value.execute.return_value.data = [payload]

    res = repository.get_outcome_by_id(outcome.id)
    assert res is not None
    assert res.id == outcome.id


def test_get_outcome_by_opportunity_id(repository, mock_supabase):
    outcome = create_sample_outcome_entity()
    payload = repository._entity_to_payload(outcome)

    table_mock = MagicMock()
    mock_supabase.table.return_value = table_mock
    table_mock.select.return_value.eq.return_value.execute.return_value.data = [payload]

    res = repository.get_outcome_by_opportunity_id(outcome.opportunity_id)
    assert res is not None
    assert res.opportunity_id == outcome.opportunity_id


def test_list_outcomes(repository, mock_supabase):
    outcome1 = create_sample_outcome_entity()
    outcome2 = create_sample_outcome_entity()

    table_mock = MagicMock()
    mock_supabase.table.return_value = table_mock
    table_mock.select.return_value.order.return_value.execute.return_value.data = [
        repository._entity_to_payload(outcome1),
        repository._entity_to_payload(outcome2),
    ]

    res = repository.list_outcomes()
    assert len(res) == 2


# --- Event Recording Tests ---

def test_record_and_get_events(repository, mock_supabase):
    opp_id = uuid4()
    doc_id = uuid4()
    event = OutcomeEvent(
        opportunity_id=opp_id,
        source_document_id=doc_id,
        event_type=OutcomeEventType.APPLIED,
        reason="Applied via direct email",
    )
    event_payload = repository._event_to_payload(event)

    table_mock = MagicMock()
    mock_supabase.table.return_value = table_mock
    table_mock.insert.return_value.execute.return_value.data = [event_payload]

    saved_event = repository.record_event(event)
    assert saved_event.event_type == OutcomeEventType.APPLIED

    table_mock.select.return_value.eq.return_value.order.return_value.execute.return_value.data = [event_payload]
    events = repository.get_events_for_opportunity(opp_id)
    assert len(events) == 1
    assert events[0].event_type == OutcomeEventType.APPLIED


def test_repository_error_wrapped(repository, mock_supabase):
    table_mock = MagicMock()
    mock_supabase.table.return_value = table_mock
    table_mock.insert.return_value.execute.side_effect = RuntimeError("DB connection lost")

    with pytest.raises(RepositoryError, match="Database error while saving OpportunityOutcome"):
        repository.save_outcome(create_sample_outcome_entity())
