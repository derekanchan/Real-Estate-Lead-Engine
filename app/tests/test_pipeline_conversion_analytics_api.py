"""
Tests for Pipeline Conversion Analytics API (GET /api/v1/analytics/overview).
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID, uuid4
import pytest
from fastapi.testclient import TestClient

from app.domain.application_scope import LocationType, WorkArrangement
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
    get_historical_outcome_service,
    get_opportunity_outcome_repository,
    get_opportunity_persistence_service,
)
from app.services.historical_outcome_service import HistoricalOutcomeService
from app.services.opportunity_persistence_service import OpportunityDetail


class InMemoryOpportunityOutcomeRepository:
    def __init__(self, outcomes: list[OpportunityOutcome] | None = None) -> None:
        self.outcomes = outcomes or []

    def list_outcomes(self, status: OutcomeLifecycleStatus | None = None) -> list[OpportunityOutcome]:
        if status is not None:
            return [o for o in self.outcomes if o.current_status == status]
        return list(self.outcomes)


class InMemoryOpportunityPersistenceService:
    def __init__(self, opp_details: list[OpportunityDetail] | None = None) -> None:
        self.details = opp_details or []
        self.count_calls = 0
        self.get_daily_calls = 0

    def get_daily_opportunities(self, status: PipelineStatus | None = None) -> list[OpportunityDetail]:
        self.get_daily_calls += 1
        return list(self.details)

    def count_opportunities(self) -> int:
        self.count_calls += 1
        return len(self.details)


@pytest.fixture
def analytics_client():
    outcome_repo = InMemoryOpportunityOutcomeRepository()
    opp_service = InMemoryOpportunityPersistenceService()
    hist_service = HistoricalOutcomeService()

    app.dependency_overrides[get_opportunity_outcome_repository] = lambda: outcome_repo
    app.dependency_overrides[get_opportunity_persistence_service] = lambda: opp_service
    app.dependency_overrides[get_historical_outcome_service] = lambda: hist_service

    client = TestClient(app)
    try:
        yield {
            "client": client,
            "outcome_repo": outcome_repo,
            "opp_service": opp_service,
            "hist_service": hist_service,
        }
    finally:
        app.dependency_overrides.clear()


def _make_outcome(
    status: OutcomeLifecycleStatus,
    score: float = 88.0,
    source: SourceType | str = SourceType.COMPANY_WEBSITE,
    arrangement: WorkArrangement = WorkArrangement.FULL_TIME,
) -> OpportunityOutcome:
    opp_id = uuid4()
    doc_id = uuid4()
    snap = OutcomeDecisionSnapshot(
        recommendation=Recommendation.APPLY,
        opportunity_score=score,
        priority=PriorityTier.HIGH if score >= 85 else PriorityTier.MEDIUM,
        work_arrangement=arrangement, location_type=LocationType.REMOTE,
        source=source,
        captured_at=datetime.now(timezone.utc),
    )
    now = datetime.now(timezone.utc)
    applied_time = now if status != OutcomeLifecycleStatus.SELECTED else None
    resp_time = (
        now
        if status in {
            OutcomeLifecycleStatus.RESPONSE_RECEIVED,
            OutcomeLifecycleStatus.INTERVIEW,
            OutcomeLifecycleStatus.OFFER,
            OutcomeLifecycleStatus.WON,
        }
        else None
    )

    return OpportunityOutcome(
        opportunity_id=opp_id,
        source_document_id=doc_id,
        decision_snapshot=snap,
        current_status=status,
        applied_at=applied_time,
        first_response_at=resp_time,
    )


def test_analytics_overview_empty_telemetry(analytics_client):
    """Test 1: Empty telemetry returns 200 with zero metrics and None rates."""
    client = analytics_client["client"]

    res = client.get("/api/v1/analytics/overview")
    assert res.status_code == 200
    data = res.json()

    assert data["total_opportunities"] == 0
    funnel = data["funnel"]
    assert funnel["total_opportunities"] == 0
    assert funnel["applications_submitted"] == 0
    assert funnel["responses_received"] == 0
    assert funnel["interviews_held"] == 0
    assert funnel["offers_received"] == 0
    assert funnel["wins_secured"] == 0
    assert funnel["response_rate"] is None
    assert funnel["interview_rate"] is None
    assert funnel["win_rate"] is None
    assert len(data["score_bands"]) == 0
    assert len(data["signals"]) >= 1


def test_analytics_overview_populated_funnel(analytics_client):
    """Test 2: Populated outcomes calculate exact conversion funnel metrics."""
    client = analytics_client["client"]
    repo = analytics_client["outcome_repo"]

    # 10 applications:
    # 2 applied (no response)
    # 3 responses
    # 3 interviews
    # 1 offer
    # 1 won
    repo.outcomes.extend([
        _make_outcome(OutcomeLifecycleStatus.APPLIED, score=92.0),
        _make_outcome(OutcomeLifecycleStatus.APPLIED, score=85.0),
        _make_outcome(OutcomeLifecycleStatus.RESPONSE_RECEIVED, score=88.0),
        _make_outcome(OutcomeLifecycleStatus.RESPONSE_RECEIVED, score=78.0),
        _make_outcome(OutcomeLifecycleStatus.RESPONSE_RECEIVED, score=91.0),
        _make_outcome(OutcomeLifecycleStatus.INTERVIEW, score=94.0),
        _make_outcome(OutcomeLifecycleStatus.INTERVIEW, score=89.0),
        _make_outcome(OutcomeLifecycleStatus.INTERVIEW, score=82.0),
        _make_outcome(OutcomeLifecycleStatus.OFFER, score=95.0),
        _make_outcome(OutcomeLifecycleStatus.WON, score=96.0),
    ])

    res = client.get("/api/v1/analytics/overview")
    assert res.status_code == 200
    data = res.json()

    assert data["total_opportunities"] == 10
    funnel = data["funnel"]
    assert funnel["applications_submitted"] == 10
    # Responses = 3 response_received + 3 interview + 1 offer + 1 won = 8
    assert funnel["responses_received"] == 8
    assert funnel["interviews_held"] == 5  # 3 interview + 1 offer + 1 won
    assert funnel["offers_received"] == 2  # 1 offer + 1 won
    assert funnel["wins_secured"] == 1

    assert funnel["response_rate"] == 0.8
    assert funnel["interview_rate"] == 0.5
    assert funnel["offer_rate"] == 0.2
    assert funnel["win_rate"] == 0.1


def test_analytics_overview_score_band_breakdown(analytics_client):
    """Test 3: Score band performance metrics are accurately bucketed."""
    client = analytics_client["client"]
    repo = analytics_client["outcome_repo"]

    repo.outcomes.extend([
        _make_outcome(OutcomeLifecycleStatus.WON, score=95.0),       # band 90-100
        _make_outcome(OutcomeLifecycleStatus.INTERVIEW, score=85.0), # band 80-89
        _make_outcome(OutcomeLifecycleStatus.APPLIED, score=75.0),   # band 70-79
    ])

    res = client.get("/api/v1/analytics/overview")
    assert res.status_code == 200
    data = res.json()

    score_bands = {sb["band_name"]: sb for sb in data["score_bands"]}
    assert score_bands["90-100"]["applications"] == 1
    assert score_bands["90-100"]["wins"] == 1
    assert score_bands["90-100"]["win_rate"] == 1.0

    assert score_bands["80-89"]["applications"] == 1
    assert score_bands["80-89"]["interviews"] == 1

    assert score_bands["70-79"]["applications"] == 1
    assert score_bands["70-79"]["responses"] == 0


def test_analytics_overview_sources_breakdown(analytics_client):
    """Test 4: Source performance correctly groups by ATS/channel."""
    client = analytics_client["client"]
    repo = analytics_client["outcome_repo"]

    repo.outcomes.extend([
        _make_outcome(OutcomeLifecycleStatus.WON, source=SourceType.COMPANY_WEBSITE),
        _make_outcome(OutcomeLifecycleStatus.INTERVIEW, source=SourceType.INDEED),
        _make_outcome(OutcomeLifecycleStatus.APPLIED, source=SourceType.LINKEDIN),
    ])

    res = client.get("/api/v1/analytics/overview")
    assert res.status_code == 200
    data = res.json()

    sources = {s["dimension_value"]: s for s in data["sources"]}
    assert "company_website" in sources
    assert sources["company_website"]["applications"] == 1
    assert sources["company_website"]["wins"] == 1

    assert "indeed" in sources
    assert sources["indeed"]["applications"] == 1
    assert sources["indeed"]["interviews"] == 1


def test_analytics_overview_zero_denominator_robustness(analytics_client):
    """Test 5: Edge case zero denominators do not raise division errors."""
    client = analytics_client["client"]
    repo = analytics_client["outcome_repo"]

    # Only selected/reviewed, 0 applied
    repo.outcomes.append(_make_outcome(OutcomeLifecycleStatus.SELECTED))

    res = client.get("/api/v1/analytics/overview")
    assert res.status_code == 200
    data = res.json()

    funnel = data["funnel"]
    assert funnel["applications_submitted"] == 0
    assert funnel["response_rate"] is None
    assert funnel["interview_rate"] is None
    assert funnel["win_rate"] is None


def test_analytics_overview_uses_lightweight_count_without_n_plus_one(analytics_client):
    """Test 6: Total opportunities count uses lightweight count_opportunities without evidence queries."""
    client = analytics_client["client"]
    opp_service = analytics_client["opp_service"]

    # Populate 5 mock details
    opp_service.details = [
        OpportunityDetail(
            opportunity=Opportunity(
                id=uuid4(),
                source_document_id=uuid4(),
                recommendation=Recommendation.APPLY,
                opportunity_score=85.0,
                priority=PriorityTier.HIGH,
                status=PipelineStatus.QUEUED,
                recommendation_confidence=0.9,
                evaluated_at=datetime.now(timezone.utc),
            )
        )
        for _ in range(5)
    ]

    res = client.get("/api/v1/analytics/overview")
    assert res.status_code == 200
    data = res.json()

    assert data["total_opportunities"] == 5
    assert data["funnel"]["total_opportunities"] == 5
    assert opp_service.count_calls == 1
    assert opp_service.get_daily_calls == 0  # Zero N+1 daily lookups!


def test_analytics_overview_repository_error_propagation(analytics_client):
    """Test 7: Repository exceptions produce standard HTTP 500 error response."""
    client = analytics_client["client"]
    outcome_repo = analytics_client["outcome_repo"]

    def blow_up(*args, **kwargs):
        raise RuntimeError("Simulated database connection failure")

    outcome_repo.list_outcomes = blow_up

    res = client.get("/api/v1/analytics/overview")
    assert res.status_code == 500
    assert "Failed to generate analytics overview" in res.json()["detail"]
