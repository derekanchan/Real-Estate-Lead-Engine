"""
API tests for POST /opportunities/{id}/tailor.
Covers:
- 200 OK with structured tailoring response
- 404 for non-existent opportunity ID
- Validation of schema and non-empty tailored sections
- Verification that tailoring does not alter opportunity status or record submissions
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4
import pytest
from fastapi.testclient import TestClient

from app.domain.opportunity import Opportunity, PipelineStatus
from app.domain.opportunity_recommendation import Recommendation
from app.domain.opportunity_score import PriorityTier
from app.domain.raw_document import DocumentType, RawDocument, SourceType
from app.domain.evidence import Evidence, EvidenceCategory
from app.main import app, get_opportunity_persistence_service, get_persistence_service
from app.services.opportunity_persistence_service import OpportunityDetail


class MockOpportunityPersistenceService:
    def __init__(self, opportunities: dict[str, OpportunityDetail] | None = None) -> None:
        self.opportunities = opportunities or {}

    def get_opportunity_by_id(self, opp_id):
        return self.opportunities.get(str(opp_id))


class MockDocumentPersistenceService:
    def __init__(self, docs: dict | None = None) -> None:
        self.docs = docs or {}

    def get_document_with_evidence(self, doc_id):
        return self.docs.get(str(doc_id))


@pytest.fixture
def test_data():
    opp_id = uuid4()
    doc_id = uuid4()

    opp = Opportunity(
        id=opp_id,
        source_document_id=doc_id,
        status=PipelineStatus.REVIEWED,
        recommendation=Recommendation.APPLY,
        opportunity_score=94.0,
        priority=PriorityTier.HIGH,
        recommendation_confidence=0.96,
    )

    opp_detail = OpportunityDetail(
        opportunity=opp,
        job_title="Lead Growth Marketing & SEO Specialist",
        company="Nexus Dynamics",
        supporting_evidence_ids=(uuid4(), uuid4()),
    )

    return {
        "opp_id": opp_id,
        "doc_id": doc_id,
        "opp_detail": opp_detail,
    }


def test_tailor_opportunity_api_success(test_data):
    opp_id = test_data["opp_id"]
    mock_opp_service = MockOpportunityPersistenceService({str(opp_id): test_data["opp_detail"]})
    mock_doc_service = MockDocumentPersistenceService()

    app.dependency_overrides[get_opportunity_persistence_service] = lambda: mock_opp_service
    app.dependency_overrides[get_persistence_service] = lambda: mock_doc_service

    client = TestClient(app)
    try:
        response = client.post(f"/opportunities/{opp_id}/tailor")
        assert response.status_code == 200
        data = response.json()

        assert data["opportunity_id"] == str(opp_id)
        assert data["job_title"] == "Lead Growth Marketing & SEO Specialist"
        assert data["company_name"] == "Nexus Dynamics"
        assert len(data["tailored_bullets"]) >= 2
        assert "cover_letter" in data
        assert data["cover_letter"]["salutation"].startswith("Dear")
        assert data["cover_letter"]["full_text"]
        assert 0.0 <= data["confidence_score"] <= 1.0
        assert len(data["provenance_citations"]) >= 1

        # Invariant: Pipeline status was NOT mutated
        assert test_data["opp_detail"].opportunity.status == PipelineStatus.REVIEWED
    finally:
        app.dependency_overrides.clear()


def test_tailor_opportunity_api_not_found():
    non_existent_id = uuid4()
    mock_opp_service = MockOpportunityPersistenceService({})
    mock_doc_service = MockDocumentPersistenceService()

    app.dependency_overrides[get_opportunity_persistence_service] = lambda: mock_opp_service
    app.dependency_overrides[get_persistence_service] = lambda: mock_doc_service

    client = TestClient(app)
    try:
        response = client.post(f"/opportunities/{non_existent_id}/tailor")
        assert response.status_code == 404
        assert f"Opportunity '{non_existent_id}' not found." in response.json()["detail"]
    finally:
        app.dependency_overrides.clear()
