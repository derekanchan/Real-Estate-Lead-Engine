from __future__ import annotations

import json
from typing import Any
from uuid import uuid4

import pytest

from app.domain.application_scope import ApplicationScope
from app.domain.opportunity_identity import DeduplicationStatus, IdentityMatchType, OpportunityIdentity
from app.domain.opportunity_intake import IntakeStatus, SourceOpportunityPayload
from app.domain.opportunity_recommendation import Recommendation
from app.domain.raw_document import DocumentType, RawDocument, SourceType
from app.domain.source_adapter import SourceAdapterConfig
from app.domain.source_registry import SourceRegistration
from app.infrastructure.connectors.base import ConnectorRequest, ConnectorResponse, ConnectorStatus
from app.infrastructure.connectors.greenhouse import GreenhouseConnector
from app.infrastructure.connectors.http_transport import HttpTransport
from app.services.opportunity_deduplication import OpportunityDeduplicationService
from app.services.opportunity_intake_coordinator import OpportunityIntakeCoordinator
from app.services.opportunity_intake_normalizer import OpportunityIntakeNormalizer
from app.services.source_adapters.company_careers import CompanyCareersSourceAdapter
from app.services.source_registry import SourceRegistry


# ======================================================================
# Realistic Greenhouse Multi-Job Fixture Payload
# ======================================================================
GREENHOUSE_FIXTURE_JOBS = [
    {
        "id": 1001,
        "title": "SEO Manager — Python Automation",
        "location": {"name": "Remote, US"},
        "departments": [{"name": "Growth Marketing"}],
        "absolute_url": "https://boards.greenhouse.io/acme/jobs/1001",
        "content": (
            "<p>We are seeking an experienced SEO Manager to lead organic search strategy, "
            "technical SEO audits, and automate keyword data extraction using Python scripts.</p>"
        ),
        "updated_at": "2026-08-25T10:00:00Z",
    },
    {
        "id": 1002,
        "title": "Python Backend Engineer — FastAPI",
        "location": {"name": "Remote, US"},
        "departments": [{"name": "Core Engineering"}],
        "absolute_url": "https://boards.greenhouse.io/acme/jobs/1002",
        "content": (
            "<p>Join our core backend engineering team building scalable REST microservices "
            "with Python, FastAPI, PostgreSQL, and Docker.</p>"
        ),
        "updated_at": "2026-08-25T10:00:00Z",
    },
    {
        "id": 1003,
        "title": "Software Engineer — SEO Platform",
        "location": {"name": "Remote, US"},
        "departments": [{"name": "SEO Engineering"}],
        "absolute_url": "https://boards.greenhouse.io/acme/jobs/1003",
        "content": (
            "<p>We are looking for a Software Engineer to build our internal SEO platform, "
            "infrastructure, web crawling pipelines, and data ingestion services.</p>"
        ),
        "updated_at": "2026-08-25T10:00:00Z",
    },
    {
        "id": 1004,
        "title": "Technical Writer — Developer Documentation",
        "location": {"name": "Remote, US"},
        "departments": [{"name": "Developer Relations"}],
        "absolute_url": "https://boards.greenhouse.io/acme/jobs/1004",
        "content": (
            "<p>Write world-class developer guides, API references, and documentation for our "
            "Python and JavaScript client SDKs.</p>"
        ),
        "updated_at": "2026-08-25T10:00:00Z",
    },
    {
        "id": 1005,
        "title": "Account Executive",
        "location": {"name": "San Francisco, CA"},
        "departments": [{"name": "Sales"}],
        "absolute_url": "https://boards.greenhouse.io/acme/jobs/1005",
        "content": (
            "<p>Drive outbound sales pipeline, manage enterprise customer accounts, and close "
            "annual SaaS contracts.</p>"
        ),
        "updated_at": "2026-08-25T10:00:00Z",
    },
    {
        "id": 1006,
        "title": "GEO Specialist",
        "location": {"name": "Remote, US"},
        "departments": [{"name": "AI Search"}],
        "absolute_url": "https://boards.greenhouse.io/acme/jobs/1006",
        "content": (
            "<p>Lead Generative Engine Optimization (GEO) initiatives, AI search strategy, and "
            "content visibility across next-generation search assistants.</p>"
        ),
        "updated_at": "2026-08-25T10:00:00Z",
    },
    {
        "id": 1007,
        "title": "Marketing Technology Manager",
        "location": {"name": "Remote, US"},
        "departments": [{"name": "Marketing Operations"}],
        "absolute_url": "https://boards.greenhouse.io/acme/jobs/1007",
        "content": (
            "<p>Manage our marketing technology stack, marketing automation workflows, CRM integrations, "
            "and cross-channel analytics reporting.</p>"
        ),
        "updated_at": "2026-08-25T10:00:00Z",
    },
]


