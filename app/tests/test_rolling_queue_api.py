from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.domain.opportunity import Opportunity, PipelineStatus
from app.domain.opportunity_recommendation import Recommendation
from app.domain.opportunity_score import PriorityTier
from app.main import app, get_opportunity_repository
from app.repositories.opportunity_repository import OpportunityRepository


class FakeOpportunityRepository(OpportunityRepository):
    """
    In-memory fake OpportunityRepository for testing GET /api/v1/queue.
    """

    def __init__(self, opportunities: list[Opportunity] | None = None) -> None:
        self._opportunities = list(opportunities) if opportunities is not None else []

    def get_daily_opportunities(self, status: PipelineStatus | None = None) -> list[Opportunity]:
        if status is not None:
            return [o for o in self._opportunities if o.status == status]
        return list(self._opportunities)

    def get_active_opportunities(self) -> list[Opportunity]:
        return list(self._opportunities)

    def count_opportunities(self) -> int:
        return len(self._opportunities)

    def get_by_id(self, opportunity_id) -> Opportunity | None:
        for opp in self._opportunities:
            if opp.id == opportunity_id:
                return opp
        return None

    def update_queue_state(self, opportunity_id, queue_position, selected_at, status=None):
        return None

    def save(self, opportunity: Opportunity) -> Opportunity:
        self._opportunities.append(opportunity)
        return opportunity


def create_test_opportunity(
    score: float,
    priority: PriorityTier = PriorityTier.MEDIUM,
    status: PipelineStatus = PipelineStatus.EVALUATED,
    days_ago: int = 0,
) -> Opportunity:
    return Opportunity(
        id=uuid4(),
        source_document_id=uuid4(),
        recommendation=Recommendation.APPLY,
        opportunity_score=score,
        priority=priority,
        status=status,
        recommendation_confidence=0.9,
        evaluated_at=datetime.now(timezone.utc),
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )


@pytest.fixture
def client_with_fake_repo():
    def _create_client(opportunities: list[Opportunity]):
        fake_repo = FakeOpportunityRepository(opportunities)
        app.dependency_overrides[get_opportunity_repository] = lambda: fake_repo
        client = TestClient(app)
        return client

    yield _create_client
    app.dependency_overrides.clear()


def test_get_live_queue_empty(client_with_fake_repo):
    client = client_with_fake_repo([])
    response = client.get("/api/v1/queue")
    assert response.status_code == 200
    data = response.json()
    assert data["total_count"] == 0
    assert data["capacity"] == 25
    assert data["queue"] == []
    assert "evaluated_at" in data


def test_get_live_queue_under_capacity(client_with_fake_repo):
    opps = [
        create_test_opportunity(score=85.0, priority=PriorityTier.HIGH),
        create_test_opportunity(score=70.0, priority=PriorityTier.MEDIUM),
        create_test_opportunity(score=95.0, priority=PriorityTier.HIGH),
    ]
    client = client_with_fake_repo(opps)
    response = client.get("/api/v1/queue")
    assert response.status_code == 200
    data = response.json()
    assert data["total_count"] == 3
    assert data["capacity"] == 25
    assert len(data["queue"]) == 3

    # Check descending order and contiguous queue positions
    assert data["queue"][0]["opportunity_score"] == 95.0
    assert data["queue"][0]["queue_position"] == 1
    assert data["queue"][1]["opportunity_score"] == 85.0
    assert data["queue"][1]["queue_position"] == 2
    assert data["queue"][2]["opportunity_score"] == 70.0
    assert data["queue"][2]["queue_position"] == 3


def test_get_live_queue_caps_at_25_and_filters_low_scores(client_with_fake_repo):
    # 30 opportunities with scores 90..61 (all >= 55.0)
    high_opps = [
        create_test_opportunity(score=float(60 + i), priority=PriorityTier.HIGH)
        for i in range(30)
    ]
    # 5 low score opportunities (< 55.0)
    low_opps = [
        create_test_opportunity(score=40.0, priority=PriorityTier.LOW)
        for _ in range(5)
    ]
    # 2 terminal status opportunities (ineligible)
    terminal_opps = [
        create_test_opportunity(score=99.0, status=PipelineStatus.APPLIED),
        create_test_opportunity(score=98.0, status=PipelineStatus.REJECTED),
    ]

    all_opps = high_opps + low_opps + terminal_opps
    client = client_with_fake_repo(all_opps)

    response = client.get("/api/v1/queue")
    assert response.status_code == 200
    data = response.json()

    assert data["total_count"] == 25
    assert data["capacity"] == 25
    assert len(data["queue"]) == 25

    # Highest score should be 89.0 (from 60 + 29)
    assert data["queue"][0]["opportunity_score"] == 89.0
    assert data["queue"][0]["queue_position"] == 1
    # Lowest score in top 25 should be 65.0
    assert data["queue"][-1]["opportunity_score"] == 65.0
    assert data["queue"][-1]["queue_position"] == 25

    # Check all queue positions are sequential 1..25
    positions = [item["queue_position"] for item in data["queue"]]
    assert positions == list(range(1, 26))


def test_get_live_queue_schema_fields(client_with_fake_repo):
    opp = create_test_opportunity(score=88.5, priority=PriorityTier.HIGH)
    client = client_with_fake_repo([opp])

    response = client.get("/api/v1/queue")
    assert response.status_code == 200
    data = response.json()
    item = data["queue"][0]

    assert str(opp.id) == item["id"]
    assert str(opp.source_document_id) == item["source_document_id"]
    assert item["status"] == PipelineStatus.QUEUED.value
    assert item["recommendation"] == Recommendation.APPLY.value
    assert item["opportunity_score"] == 88.5
    assert item["priority"] == PriorityTier.HIGH.value
    assert item["queue_position"] == 1
    assert "created_at" in item
    assert "updated_at" in item
