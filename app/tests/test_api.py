from datetime import datetime, timezone
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.domain.application_submission import ApplicationSubmissionResult
from app.domain.evidence import Evidence, EvidenceCategory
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
from app.domain.raw_document import DocumentType, RawDocument, SourceType
from app.main import (
    app,
    get_opportunity_persistence_service,
    get_persistence_service,
)
from app.repositories.exceptions import RepositoryError
from app.services.document_persistence_service import PersistedDocument
from app.services.opportunity_persistence_service import OpportunityDetail

client = TestClient(app)


@pytest.fixture(autouse=True)
def default_mock_services():
    """Ensure all API tests default to mocked persistence services."""
    mock_doc_service = MagicMock()
    mock_opp_service = MagicMock()

    def fake_persist(document, evidence):
        return PersistedDocument(document=document, evidence=list(evidence))

    mock_doc_service.persist_document_with_evidence.side_effect = fake_persist

    app.dependency_overrides[get_persistence_service] = lambda: mock_doc_service
    app.dependency_overrides[get_opportunity_persistence_service] = lambda: mock_opp_service

    yield {
        "doc_service": mock_doc_service,
        "opp_service": mock_opp_service,
    }
    app.dependency_overrides.clear()


def test_health_check():
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


# --- Document & Evidence Extraction Endpoints ---

def test_extract_job_evidence(default_mock_services):
    mock_doc_service = default_mock_services["doc_service"]
    response = client.post(
        "/jobs/extract-evidence",
        json={
            "source": "manual",
            "raw_content": (
                "Position: Workflow Automation Specialist\n\n"
                "We need someone with Python, n8n and FastAPI.\n\n"
                "This is a fully remote position."
            ),
            "source_url": "https://example.com/job/1",
        },
    )

    assert response.status_code == 200

    data = response.json()

    assert "document" in data
    assert "evidence" in data

    doc_data = data["document"]
    assert doc_data["source"] == "manual"
    assert doc_data["document_type"] == "job_posting"
    assert doc_data["source_url"] == "https://example.com/job/1"
    assert "id" in doc_data
    assert "collected_at" in doc_data

    values = [item["value"] for item in data["evidence"]]
    assert "Workflow Automation Specialist" in values
    assert "Python" in values
    assert "n8n" in values
    assert "FastAPI" in values
    assert "Remote" in values

    doc_id = doc_data["id"]
    for item in data["evidence"]:
        assert item["source_document_id"] == doc_id
        assert item["confidence"] == 1.0
        assert item["extracted_by"] == "JobEvidenceExtractor"

    assert mock_doc_service.persist_document_with_evidence.called


def test_extract_job_evidence_validation_error():
    response = client.post(
        "/jobs/extract-evidence",
        json={
            "source": "invalid_source_type",
            "raw_content": "Some content",
        },
    )

    assert response.status_code == 422


def test_extract_job_evidence_persistence_failure(default_mock_services):
    default_mock_services["doc_service"].persist_document_with_evidence.side_effect = RepositoryError(
        "DB write failed"
    )

    response = client.post(
        "/jobs/extract-evidence",
        json={
            "source": "manual",
            "raw_content": "Position: Engineer",
        },
    )

    assert response.status_code == 500
    assert "Failed to persist job document" in response.json()["detail"]


def test_get_job_document_success(default_mock_services):
    doc_id = uuid4()
    ev_id = uuid4()
    now = datetime(2026, 7, 24, 12, 0, 0, tzinfo=timezone.utc)

    doc = RawDocument(
        id=doc_id,
        source=SourceType.LINKEDIN,
        document_type=DocumentType.JOB_POSTING,
        raw_content="Position: Senior Backend Engineer",
        source_url="https://linkedin.com/jobs/99",
        collected_at=now,
    )
    ev = Evidence(
        id=ev_id,
        category=EvidenceCategory.JOB_TITLE,
        value="Senior Backend Engineer",
        supporting_text="Position: Senior Backend Engineer",
        source_document_id=doc_id,
        confidence=1.0,
        extracted_by="JobEvidenceExtractor",
        extracted_at=now,
    )

    default_mock_services["doc_service"].get_document_with_evidence.return_value = PersistedDocument(
        document=doc,
        evidence=[ev],
    )

    response = client.get(f"/jobs/{doc_id}")

    assert response.status_code == 200

    data = response.json()
    assert data["document"]["id"] == str(doc_id)
    assert data["document"]["source"] == "linkedin"
    assert data["document"]["source_url"] == "https://linkedin.com/jobs/99"
    assert len(data["evidence"]) == 1
    assert data["evidence"][0]["id"] == str(ev_id)
    assert data["evidence"][0]["value"] == "Senior Backend Engineer"
    assert data["evidence"][0]["source_document_id"] == str(doc_id)


