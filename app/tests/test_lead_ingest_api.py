from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from app.domain.raw_document import SourceType
from app.main import (
    app,
    get_opportunity_repository,
    get_persistence_service,
)
from app.services.document_persistence_service import PersistedDocument


@pytest.fixture
def lead_ingest_client():
    mock_doc_service = MagicMock()
    mock_opp_repo = MagicMock()

    def fake_persist(document, evidence):
        return PersistedDocument(document=document, evidence=list(evidence), is_duplicate=False)

    def fake_save(opportunity):
        return opportunity

    mock_doc_service.persist_document_with_evidence.side_effect = fake_persist
    mock_opp_repo.get_by_source_document_id.return_value = []
    mock_opp_repo.save.side_effect = fake_save

    app.dependency_overrides[get_persistence_service] = lambda: mock_doc_service
    app.dependency_overrides[get_opportunity_repository] = lambda: mock_opp_repo

    try:
        yield TestClient(app), mock_doc_service, mock_opp_repo
    finally:
        app.dependency_overrides.clear()


def test_ingest_real_estate_lead_india_success(lead_ingest_client) -> None:
    client, mock_doc_service, mock_opp_repo = lead_ingest_client

    response = client.post(
        "/api/v1/leads/ingest",
        json={
            "source": "n8n",
            "source_url": "https://example.com/listings/n8n-cre-mumbai-1",
            "raw_content": (
                "Commercial Real Estate Broker — Mumbai / Thane Corridor. "
                "Seeking a seasoned property advisor to source off-market residential "
                "and mixed-use development plots in Mira Road East, Ghodbunder Road, and Thane West. "
                "Requirements: 5+ years of MahaRERA compliance experience, direct developer "
                "relationships, deal structuring from LOI to registration, and proficiency in "
                "CRM pipeline tracking. Compensation: retainer plus 2% brokerage on closed transactions."
            ),
        },
    )

    assert response.status_code == 200
    body = response.json()

    assert body["document_id"]
    assert body["opportunity_id"]
    assert body["job_title"] == "Commercial Real Estate Broker"
    assert "Mumbai / Thane Corridor" in body["location"]
    assert "Thane West" in body["location"]
    assert body["evidence_count"] == 20
    assert body["stage_a_score"] > 70.0
    assert body["stage_a_priority"] in ("high", "medium")
    assert body["recommendation"] in ("apply", "review")
    assert body["status"] == "evaluated"

    # External 'n8n' source maps cleanly to DB-safe SourceType.MANUAL
    persisted_arg = mock_doc_service.persist_document_with_evidence.call_args.kwargs["document"]
    assert persisted_arg.source == SourceType.MANUAL
    mock_opp_repo.save.assert_called_once()


def test_ingest_real_estate_lead_us_success(lead_ingest_client) -> None:
    client, _mock_doc_service, _mock_opp_repo = lead_ingest_client

    response = client.post(
        "/api/v1/leads/ingest",
        json={
            "source_url": "https://example.com/listings/n8n-cre-austin-1",
            "raw_content": (
                "Commercial Real Estate Broker — Austin / Dallas Corridor. "
                "Seeking a seasoned property advisor to source off-market multifamily "
                "and mixed-use development plots in Downtown Austin and Dallas-Fort Worth. "
                "Requirements: 5+ years of building permit and zoning experience, direct developer "
                "relationships, deal structuring from LOI to escrow, and CRM pipeline tracking. "
                "Compensation: retainer plus 3% commission on closed transactions."
            ),
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["job_title"] == "Commercial Real Estate Broker"
    assert "Austin" in body["location"]
    assert body["evidence_count"] >= 15
    assert body["stage_a_score"] >= 75.0
    assert body["stage_a_priority"] == "high"
    assert body["recommendation"] == "apply"


def test_ingest_real_estate_lead_rejects_empty_content(lead_ingest_client) -> None:
    client, _mock_doc_service, _mock_opp_repo = lead_ingest_client

    response = client.post(
        "/api/v1/leads/ingest",
        json={"source": "n8n", "raw_content": "   "},
    )
    assert response.status_code == 422
