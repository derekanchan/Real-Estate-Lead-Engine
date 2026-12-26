from dataclasses import FrozenInstanceError
from datetime import datetime, timezone
from unittest.mock import MagicMock
from uuid import uuid4

import pytest

from app.domain.opportunity import Opportunity, PipelineStatus
from app.domain.opportunity_recommendation import Recommendation
from app.domain.opportunity_score import PriorityTier
from app.repositories.exceptions import RepositoryError
from app.repositories.opportunity_repository import OpportunityRepository


@pytest.fixture
def mock_supabase_client():
    return MagicMock()


@pytest.fixture
def repository(mock_supabase_client):
    return OpportunityRepository(client=mock_supabase_client)


def create_sample_opportunity(
    opp_id=None,
    source_doc_id=None,
    status=PipelineStatus.EVALUATED,
    recommendation=Recommendation.APPLY,
    score=88.5,
    priority=PriorityTier.HIGH,
    confidence=0.95,
    queue_pos=None,
    selected_at=None,
):
    return Opportunity(
        id=opp_id or uuid4(),
        source_document_id=source_doc_id or uuid4(),
        status=status,
        recommendation=recommendation,
        opportunity_score=score,
        priority=priority,
        recommendation_confidence=confidence,
        evaluated_at=datetime(2026, 8, 20, 12, 0, 0, tzinfo=timezone.utc),
        selected_at=selected_at,
        queue_position=queue_pos,
        created_at=datetime(2026, 8, 20, 12, 0, 0, tzinfo=timezone.utc),
        updated_at=datetime(2026, 8, 20, 12, 0, 0, tzinfo=timezone.utc),
    )


# --- Domain Model Tests ---

def test_opportunity_immutability():
    opp = create_sample_opportunity()
    with pytest.raises(FrozenInstanceError):
        opp.opportunity_score = 99.0  # type: ignore

    with pytest.raises(FrozenInstanceError):
        opp.status = PipelineStatus.QUEUED  # type: ignore


def test_opportunity_validation():
    with pytest.raises(ValueError, match="opportunity_score must be between 0.0 and 100.0"):
        Opportunity(
            source_document_id=uuid4(),
            recommendation=Recommendation.APPLY,
            opportunity_score=150.0,
            priority=PriorityTier.HIGH,
        )

    with pytest.raises(ValueError, match="recommendation_confidence must be between 0.0 and 1.0"):
        Opportunity(
            source_document_id=uuid4(),
            recommendation=Recommendation.APPLY,
            opportunity_score=85.0,
            priority=PriorityTier.HIGH,
            recommendation_confidence=1.5,
        )

    with pytest.raises(ValueError, match="queue_position must be positive when set"):
        Opportunity(
            source_document_id=uuid4(),
            recommendation=Recommendation.APPLY,
            opportunity_score=85.0,
            priority=PriorityTier.HIGH,
            queue_position=0,
        )


# --- Serialization & Mapping Tests ---

def test_entity_to_payload_mapping(repository):
    opp_id = uuid4()
    doc_id = uuid4()
    sel_at = datetime(2026, 8, 20, 14, 0, 0, tzinfo=timezone.utc)
    opp = create_sample_opportunity(
        opp_id=opp_id,
        source_doc_id=doc_id,
        status=PipelineStatus.QUEUED,
        recommendation=Recommendation.APPLY,
        score=92.5,
        priority=PriorityTier.HIGH,
        confidence=0.88,
        queue_pos=1,
        selected_at=sel_at,
    )

    payload = repository._entity_to_payload(opp)

    assert payload["id"] == str(opp_id)
    assert payload["source_document_id"] == str(doc_id)
    assert payload["status"] == "queued"
    assert payload["recommendation"] == "apply"
    assert payload["opportunity_score"] == 92.5
    assert payload["priority"] == "high"
    assert payload["recommendation_confidence"] == 0.88
    assert payload["queue_position"] == 1
    assert payload["selected_at"] == sel_at.isoformat()


def test_row_to_entity_mapping(repository):
    opp_id = uuid4()
    doc_id = uuid4()
    row = {
        "id": str(opp_id),
        "source_document_id": str(doc_id),
        "status": "reviewed",
        "recommendation": "review",
        "opportunity_score": 74.0,
        "priority": "medium",
        "recommendation_confidence": 0.72,
        "evaluated_at": "2026-08-20T12:00:00+00:00",
        "selected_at": None,
        "queue_position": None,
        "created_at": "2026-08-20T12:00:00+00:00",
        "updated_at": "2026-08-20T12:00:00+00:00",
    }

    entity = repository._row_to_entity(row)

    assert entity.id == opp_id
    assert entity.source_document_id == doc_id
    assert entity.status == PipelineStatus.REVIEWED
    assert entity.recommendation == Recommendation.REVIEW
    assert entity.opportunity_score == 74.0
    assert entity.priority == PriorityTier.MEDIUM
    assert entity.recommendation_confidence == 0.72
    assert entity.queue_position is None


