from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4
import pytest
from fastapi.testclient import TestClient

from app.domain.opportunity import Opportunity, PipelineStatus
from app.domain.opportunity_recommendation import Recommendation
from app.domain.opportunity_score import PriorityTier
from app.main import app, get_opportunity_repository
from app.worker import ControlledQueueTelemetry, run_controlled_queue_cycle
from app.tests.test_rolling_queue_coordinator_integration import InMemoryMockOpportunityRepository


def _make_candidate(
    score: float = 85.0,
    rec: Recommendation = Recommendation.APPLY,
) -> Opportunity:
    return Opportunity(
        id=uuid4(),
        source_document_id=uuid4(),
        opportunity_score=score,
        recommendation=rec,
        priority=PriorityTier.HIGH,
        status=PipelineStatus.EVALUATED,
        recommendation_confidence=1.0,
        evaluated_at=datetime.now(timezone.utc),
    )


def test_controlled_queue_cycle_synthetic_harness_success() -> None:
    # 9 synthetic candidates (3 per source)
    synthetic_sources = {
        "greenhouse_cloudflare": [
            _make_candidate(95.0, Recommendation.APPLY),
            _make_candidate(90.0, Recommendation.REVIEW),
            _make_candidate(85.0, Recommendation.REVIEW),
        ],
        "lever_leverdemo": [
            _make_candidate(92.0, Recommendation.APPLY),
            _make_candidate(88.0, Recommendation.REVIEW),
            _make_candidate(80.0, Recommendation.REVIEW),
        ],
        "ashby_linear": [
            _make_candidate(94.0, Recommendation.APPLY),
            _make_candidate(89.0, Recommendation.REVIEW),
            _make_candidate(84.0, Recommendation.REVIEW),
        ],
    }

    mock_repo = InMemoryMockOpportunityRepository()
    telemetry: ControlledQueueTelemetry = run_controlled_queue_cycle(
        dry_run=True,
        max_per_source=3,
        max_global=9,
        synthetic_candidates_by_source=synthetic_sources,
        opportunity_repo=mock_repo,
    )

    assert telemetry.execution_mode == "DRY-RUN"
    assert telemetry.production_acquisition == "DISABLED"
    assert telemetry.supabase_writes == "DISABLED"
    assert telemetry.candidates_processed == 9
    assert telemetry.candidates_persisted == 0
    assert telemetry.persistence_calls == 0
    assert telemetry.supabase_insert == 0
    assert telemetry.max_per_source == 3
    assert telemetry.max_global == 9
    assert telemetry.ceiling_violations == 0
    assert telemetry.result == "PASS"

    # Verify persistence firewall: zero database writes occurred
    assert mock_repo.save_call_count == 0
    assert mock_repo.update_call_count == 0
    assert mock_repo.deleted_count == 0


def test_controlled_queue_cycle_ceiling_enforcement() -> None:
    # 4 candidates from greenhouse (violates MAX_PER_SOURCE=3)
    violating_sources = {
        "greenhouse_cloudflare": [_make_candidate() for _ in range(4)],
    }
    mock_repo = InMemoryMockOpportunityRepository()

    with pytest.raises(ValueError, match="Safety ceiling violation"):
        run_controlled_queue_cycle(
            dry_run=True,
            max_per_source=3,
            max_global=9,
            synthetic_candidates_by_source=violating_sources,
            opportunity_repo=mock_repo,
        )


def test_main_app_dry_run_endpoint() -> None:
    mock_repo = InMemoryMockOpportunityRepository()
    app.dependency_overrides[get_opportunity_repository] = lambda: mock_repo
    try:
        client = TestClient(app)
        response = client.post("/api/v1/queue/dry-run")
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 200
    data = response.json()
    assert data["execution_mode"] == "DRY-RUN"
    assert data["production_acquisition"] == "DISABLED"
    assert data["supabase_writes"] == "DISABLED"
    assert data["candidates_persisted"] == 0
    assert data["result"] == "PASS"


def test_module_imports_do_not_trigger_acquisition() -> None:
    import app.worker as w
    import app.main as m
    assert hasattr(w, "run_controlled_queue_cycle")
    assert hasattr(m, "app")