def test_get_job_document_not_found(default_mock_services):
    default_mock_services["doc_service"].get_document_with_evidence.return_value = None

    non_existent_id = uuid4()
    response = client.get(f"/jobs/{non_existent_id}")

    assert response.status_code == 404
    assert f"Job document '{non_existent_id}' not found." in response.json()["detail"]


def test_get_job_document_retrieval_failure(default_mock_services):
    default_mock_services["doc_service"].get_document_with_evidence.side_effect = RepositoryError(
        "Network timeout"
    )

    doc_id = uuid4()
    response = client.get(f"/jobs/{doc_id}")

    assert response.status_code == 500
    assert "Failed to retrieve job document" in response.json()["detail"]


def test_get_job_document_invalid_uuid():
    response = client.get("/jobs/not-a-valid-uuid")
    assert response.status_code == 422


# --- Opportunity Retrieval Endpoints ---

def test_get_today_opportunities_success(default_mock_services):
    opp_id = uuid4()
    doc_id = uuid4()
    ev_id = uuid4()
    now = datetime(2026, 8, 20, 12, 0, 0, tzinfo=timezone.utc)

    opp = Opportunity(
        id=opp_id,
        source_document_id=doc_id,
        status=PipelineStatus.QUEUED,
        recommendation=Recommendation.APPLY,
        opportunity_score=91.5,
        priority=PriorityTier.HIGH,
        recommendation_confidence=0.92,
        evaluated_at=now,
        selected_at=now,
        queue_position=1,
        created_at=now,
        updated_at=now,
    )
    detail = OpportunityDetail(
        opportunity=opp,
        job_title="Lead Python Architect",
        company="Stripe",
        supporting_evidence_ids=(ev_id,),
    )

    default_mock_services["opp_service"].get_daily_opportunities.return_value = [detail]

    response = client.get("/opportunities/today")

    assert response.status_code == 200
    data = response.json()
    assert data["total_count"] == 1
    assert len(data["opportunities"]) == 1

    item = data["opportunities"][0]
    assert item["id"] == str(opp_id)
    assert item["source_document_id"] == str(doc_id)
    assert item["status"] == "queued"
    assert item["recommendation"] == "apply"
    assert item["opportunity_score"] == 91.5
    assert item["priority"] == "high"
    assert item["recommendation_confidence"] == 0.92
    assert item["queue_position"] == 1
    assert item["job_title"] == "Lead Python Architect"
    assert item["company"] == "Stripe"
    assert item["supporting_evidence_ids"] == [str(ev_id)]


def test_get_today_opportunities_empty(default_mock_services):
    default_mock_services["opp_service"].get_daily_opportunities.return_value = []

    response = client.get("/opportunities/today")

    assert response.status_code == 200
    data = response.json()
    assert data["total_count"] == 0
    assert data["opportunities"] == []


def test_get_today_opportunities_with_state_filter(default_mock_services):
    default_mock_services["opp_service"].get_daily_opportunities.return_value = []

    response = client.get("/opportunities/today?state=queued")

    assert response.status_code == 200
    default_mock_services["opp_service"].get_daily_opportunities.assert_called_with(
        status=PipelineStatus.QUEUED
    )


def test_get_today_opportunities_invalid_state_filter():
    response = client.get("/opportunities/today?state=invalid_status")
    assert response.status_code == 422


def test_get_today_opportunities_failure(default_mock_services):
    default_mock_services["opp_service"].get_daily_opportunities.side_effect = RepositoryError(
        "DB failure"
    )

    response = client.get("/opportunities/today")

    assert response.status_code == 500
    assert "Failed to retrieve daily opportunities" in response.json()["detail"]