def _create_mock_greenhouse_connector(fixture_jobs: list[dict[str, Any]]) -> GreenhouseConnector:
    """Create a GreenhouseConnector using in-memory mock HttpTransport with fixture data."""
    payload = {"jobs": fixture_jobs}

    def handler(req: ConnectorRequest) -> ConnectorResponse:
        assert "boards-api.greenhouse.io/v1/boards/acme/jobs" in req.url
        return ConnectorResponse(
            status_code=200,
            body=json.dumps(payload),
            raw_data=payload,
        )

    transport = HttpTransport(request_handler=handler, allow_local_urls=True)
    return GreenhouseConnector(board_token="acme", transport=transport)


# ======================================================================
# 1. Greenhouse Fixture Decoding & Connector Tests
# ======================================================================

def test_greenhouse_connector_decodes_fixture_records() -> None:
    connector = _create_mock_greenhouse_connector(GREENHOUSE_FIXTURE_JOBS)
    result = connector.fetch_raw()

    assert result.status == ConnectorStatus.SUCCESS
    assert result.record_count == 7
    assert len(result.raw_records) == 7

    rec0 = result.raw_records[0]
    assert rec0["id"] == "1001"
    assert rec0["title"] == "SEO Manager — Python Automation"
    assert rec0["company"] == "acme"
    assert rec0["location"] == "Remote, US"
    assert rec0["url"] == "https://boards.greenhouse.io/acme/jobs/1001"


# ======================================================================
# 2. Source Adapter Transformation Tests
# ======================================================================

def test_company_careers_adapter_transforms_greenhouse_connector_records() -> None:
    connector = _create_mock_greenhouse_connector(GREENHOUSE_FIXTURE_JOBS)
    adapter = CompanyCareersSourceAdapter(
        config=SourceAdapterConfig(
            source_name="greenhouse_acme",
            source_type=SourceType.COMPANY_WEBSITE,
            adapter_version="1.0.0",
        ),
        connector=connector,
    )

    adapter_result = adapter.fetch_with_result()
    assert adapter_result.status == IntakeStatus.SUCCESS
    assert adapter_result.payload_count == 7
    assert len(adapter_result.payloads) == 7

    payload0 = adapter_result.payloads[0]
    assert isinstance(payload0, SourceOpportunityPayload)
    assert payload0.source_name == "greenhouse_acme"
    assert payload0.source_type == SourceType.COMPANY_WEBSITE
    assert payload0.external_id == "1001"
    assert payload0.source_url == "https://boards.greenhouse.io/acme/jobs/1001"
    meta_dict = dict(payload0.source_metadata)
    assert meta_dict.get("title") == "SEO Manager — Python Automation"
    assert meta_dict.get("company") == "acme"


# ======================================================================
# 3. Normalization & RawDocument Creation Tests
# ======================================================================