# --- Repository CRUD & Query Tests ---

def test_save_opportunity_success(repository, mock_supabase_client):
    opp = create_sample_opportunity()
    payload = repository._entity_to_payload(opp)

    table_mock = MagicMock()
    mock_supabase_client.table.return_value = table_mock
    table_mock.insert.return_value.execute.return_value.data = [payload]

    saved = repository.save(opp)

    assert saved.id == opp.id
    assert saved.source_document_id == opp.source_document_id
    assert saved.opportunity_score == opp.opportunity_score
    mock_supabase_client.table.assert_called_with("opportunities")


def test_get_by_id_found(repository, mock_supabase_client):
    opp = create_sample_opportunity()
    payload = repository._entity_to_payload(opp)

    table_mock = MagicMock()
    mock_supabase_client.table.return_value = table_mock
    table_mock.select.return_value.eq.return_value.execute.return_value.data = [payload]

    result = repository.get_by_id(opp.id)

    assert result is not None
    assert result.id == opp.id
    assert result.recommendation == opp.recommendation


def test_get_by_id_not_found(repository, mock_supabase_client):
    table_mock = MagicMock()
    mock_supabase_client.table.return_value = table_mock
    table_mock.select.return_value.eq.return_value.execute.return_value.data = []

    result = repository.get_by_id(uuid4())

    assert result is None


def test_get_by_source_document_id(repository, mock_supabase_client):
    doc_id = uuid4()
    opp1 = create_sample_opportunity(source_doc_id=doc_id)
    opp2 = create_sample_opportunity(source_doc_id=doc_id)

    table_mock = MagicMock()
    mock_supabase_client.table.return_value = table_mock
    table_mock.select.return_value.eq.return_value.execute.return_value.data = [
        repository._entity_to_payload(opp1),
        repository._entity_to_payload(opp2),
    ]

    results = repository.get_by_source_document_id(doc_id)

    assert len(results) == 2
    assert results[0].source_document_id == doc_id
    assert results[1].source_document_id == doc_id


# --- Pipeline State & Queue Updates ---

def test_update_pipeline_status(repository, mock_supabase_client):
    opp = create_sample_opportunity(status=PipelineStatus.EVALUATED)
    updated_payload = repository._entity_to_payload(opp)
    updated_payload["status"] = "applied"

    table_mock = MagicMock()
    mock_supabase_client.table.return_value = table_mock
    table_mock.update.return_value.eq.return_value.execute.return_value.data = [updated_payload]

    updated = repository.update_pipeline_status(opp.id, PipelineStatus.APPLIED)

    assert updated is not None
    assert updated.status == PipelineStatus.APPLIED
    assert updated.opportunity_score == opp.opportunity_score


def test_update_queue_state(repository, mock_supabase_client):
    opp = create_sample_opportunity()
    sel_at = datetime(2026, 8, 20, 15, 30, 0, tzinfo=timezone.utc)
    updated_payload = repository._entity_to_payload(opp)
    updated_payload["queue_position"] = 2
    updated_payload["selected_at"] = sel_at.isoformat()
    updated_payload["status"] = "queued"

    table_mock = MagicMock()
    mock_supabase_client.table.return_value = table_mock
    table_mock.update.return_value.eq.return_value.execute.return_value.data = [updated_payload]

    updated = repository.update_queue_state(opp.id, queue_position=2, selected_at=sel_at)

    assert updated is not None
    assert updated.queue_position == 2
    assert updated.status == PipelineStatus.QUEUED


# --- Error Handling Tests ---

def test_save_empty_response_raises_repository_error(repository, mock_supabase_client):
    opp = create_sample_opportunity()
    table_mock = MagicMock()
    mock_supabase_client.table.return_value = table_mock
    table_mock.insert.return_value.execute.return_value.data = []

    with pytest.raises(RepositoryError, match="Failed to save Opportunity"):
        repository.save(opp)


def test_save_database_exception_wrapped(repository, mock_supabase_client):
    opp = create_sample_opportunity()
    table_mock = MagicMock()
    mock_supabase_client.table.return_value = table_mock
    table_mock.insert.return_value.execute.side_effect = RuntimeError("Connection timeout")

    with pytest.raises(RepositoryError, match="Database error while saving Opportunity"):
        repository.save(opp)