def test_get_opportunity_by_id_success(default_mock_services):
    opp_id = uuid4()
    doc_id = uuid4()
    now = datetime(2026, 8, 20, 12, 0, 0, tzinfo=timezone.utc)

    opp = Opportunity(
        id=opp_id,
        source_document_id=doc_id,
        status=PipelineStatus.EVALUATED,
        recommendation=Recommendation.REVIEW,
        opportunity_score=78.0,
        priority=PriorityTier.MEDIUM,
        recommendation_confidence=0.85,
        evaluated_at=now,
    )
    detail = OpportunityDetail(
        opportunity=opp,
        job_title="Backend Developer",
        company="Acme Corp",
        supporting_evidence_ids=(),
    )

    default_mock_services["opp_service"].get_opportunity_by_id.return_value = detail

    response = client.get(f"/opportunities/{opp_id}")

    assert response.status_code == 200
    data = response.json()
    assert data["id"] == str(opp_id)
    assert data["recommendation"] == "review"
    assert data["opportunity_score"] == 78.0
    assert data["priority"] == "medium"
    assert data["job_title"] == "Backend Developer"
    assert data["company"] == "Acme Corp"


def test_get_opportunity_by_id_not_found(default_mock_services):
    default_mock_services["opp_service"].get_opportunity_by_id.return_value = None

    non_existent = uuid4()
    response = client.get(f"/opportunities/{non_existent}")

    assert response.status_code == 404
    assert f"Opportunity '{non_existent}' not found." in response.json()["detail"]


def test_get_opportunity_by_id_invalid_uuid():
    response = client.get("/opportunities/invalid-uuid-format")
    assert response.status_code == 422


def test_get_opportunity_by_id_failure(default_mock_services):
    default_mock_services["opp_service"].get_opportunity_by_id.side_effect = RepositoryError(
        "Connection lost"
    )

    opp_id = uuid4()
    response = client.get(f"/opportunities/{opp_id}")

    assert response.status_code == 500
    assert "Failed to retrieve opportunity" in response.json()["detail"]


def test_serve_frontend_index_html():
    response = client.get("/")
    assert response.status_code == 200
    assert "text/html" in response.headers.get("content-type", "")
    assert "Real Estate Lead Engine" in response.text
    assert "Operator Review Console" in response.text
    assert "paneAnalytics" in response.text
    assert "kpiTotalOpps" in response.text
    assert "funnelBars" in response.text
    assert "sourcesTable" in response.text
    assert "scoreBandsTable" in response.text


def test_serve_frontend_styles_css():
    response = client.get("/styles.css")
    assert response.status_code == 200
    assert "text/css" in response.headers.get("content-type", "")
    assert "--bg-base" in response.text
    assert "analytics-kpi-grid" in response.text


def test_serve_frontend_app_js():
    response = client.get("/app.js")
    assert response.status_code == 200
    assert "application/javascript" in response.headers.get("content-type", "") or "text/javascript" in response.headers.get("content-type", "")
    assert "Operator Review Dashboard SPA" in response.text
    assert "renderAnalyticsTab" in response.text
    assert "formatRate" in response.text


# --- Application Submission Endpoints ---