def test_opportunity_intake_normalizer_creates_valid_raw_document() -> None:
    normalizer = OpportunityIntakeNormalizer()
    payload = SourceOpportunityPayload(
        source_type=SourceType.COMPANY_WEBSITE,
        source_name="greenhouse_acme",
        raw_payload={
            "id": "1001",
            "title": "SEO Manager — Python Automation",
            "company": "acme",
            "location": "Remote, US",
            "url": "https://boards.greenhouse.io/acme/jobs/1001?utm_source=test",
            "content": "SEO strategy and Python scripts.",
        },
        source_url="https://boards.greenhouse.io/acme/jobs/1001?utm_source=test",
        external_id="1001",
    )

    result = normalizer.normalize(payload)
    assert result.status == IntakeStatus.SUCCESS
    assert result.normalized_opportunity is not None

    norm = result.normalized_opportunity
    assert norm.source_name == "greenhouse_acme"
    assert norm.source_type == SourceType.COMPANY_WEBSITE
    assert norm.external_id == "1001"
    assert norm.title == "SEO Manager — Python Automation"
    assert norm.company_name == "acme"
    assert norm.location_raw == "Remote, US"
    assert norm.source_url == "https://boards.greenhouse.io/acme/jobs/1001?utm_source=test"
    assert norm.provenance.content_hash is not None

    raw_doc = result.raw_document
    assert isinstance(raw_doc, RawDocument)
    assert raw_doc.source == SourceType.COMPANY_WEBSITE
    assert raw_doc.document_type == DocumentType.JOB_POSTING
    assert raw_doc.source_url == "https://boards.greenhouse.io/acme/jobs/1001?utm_source=test"
    assert "Job Title: SEO Manager — Python Automation" in raw_doc.raw_content


# ======================================================================
# 4. Deduplication Tests (Level 1 External ID & Level 2 URL)
# ======================================================================

def test_deduplication_recognizes_exact_external_id_and_url() -> None:
    normalizer = OpportunityIntakeNormalizer()
    dedup = OpportunityDeduplicationService()

    payload1 = SourceOpportunityPayload(
        source_type=SourceType.COMPANY_WEBSITE,
        source_name="greenhouse_acme",
        raw_payload={"id": "1001", "title": "SEO Manager", "company": "Acme", "content": "SEO strategy"},
        source_url="https://boards.greenhouse.io/acme/jobs/1001",
        external_id="1001",
    )
    norm1 = normalizer.normalize(payload1).normalized_opportunity
    assert norm1 is not None

    identities: list[OpportunityIdentity] = []

    # 1. First ingestion is NEW
    decision1 = dedup.evaluate(norm1, identities)
    assert decision1.status == DeduplicationStatus.NEW
    identities.append(dedup.build_identity(norm1, decision1.canonical_opportunity_id))

    # 2. Re-ingesting same payload is DUPLICATE (Level 1: source_name + external_id)
    decision2 = dedup.evaluate(norm1, identities)
    assert decision2.status == DeduplicationStatus.DUPLICATE
    assert decision2.match_type == IdentityMatchType.SOURCE_EXTERNAL_ID
    assert decision2.canonical_opportunity_id == identities[0].canonical_opportunity_id

    # 3. Ingesting from different source with same canonical URL is DUPLICATE (Level 2: Canonical URL)
    payload_other_source = SourceOpportunityPayload(
        source_type=SourceType.COMPANY_WEBSITE,
        source_name="greenhouse_other",
        raw_payload={"id": "9999", "title": "SEO Manager", "company": "Acme", "content": "SEO strategy"},
        source_url="https://boards.greenhouse.io/acme/jobs/1001?utm_medium=feed",
        external_id="9999",
    )
    norm_other = normalizer.normalize(payload_other_source).normalized_opportunity
    assert norm_other is not None

    decision3 = dedup.evaluate(norm_other, identities)
    assert decision3.status == DeduplicationStatus.DUPLICATE
    assert decision3.match_type == IdentityMatchType.CANONICAL_URL

    # 4. Genuinely different job is NEW
    payload_diff = SourceOpportunityPayload(
        source_type=SourceType.COMPANY_WEBSITE,
        source_name="greenhouse_acme",
        raw_payload={"id": "1002", "title": "Python Engineer", "company": "Acme", "content": "Backend python"},
        source_url="https://boards.greenhouse.io/acme/jobs/1002",
        external_id="1002",
    )
    norm_diff = normalizer.normalize(payload_diff).normalized_opportunity
    assert norm_diff is not None

    decision4 = dedup.evaluate(norm_diff, identities)
    assert decision4.status == DeduplicationStatus.NEW


