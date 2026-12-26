from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock
from uuid import uuid4

from fastapi import status
from fastapi.testclient import TestClient
import pytest

from app.domain.application_scope import WorkArrangement
from app.domain.opportunity import Opportunity, PipelineStatus
from app.domain.opportunity_outcome import (
    OpportunityOutcome,
    OutcomeDecisionSnapshot,
    OutcomeLifecycleStatus,
)
from app.domain.opportunity_recommendation import Recommendation
from app.domain.opportunity_score import PriorityTier
from app.domain.raw_document import SourceType
from app.main import (
    app,
    get_adaptive_prioritizer,
    get_opportunity_outcome_repository,
    get_opportunity_persistence_service,
)
from app.repositories.exceptions import RepositoryError
from app.repositories.opportunity_outcome_repository import OpportunityOutcomeRepository
from app.services.adaptive_opportunity_prioritizer import AdaptiveOpportunityPrioritizer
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
def client(mock_outcome_repo, mock_opp_service):
    app.dependency_overrides[get_opportunity_outcome_repository] = lambda: mock_outcome_repo
    app.dependency_overrides[get_opportunity_persistence_service] = lambda: mock_opp_service
    app.dependency_overrides[get_adaptive_prioritizer] = lambda: AdaptiveOpportunityPrioritizer()
    yield TestClient(app)
    app.dependency_overrides.clear()


def make_sample_opportunity_detail(opp_id, doc_id, score=85.0, evaluated_at=None):
    if evaluated_at is None:
        evaluated_at = datetime.now(timezone.utc)
    opp = Opportunity(
        id=opp_id,
        source_document_id=doc_id,
        status=PipelineStatus.QUEUED,
        recommendation=Recommendation.APPLY,
        opportunity_score=score,
        priority=PriorityTier.HIGH,
        recommendation_confidence=0.9,
        evaluated_at=evaluated_at,
        selected_at=evaluated_at,
        queue_position=1,
    )
    return OpportunityDetail(
        opportunity=opp,
        job_title="Senior Python Engineer",
        company="Acme Corp",
        supporting_evidence_ids=(uuid4(),),
    )


def test_get_adaptive_intelligence_not_found(client, mock_opp_service):
    mock_opp_service.get_opportunity_by_id.return_value = None
    opp_id = uuid4()

    response = client.get(f"/opportunities/{opp_id}/adaptive-intelligence")
    assert response.status_code == status.HTTP_404_NOT_FOUND
    assert f"Opportunity '{opp_id}' not found" in response.json()["detail"]


def test_get_adaptive_intelligence_insufficient_history(client, mock_opp_service, mock_outcome_repo):
    opp_id = uuid4()
    doc_id = uuid4()
    mock_opp_service.get_opportunity_by_id.return_value = make_sample_opportunity_detail(opp_id, doc_id, score=80.0)
    mock_outcome_repo.list_outcomes.return_value = []  # No outcomes

    response = client.get(f"/opportunities/{opp_id}/adaptive-intelligence")
    assert response.status_code == status.HTTP_200_OK

    data = response.json()
    assert data["opportunity_id"] == str(opp_id)
    assert data["document_id"] == str(doc_id)
    assert data["base_score"] == 80.0
    assert data["historical_adjustment"] == 0.0
    assert data["adaptive_score"] == 80.0
    assert not data["is_adjustment_applied"]
    assert data["reliability"] == "insufficient_data"


def test_get_adaptive_intelligence_temporal_integrity(client, mock_opp_service, mock_outcome_repo):
    opp_id = uuid4()
    doc_id = uuid4()
    evaluation_time = datetime(2026, 8, 15, 12, 0, 0, tzinfo=timezone.utc)
    mock_opp_service.get_opportunity_by_id.return_value = make_sample_opportunity_detail(
        opp_id, doc_id, score=80.0, evaluated_at=evaluation_time
    )

    # 1. Past outcome (eligible)
    past_snap = OutcomeDecisionSnapshot(
        recommendation=Recommendation.APPLY,
        opportunity_score=85.0,
        priority=PriorityTier.HIGH,
        work_arrangement=WorkArrangement.CONTRACT,
        captured_at=datetime(2026, 8, 10, tzinfo=timezone.utc),
    )
    past_outcome = OpportunityOutcome(
        opportunity_id=uuid4(),
        source_document_id=uuid4(),
        decision_snapshot=past_snap,
        current_status=OutcomeLifecycleStatus.WON,
        selected_at=datetime(2026, 8, 10, tzinfo=timezone.utc),
    )

    # 2. Future outcome (MUST BE EXCLUDED)
    future_snap = OutcomeDecisionSnapshot(
        recommendation=Recommendation.APPLY,
        opportunity_score=85.0,
        priority=PriorityTier.HIGH,
        work_arrangement=WorkArrangement.CONTRACT,
        captured_at=datetime(2026, 8, 20, tzinfo=timezone.utc),
    )
    future_outcome = OpportunityOutcome(
        opportunity_id=uuid4(),
        source_document_id=uuid4(),
        decision_snapshot=future_snap,
        current_status=OutcomeLifecycleStatus.WON,
        selected_at=datetime(2026, 8, 20, tzinfo=timezone.utc),
    )

    mock_outcome_repo.list_outcomes.return_value = [past_outcome, future_outcome]

    response = client.get(f"/opportunities/{opp_id}/adaptive-intelligence")
    assert response.status_code == status.HTTP_200_OK

    data = response.json()
    assert data["base_score"] == 80.0
    # Because only 1 past outcome exists, sample size is 1 (< 5 -> insufficient data)
    assert data["reliability"] == "insufficient_data"


def test_get_adaptive_intelligence_database_error(client, mock_opp_service):
    mock_opp_service.get_opportunity_by_id.side_effect = RepositoryError("DB connection failed")
    opp_id = uuid4()

    response = client.get(f"/opportunities/{opp_id}/adaptive-intelligence")
    assert response.status_code == status.HTTP_500_INTERNAL_SERVER_ERROR
    assert "Database error while retrieving opportunity" in response.json()["detail"]