def test_submit_application_success():
    opp_id = uuid4()
    mock_submission_service = MagicMock()
    mock_opp = Opportunity(
        id=opp_id,
        source_document_id=uuid4(),
        status=PipelineStatus.APPLIED,
        opportunity_score=88.5,
        priority=PriorityTier.HIGH,
        recommendation=Recommendation.APPLY,
    )
    mock_outcome = OpportunityOutcome(
        id=uuid4(),
        opportunity_id=opp_id,
        source_document_id=uuid4(),
        decision_snapshot=OutcomeDecisionSnapshot(
            recommendation=Recommendation.APPLY,
            opportunity_score=88.5,
            priority=PriorityTier.HIGH,
        ),
        current_status=OutcomeLifecycleStatus.APPLIED,
    )
    mock_event = OutcomeEvent(
        id=uuid4(),
        outcome_id=mock_outcome.id,
        opportunity_id=opp_id,
        source_document_id=uuid4(),
        event_type=OutcomeEventType.APPLIED,
        occurred_at=datetime.now(timezone.utc),
        reason="Application submitted via greenhouse",
    )
    mock_result = ApplicationSubmissionResult(
        opportunity=mock_opp,
        outcome=mock_outcome,
        event=mock_event,
        submission_channel="greenhouse",
        applied_at=datetime.now(timezone.utc),
        confirmation_reference="GH-12345",
        customized_notes="Tailored SEO and Python focus",
        applicant="Operator",
    )
    mock_submission_service.submit_application.return_value = mock_result

    from app.main import get_application_submission_service
    app.dependency_overrides[get_application_submission_service] = lambda: mock_submission_service

    try:
        response = client.post(
            f"/opportunities/{opp_id}/submissions",
            json={
                "submission_channel": "greenhouse",
                "confirmation_reference": "GH-12345",
                "customized_notes": "Tailored SEO and Python focus",
                "applicant": "Operator",
            },
        )
        assert response.status_code == 201
        data = response.json()
        assert data["opportunity_id"] == str(opp_id)
        assert data["status"] == "applied"
        assert data["submission_channel"] == "greenhouse"
        assert data["confirmation_reference"] == "GH-12345"
        assert data["customized_notes"] == "Tailored SEO and Python focus"
        assert data["applicant"] == "Operator"
        assert data["outcome_event_id"] == str(mock_event.id)
    finally:
        app.dependency_overrides.pop(get_application_submission_service, None)


def test_submit_application_rejects_unreviewed():
    opp_id = uuid4()
    mock_submission_service = MagicMock()
    mock_submission_service.submit_application.side_effect = ValueError(
        f"Opportunity '{opp_id}' must be in REVIEWED status before submitting (current: QUEUED)."
    )

    from app.main import get_application_submission_service
    app.dependency_overrides[get_application_submission_service] = lambda: mock_submission_service

    try:
        response = client.post(
            f"/opportunities/{opp_id}/submissions",
            json={"submission_channel": "greenhouse"},
        )
        assert response.status_code == 422
        assert "must be in REVIEWED status" in response.json()["detail"]
    finally:
        app.dependency_overrides.pop(get_application_submission_service, None)


def test_submit_application_rejects_duplicate():
    opp_id = uuid4()
    mock_submission_service = MagicMock()
    mock_submission_service.submit_application.side_effect = ValueError(
        f"Opportunity '{opp_id}' has already been submitted (status: APPLIED)."
    )

    from app.main import get_application_submission_service
    app.dependency_overrides[get_application_submission_service] = lambda: mock_submission_service

    try:
        response = client.post(
            f"/opportunities/{opp_id}/submissions",
            json={"submission_channel": "greenhouse"},
        )
        assert response.status_code == 422
        assert "has already been submitted" in response.json()["detail"]
    finally:
        app.dependency_overrides.pop(get_application_submission_service, None)


def test_submit_application_opportunity_not_found():
    opp_id = uuid4()
    mock_submission_service = MagicMock()
    mock_submission_service.submit_application.side_effect = ValueError(
        f"Opportunity '{opp_id}' not found."
    )

    from app.main import get_application_submission_service
    app.dependency_overrides[get_application_submission_service] = lambda: mock_submission_service

    try:
        response = client.post(
            f"/opportunities/{opp_id}/submissions",
            json={"submission_channel": "manual"},
        )
        assert response.status_code == 404
        assert "not found" in response.json()["detail"]
    finally:
        app.dependency_overrides.pop(get_application_submission_service, None)


def test_submit_application_repository_error():
    opp_id = uuid4()
    mock_submission_service = MagicMock()
    mock_submission_service.submit_application.side_effect = RepositoryError("DB connection error")

    from app.main import get_application_submission_service
    app.dependency_overrides[get_application_submission_service] = lambda: mock_submission_service

    try:
        response = client.post(
            f"/opportunities/{opp_id}/submissions",
            json={"submission_channel": "manual"},
        )
        assert response.status_code == 500
        assert "Failed to submit application" in response.json()["detail"]
    finally:
        app.dependency_overrides.pop(get_application_submission_service, None)