# ======================================================================
# 5. End-to-End Pipeline & Frozen Personalized Role-Fit Validation
# ======================================================================

def test_end_to_end_greenhouse_fixture_acquisition_pipeline() -> None:
    """
    Execute complete batch acquisition of the 7 Greenhouse fixture jobs through
    OpportunityIntakeCoordinator using ApplicationScope.personalized().
    Verify all 7 roles evaluate to their exact frozen capability classifications.
    """
    scope = ApplicationScope.personalized()
    connector = _create_mock_greenhouse_connector(GREENHOUSE_FIXTURE_JOBS)
    adapter = CompanyCareersSourceAdapter(
        config=SourceAdapterConfig(
            source_name="greenhouse_acme",
            source_type=SourceType.COMPANY_WEBSITE,
            adapter_version="1.0.0",
        ),
        connector=connector,
    )

    coordinator = OpportunityIntakeCoordinator()
    batch_summary = coordinator.process_adapter(
        adapter=adapter,
        scope=scope,
        select_daily_queue=True,
    )

    assert batch_summary.total_received == 7
    results_by_id = {res.external_id: res for res in batch_summary.results}

    # Job A: SEO Manager — Python Automation (1001) -> CORE_FIT (High Score, APPLY/REVIEW)
    res_1001 = results_by_id["1001"]
    assert res_1001.intake_status == IntakeStatus.SUCCESS
    assert res_1001.opportunity_score is not None
    assert res_1001.opportunity_score >= 85.0
    assert res_1001.recommendation in (Recommendation.APPLY, Recommendation.REVIEW)
    assert res_1001.queue_eligible is True

    # Job B: Python Backend Engineer — FastAPI (1002) -> LOW_FIT_TECHNICAL (<= 55.0)
    res_1002 = results_by_id["1002"]
    assert res_1002.intake_status == IntakeStatus.SUCCESS
    assert res_1002.opportunity_score is not None
    assert res_1002.opportunity_score <= 55.0
    assert res_1002.recommendation in (Recommendation.REVIEW, Recommendation.SKIP)

    # Job C: Software Engineer — SEO Platform (1003) -> LOW_FIT_TECHNICAL (<= 55.0)
    res_1003 = results_by_id["1003"]
    assert res_1003.intake_status == IntakeStatus.SUCCESS
    assert res_1003.opportunity_score is not None
    assert res_1003.opportunity_score <= 55.0
    assert res_1003.recommendation in (Recommendation.REVIEW, Recommendation.SKIP)

    # Job D: Technical Writer — Developer Documentation (1004) -> SUPPORT_FIT (<= 60.0)
    res_1004 = results_by_id["1004"]
    assert res_1004.intake_status == IntakeStatus.SUCCESS
    assert res_1004.opportunity_score is not None
    assert res_1004.opportunity_score <= 60.0
    assert res_1004.recommendation in (Recommendation.REVIEW, Recommendation.SKIP)

    # Job E: Account Executive (1005) -> DISQUALIFIED (Score = 0.0, SKIP)
    res_1005 = results_by_id["1005"]
    assert res_1005.opportunity_score == 0.0
    assert res_1005.recommendation == Recommendation.SKIP
    assert res_1005.queue_eligible is False

    # Job F: GEO Specialist (1006) -> CORE_FIT (High Score, APPLY/REVIEW)
    res_1006 = results_by_id["1006"]
    assert res_1006.intake_status == IntakeStatus.SUCCESS
    assert res_1006.opportunity_score is not None
    assert res_1006.opportunity_score >= 80.0
    assert res_1006.recommendation in (Recommendation.APPLY, Recommendation.REVIEW)

    # Job G: Marketing Technology Manager (1007) -> CORE_FIT (High Score, APPLY/REVIEW)
    res_1007 = results_by_id["1007"]
    assert res_1007.intake_status == IntakeStatus.SUCCESS
    assert res_1007.opportunity_score is not None
    assert res_1007.opportunity_score >= 85.0
    assert res_1007.recommendation in (Recommendation.APPLY, Recommendation.REVIEW)
    assert res_1007.queue_eligible is True
