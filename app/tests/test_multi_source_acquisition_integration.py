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
from app.infrastructure.connectors.lever import LeverConnector
from app.infrastructure.connectors.ashby import AshbyConnector
from app.infrastructure.connectors.http_transport import HttpTransport
from app.services.opportunity_deduplication import OpportunityDeduplicationService
from app.services.opportunity_intake_coordinator import OpportunityIntakeCoordinator
from app.services.opportunity_intake_normalizer import OpportunityIntakeNormalizer
from app.services.source_adapters.company_careers import CompanyCareersSourceAdapter
from app.services.source_registry import SourceRegistry


# ======================================================================
# 1. Realistic Lever Multi-Job Synthetic Fixture Payload
# ======================================================================
LEVER_FIXTURE_JOBS = [
    {
        "id": "lever-1001",
        "text": "SEO Manager — Python Automation",
        "hostedUrl": "https://jobs.lever.co/stripe/lever-1001",
        "applyUrl": "https://jobs.lever.co/stripe/lever-1001/apply",
        "descriptionPlain": (
            "We are seeking an experienced SEO Manager to lead organic search strategy, "
            "technical SEO audits, and automate keyword data extraction using Python scripts."
        ),
        "additionalPlain": "Work from home / Remote US opportunity.",
        "categories": {
            "location": "Remote, US",
            "department": "Growth Marketing",
            "team": "SEO",
            "commitment": "Full-Time",
        },
        "createdAt": 1724580000000,
        "company": "Stripe",
    },
    {
        "id": "lever-1002",
        "text": "Python Backend Engineer — FastAPI",
        "hostedUrl": "https://jobs.lever.co/stripe/lever-1002",
        "applyUrl": "https://jobs.lever.co/stripe/lever-1002/apply",
        "descriptionPlain": (
            "Join our core backend engineering team building scalable REST microservices "
            "with Python, FastAPI, PostgreSQL, and Docker."
        ),
        "additionalPlain": "Full-Time Remote role.",
        "categories": {
            "location": "Remote, US",
            "department": "Engineering",
            "team": "Core Infrastructure",
            "commitment": "Full-Time",
        },
        "createdAt": 1724580000000,
        "company": "Stripe",
    },
    {
        "id": "lever-1003",
        "text": "Software Engineer — SEO Platform",
        "hostedUrl": "https://jobs.lever.co/stripe/lever-1003",
        "applyUrl": "https://jobs.lever.co/stripe/lever-1003/apply",
        "descriptionPlain": (
            "We are looking for a Software Engineer to build our internal SEO platform, "
            "infrastructure, web crawling pipelines, and data ingestion services."
        ),
        "additionalPlain": "Full-Time Remote role.",
        "categories": {
            "location": "Remote, US",
            "department": "Engineering",
            "team": "Platform",
            "commitment": "Full-Time",
        },
        "createdAt": 1724580000000,
        "company": "Stripe",
    },
    {
        "id": "lever-1004",
        "text": "Technical Writer — Developer Documentation",
        "hostedUrl": "https://jobs.lever.co/stripe/lever-1004",
        "applyUrl": "https://jobs.lever.co/stripe/lever-1004/apply",
        "descriptionPlain": (
            "Write world-class developer guides, API references, and documentation for our "
            "Python and JavaScript client SDKs."
        ),
        "additionalPlain": "Full-Time Remote role.",
        "categories": {
            "location": "Remote, US",
            "department": "Developer Relations",
            "commitment": "Full-Time",
        },
        "createdAt": 1724580000000,
        "company": "Stripe",
    },
    {
        "id": "lever-1005",
        "text": "Account Executive",
        "hostedUrl": "https://jobs.lever.co/stripe/lever-1005",
        "applyUrl": "https://jobs.lever.co/stripe/lever-1005/apply",
        "descriptionPlain": (
            "Drive outbound sales pipeline, manage enterprise customer accounts, and close "
            "annual SaaS contracts."
        ),
        "additionalPlain": "San Francisco office based.",
        "categories": {
            "location": "San Francisco, CA",
            "department": "Sales",
            "commitment": "Full-Time",
        },
        "createdAt": 1724580000000,
        "company": "Stripe",
    },
    {
        "id": "lever-1006",
        "text": "GEO Specialist",
        "hostedUrl": "https://jobs.lever.co/stripe/lever-1006",
        "applyUrl": "https://jobs.lever.co/stripe/lever-1006/apply",
        "descriptionPlain": (
            "Lead Generative Engine Optimization (GEO) initiatives, AI search strategy, and "
            "content visibility across next-generation search assistants."
        ),
        "additionalPlain": "Full-Time Remote role.",
        "categories": {
            "location": "Remote, US",
            "department": "AI Marketing",
            "commitment": "Full-Time",
        },
        "createdAt": 1724580000000,
        "company": "Stripe",
    },
    {
        "id": "lever-1007",
        "text": "Marketing Technology Manager",
        "hostedUrl": "https://jobs.lever.co/stripe/lever-1007",
        "applyUrl": "https://jobs.lever.co/stripe/lever-1007/apply",
        "descriptionPlain": (
            "Manage our marketing technology stack, marketing automation workflows, CRM integrations, "
            "and cross-channel analytics reporting."
        ),
        "additionalPlain": "Full-Time Remote role.",
        "categories": {
            "location": "Remote, US",
            "department": "Marketing Operations",
            "commitment": "Full-Time",
        },
        "createdAt": 1724580000000,
        "company": "Stripe",
    },
]


# ======================================================================
# 2. Realistic Ashby Multi-Job Synthetic Fixture Payload
# ======================================================================
ASHBY_FIXTURE_JOBS = [
    {
        "id": "ashby-2001",
        "title": "SEO Manager — Python Automation",
        "jobUrl": "https://jobs.ashbyhq.com/openai/ashby-2001",
        "applyUrl": "https://jobs.ashbyhq.com/openai/ashby-2001/application",
        "descriptionPlain": (
            "We are seeking an experienced SEO Manager to lead organic search strategy, "
            "technical SEO audits, and automate keyword data extraction using Python scripts."
        ),
        "locationName": "Remote, US",
        "departmentName": "Growth Marketing",
        "employmentType": "FullTime",
        "isRemote": True,
        "publishedAt": "2026-08-25T10:00:00Z",
        "company": "OpenAI",
    },
    {
        "id": "ashby-2002",
        "title": "Python Backend Engineer — FastAPI",
        "jobUrl": "https://jobs.ashbyhq.com/openai/ashby-2002",
        "applyUrl": "https://jobs.ashbyhq.com/openai/ashby-2002/application",
        "descriptionPlain": (
            "Join our core backend engineering team building scalable REST microservices "
            "with Python, FastAPI, PostgreSQL, and Docker."
        ),
        "locationName": "Remote, US",
        "departmentName": "Core Engineering",
        "employmentType": "FullTime",
        "isRemote": True,
        "publishedAt": "2026-08-25T10:00:00Z",
        "company": "OpenAI",
    },
    {
        "id": "ashby-2003",
        "title": "Software Engineer — SEO Platform",
        "jobUrl": "https://jobs.ashbyhq.com/openai/ashby-2003",
        "applyUrl": "https://jobs.ashbyhq.com/openai/ashby-2003/application",
        "descriptionPlain": (
            "We are looking for a Software Engineer to build our internal SEO platform, "
            "infrastructure, web crawling pipelines, and data ingestion services."
        ),
        "locationName": "Remote, US",
        "departmentName": "Engineering",
        "employmentType": "FullTime",
        "isRemote": True,
        "publishedAt": "2026-08-25T10:00:00Z",
        "company": "OpenAI",
    },
    {
        "id": "ashby-2004",
        "title": "Technical Writer — Developer Documentation",
        "jobUrl": "https://jobs.ashbyhq.com/openai/ashby-2004",
        "applyUrl": "https://jobs.ashbyhq.com/openai/ashby-2004/application",
        "descriptionPlain": (
            "Write world-class developer guides, API references, and documentation for our "
            "Python and JavaScript client SDKs."
        ),
        "locationName": "Remote, US",
        "departmentName": "Developer Relations",
        "employmentType": "FullTime",
        "isRemote": True,
        "publishedAt": "2026-08-25T10:00:00Z",
        "company": "OpenAI",
    },
    {
        "id": "ashby-2005",
        "title": "Account Executive",
        "jobUrl": "https://jobs.ashbyhq.com/openai/ashby-2005",
        "applyUrl": "https://jobs.ashbyhq.com/openai/ashby-2005/application",
        "descriptionPlain": (
            "Drive outbound sales pipeline, manage enterprise customer accounts, and close "
            "annual SaaS contracts."
        ),
        "locationName": "San Francisco, CA",
        "departmentName": "Sales",
        "employmentType": "FullTime",
        "isRemote": False,
        "publishedAt": "2026-08-25T10:00:00Z",
        "company": "OpenAI",
    },
    {
        "id": "ashby-2006",
        "title": "GEO Specialist",
        "jobUrl": "https://jobs.ashbyhq.com/openai/ashby-2006",
        "applyUrl": "https://jobs.ashbyhq.com/openai/ashby-2006/application",
        "descriptionPlain": (
            "Lead Generative Engine Optimization (GEO) initiatives, AI search strategy, and "
            "content visibility across next-generation search assistants."
        ),
        "locationName": "Remote, US",
        "departmentName": "AI Search",
        "employmentType": "FullTime",
        "isRemote": True,
        "publishedAt": "2026-08-25T10:00:00Z",
        "company": "OpenAI",
    },
    {
        "id": "ashby-2007",
        "title": "Marketing Technology Manager",
        "jobUrl": "https://jobs.ashbyhq.com/openai/ashby-2007",
        "applyUrl": "https://jobs.ashbyhq.com/openai/ashby-2007/application",
        "descriptionPlain": (
            "Manage our marketing technology stack, marketing automation workflows, CRM integrations, "
            "and cross-channel analytics reporting."
        ),
        "locationName": "Remote, US",
        "departmentName": "Marketing Operations",
        "employmentType": "FullTime",
        "isRemote": True,
        "publishedAt": "2026-08-25T10:00:00Z",
        "company": "OpenAI",
    },
]


def _create_mock_lever_connector(fixture_jobs: list[dict[str, Any]]) -> LeverConnector:
    def handler(req: ConnectorRequest) -> ConnectorResponse:
        assert "api.lever.co/v0/postings/stripe" in req.url
        return ConnectorResponse(
            status_code=200,
            body=json.dumps(fixture_jobs),
            raw_data=fixture_jobs,
        )

    transport = HttpTransport(request_handler=handler, allow_local_urls=True)
    return LeverConnector(site_name="stripe", transport=transport)


def _create_mock_ashby_connector(fixture_jobs: list[dict[str, Any]]) -> AshbyConnector:
    payload = {"jobs": fixture_jobs}

    def handler(req: ConnectorRequest) -> ConnectorResponse:
        assert "api.ashbyhq.com/posting-api/job-board/openai" in req.url
        return ConnectorResponse(
            status_code=200,
            body=json.dumps(payload),
            raw_data=payload,
        )

    transport = HttpTransport(request_handler=handler, allow_local_urls=True)
    return AshbyConnector(organization="openai", transport=transport)


# ======================================================================
# TEST 1 — LEVER CONNECTOR DECODING
# ======================================================================

def test_lever_connector_decodes_fixture_records() -> None:
    connector = _create_mock_lever_connector(LEVER_FIXTURE_JOBS)
    result = connector.fetch_raw()

    assert result.status == ConnectorStatus.SUCCESS
    assert result.record_count == 7
    assert len(result.raw_records) == 7

    rec0 = result.raw_records[0]
    assert rec0["id"] == "lever-1001"
    assert rec0["title"] == "SEO Manager — Python Automation"
    assert rec0["company"] == "Stripe"
    assert rec0["location"] == "Remote, US"
    assert rec0["url"] == "https://jobs.lever.co/stripe/lever-1001"
    assert "SEO Manager" in rec0["content"]


# ======================================================================
# TEST 2 — ASHBY CONNECTOR DECODING
# ======================================================================

def test_ashby_connector_decodes_fixture_records() -> None:
    connector = _create_mock_ashby_connector(ASHBY_FIXTURE_JOBS)
    result = connector.fetch_raw()

    assert result.status == ConnectorStatus.SUCCESS
    assert result.record_count == 7
    assert len(result.raw_records) == 7

    rec0 = result.raw_records[0]
    assert rec0["id"] == "ashby-2001"
    assert rec0["title"] == "SEO Manager — Python Automation"
    assert rec0["company"] == "OpenAI"
    assert rec0["location"] == "Remote, US"
    assert rec0["url"] == "https://jobs.ashbyhq.com/openai/ashby-2001"
    assert "SEO Manager" in rec0["content"]


# ======================================================================
# TEST 3 — MULTI-SOURCE ADAPTER TRANSFORMATION
# ======================================================================

def test_multi_source_adapter_transformation() -> None:
    lever_conn = _create_mock_lever_connector(LEVER_FIXTURE_JOBS)
    lever_adapter = CompanyCareersSourceAdapter(
        config=SourceAdapterConfig(
            source_name="lever_stripe",
            source_type=SourceType.COMPANY_WEBSITE,
            adapter_version="1.0.0",
        ),
        connector=lever_conn,
    )
    lever_res = lever_adapter.fetch_with_result()
    assert lever_res.status == IntakeStatus.SUCCESS
    assert lever_res.payload_count == 7
    assert lever_res.payloads[0].source_name == "lever_stripe"
    assert lever_res.payloads[0].external_id == "lever-1001"

    ashby_conn = _create_mock_ashby_connector(ASHBY_FIXTURE_JOBS)
    ashby_adapter = CompanyCareersSourceAdapter(
        config=SourceAdapterConfig(
            source_name="ashby_openai",
            source_type=SourceType.COMPANY_WEBSITE,
            adapter_version="1.0.0",
        ),
        connector=ashby_conn,
    )
    ashby_res = ashby_adapter.fetch_with_result()
    assert ashby_res.status == IntakeStatus.SUCCESS
    assert ashby_res.payload_count == 7
    assert ashby_res.payloads[0].source_name == "ashby_openai"
    assert ashby_res.payloads[0].external_id == "ashby-2001"


# ======================================================================
# TEST 4 — MULTI-SOURCE NORMALIZATION CONTRACT
# ======================================================================

def test_multi_source_normalization_contract() -> None:
    normalizer = OpportunityIntakeNormalizer()

    # Lever record
    lever_payload = SourceOpportunityPayload(
        source_type=SourceType.COMPANY_WEBSITE,
        source_name="lever_stripe",
        raw_payload={
            "id": "lever-1001",
            "title": "SEO Manager — Python Automation",
            "company": "Stripe",
            "location": "Remote, US",
            "url": "https://jobs.lever.co/stripe/lever-1001?utm_campaign=jobs",
            "content": "SEO strategy and automation.",
        },
        source_url="https://jobs.lever.co/stripe/lever-1001?utm_campaign=jobs",
        external_id="lever-1001",
    )
    norm_lever = normalizer.normalize(lever_payload)
    assert norm_lever.status == IntakeStatus.SUCCESS
    assert norm_lever.raw_document is not None
    assert norm_lever.raw_document.source_url == "https://jobs.lever.co/stripe/lever-1001?utm_campaign=jobs"
    assert "Job Title: SEO Manager — Python Automation" in norm_lever.raw_document.raw_content

    # Ashby record
    ashby_payload = SourceOpportunityPayload(
        source_type=SourceType.COMPANY_WEBSITE,
        source_name="ashby_openai",
        raw_payload={
            "id": "ashby-2001",
            "title": "SEO Manager — Python Automation",
            "company": "OpenAI",
            "location": "Remote, US",
            "url": "https://jobs.ashbyhq.com/openai/ashby-2001?utm_source=feed",
            "content": "SEO strategy and automation.",
        },
        source_url="https://jobs.ashbyhq.com/openai/ashby-2001?utm_source=feed",
        external_id="ashby-2001",
    )
    norm_ashby = normalizer.normalize(ashby_payload)
    assert norm_ashby.status == IntakeStatus.SUCCESS
    assert norm_ashby.raw_document is not None
    assert norm_ashby.raw_document.source_url == "https://jobs.ashbyhq.com/openai/ashby-2001?utm_source=feed"
    assert "Job Title: SEO Manager — Python Automation" in norm_ashby.raw_document.raw_content


# ======================================================================
# TEST 5 — SAME-SOURCE DEDUPLICATION
# ======================================================================

def test_same_source_deduplication_lever_and_ashby() -> None:
    normalizer = OpportunityIntakeNormalizer()
    dedup = OpportunityDeduplicationService()

    # 1. Lever same source + external ID duplicate
    payload_lever = SourceOpportunityPayload(
        source_type=SourceType.COMPANY_WEBSITE,
        source_name="lever_stripe",
        raw_payload={"id": "lever-1001", "title": "SEO Manager", "company": "Stripe", "content": "SEO"},
        source_url="https://jobs.lever.co/stripe/lever-1001",
        external_id="lever-1001",
    )
    norm_l = normalizer.normalize(payload_lever).normalized_opportunity
    assert norm_l is not None

    identities: list[OpportunityIdentity] = []
    d1 = dedup.evaluate(norm_l, identities)
    assert d1.status == DeduplicationStatus.NEW
    identities.append(dedup.build_identity(norm_l, d1.canonical_opportunity_id))

    d2 = dedup.evaluate(norm_l, identities)
    assert d2.status == DeduplicationStatus.DUPLICATE
    assert d2.match_type == IdentityMatchType.SOURCE_EXTERNAL_ID

    # 2. Ashby same source + external ID duplicate
    payload_ashby = SourceOpportunityPayload(
        source_type=SourceType.COMPANY_WEBSITE,
        source_name="ashby_openai",
        raw_payload={"id": "ashby-2001", "title": "SEO Manager", "company": "OpenAI", "content": "SEO"},
        source_url="https://jobs.ashbyhq.com/openai/ashby-2001",
        external_id="ashby-2001",
    )
    norm_a = normalizer.normalize(payload_ashby).normalized_opportunity
    assert norm_a is not None

    d3 = dedup.evaluate(norm_a, identities)
    assert d3.status == DeduplicationStatus.NEW
    identities.append(dedup.build_identity(norm_a, d3.canonical_opportunity_id))

    d4 = dedup.evaluate(norm_a, identities)
    assert d4.status == DeduplicationStatus.DUPLICATE
    assert d4.match_type == IdentityMatchType.SOURCE_EXTERNAL_ID


# ======================================================================
# TEST 6 — CROSS-SOURCE CANONICAL URL DEDUPLICATION
# ======================================================================

def test_cross_source_canonical_url_deduplication() -> None:
    normalizer = OpportunityIntakeNormalizer()
    dedup = OpportunityDeduplicationService()

    identities: list[OpportunityIdentity] = []

    # 1. Ingested first via Greenhouse
    gh_payload = SourceOpportunityPayload(
        source_type=SourceType.COMPANY_WEBSITE,
        source_name="greenhouse_acme",
        raw_payload={"id": "gh-1", "title": "SEO Specialist", "company": "Acme", "content": "SEO work"},
        source_url="https://example.com/jobs/seo-specialist",
        external_id="gh-1",
    )
    norm_gh = normalizer.normalize(gh_payload).normalized_opportunity
    assert norm_gh is not None
    d_gh = dedup.evaluate(norm_gh, identities)
    assert d_gh.status == DeduplicationStatus.NEW
    identities.append(dedup.build_identity(norm_gh, d_gh.canonical_opportunity_id))

    # 2. Cross-source ingestion via Lever with same canonical URL + tracking params
    lever_payload = SourceOpportunityPayload(
        source_type=SourceType.COMPANY_WEBSITE,
        source_name="lever_acme",
        raw_payload={"id": "lever-99", "title": "SEO Specialist", "company": "Acme", "content": "SEO work"},
        source_url="https://example.com/jobs/seo-specialist?utm_source=linkedin&utm_medium=job_post",
        external_id="lever-99",
    )
    norm_lever = normalizer.normalize(lever_payload).normalized_opportunity
    assert norm_lever is not None
    d_lever = dedup.evaluate(norm_lever, identities)
    assert d_lever.status == DeduplicationStatus.DUPLICATE
    assert d_lever.match_type == IdentityMatchType.CANONICAL_URL
    assert d_lever.canonical_opportunity_id == identities[0].canonical_opportunity_id


# ======================================================================
# TEST 7 — CROSS-SOURCE CONTENT & FINGERPRINT DEDUPLICATION
# ======================================================================

def test_cross_source_content_and_fingerprint_deduplication() -> None:
    normalizer = OpportunityIntakeNormalizer()
    dedup = OpportunityDeduplicationService()
    identities: list[OpportunityIdentity] = []

    # 1. First record from Lever
    payload1 = SourceOpportunityPayload(
        source_type=SourceType.COMPANY_WEBSITE,
        source_name="lever_stripe",
        raw_payload={
            "id": "lever-101",
            "title": "Marketing Technology Manager",
            "company": "Stripe",
            "location": "Remote",
            "content": "Manage marketing automation and analytics.",
        },
        source_url="https://jobs.lever.co/stripe/101",
        external_id="lever-101",
    )
    norm1 = normalizer.normalize(payload1).normalized_opportunity
    assert norm1 is not None
    d1 = dedup.evaluate(norm1, identities)
    assert d1.status == DeduplicationStatus.NEW
    identities.append(dedup.build_identity(norm1, d1.canonical_opportunity_id))

    # 2. Same job posted with identical title/company/location from Ashby (Canonical Fingerprint)
    payload2 = SourceOpportunityPayload(
        source_type=SourceType.COMPANY_WEBSITE,
        source_name="ashby_stripe",
        raw_payload={
            "id": "ashby-202",
            "title": "Marketing Technology Manager",
            "company": "Stripe",
            "location": "Remote",
            "content": "Manage marketing automation and analytics workflows.",
        },
        source_url="https://jobs.ashbyhq.com/stripe/202",
        external_id="ashby-202",
    )
    norm2 = normalizer.normalize(payload2).normalized_opportunity
    assert norm2 is not None
    d2 = dedup.evaluate(norm2, identities)
    assert d2.status in (DeduplicationStatus.MERGE_CANDIDATE, DeduplicationStatus.DUPLICATE)
    assert d2.canonical_opportunity_id == identities[0].canonical_opportunity_id


# ======================================================================
# TEST 8 — SOURCE FAILURE ISOLATION
# ======================================================================

def test_source_failure_isolation() -> None:
    coordinator = OpportunityIntakeCoordinator()
    scope = ApplicationScope.personalized()

    # 1. Failing Lever transport
    def failing_handler(req: ConnectorRequest) -> ConnectorResponse:
        raise ConnectionResetError("Connection reset by peer.")

    failing_transport = HttpTransport(request_handler=failing_handler, allow_local_urls=True)
    failing_conn = LeverConnector(site_name="broken_site", transport=failing_transport)
    failing_adapter = CompanyCareersSourceAdapter(
        config=SourceAdapterConfig(source_name="lever_broken", source_type=SourceType.COMPANY_WEBSITE),
        connector=failing_conn,
    )

    batch_fail = coordinator.process_adapter(adapter=failing_adapter, scope=scope)
    assert batch_fail.total_received == 0

    # 2. Healthy Ashby transport continues processing without issue
    ashby_conn = _create_mock_ashby_connector(ASHBY_FIXTURE_JOBS[:2])
    ashby_adapter = CompanyCareersSourceAdapter(
        config=SourceAdapterConfig(source_name="ashby_openai", source_type=SourceType.COMPANY_WEBSITE),
        connector=ashby_conn,
    )
    batch_healthy = coordinator.process_adapter(adapter=ashby_adapter, scope=scope)
    assert batch_healthy.total_received == 2
    assert batch_healthy.results[0].intake_status == IntakeStatus.SUCCESS
    assert batch_healthy.results[1].intake_status == IntakeStatus.SUCCESS


# ======================================================================
# TEST 9 — MULTI-SOURCE BATCH PROCESSING COEXISTENCE
# ======================================================================

def test_multi_source_batch_processing_coexistence() -> None:
    coordinator = OpportunityIntakeCoordinator()
    scope = ApplicationScope.personalized()
    identities: list[OpportunityIdentity] = []

    # 1. Process Lever batch
    lever_conn = _create_mock_lever_connector(LEVER_FIXTURE_JOBS)
    lever_adapter = CompanyCareersSourceAdapter(
        config=SourceAdapterConfig(source_name="lever_stripe", source_type=SourceType.COMPANY_WEBSITE),
        connector=lever_conn,
    )
    lever_batch = coordinator.process_adapter(adapter=lever_adapter, scope=scope, existing_identities=identities)
    assert lever_batch.total_received == 7

    # 2. Process Ashby batch
    ashby_conn = _create_mock_ashby_connector(ASHBY_FIXTURE_JOBS)
    ashby_adapter = CompanyCareersSourceAdapter(
        config=SourceAdapterConfig(source_name="ashby_openai", source_type=SourceType.COMPANY_WEBSITE),
        connector=ashby_conn,
    )
    ashby_batch = coordinator.process_adapter(adapter=ashby_adapter, scope=scope, existing_identities=identities)
    assert ashby_batch.total_received == 7

    # Both batches successfully produced evaluated opportunities
    assert len(lever_batch.results) == 7
    assert len(ashby_batch.results) == 7


# ======================================================================
# TEST 10 — PERSONALIZED ROLE IDENTITY PROTECTION ACROSS SOURCES
# ======================================================================

def test_multi_source_personalized_role_identity_protection() -> None:
    coordinator = OpportunityIntakeCoordinator()
    scope = ApplicationScope.personalized()

    lever_conn = _create_mock_lever_connector(LEVER_FIXTURE_JOBS)
    lever_adapter = CompanyCareersSourceAdapter(
        config=SourceAdapterConfig(source_name="lever_stripe", source_type=SourceType.COMPANY_WEBSITE),
        connector=lever_conn,
    )
    lever_batch = coordinator.process_adapter(adapter=lever_adapter, scope=scope)
    lever_results = {r.external_id: r for r in lever_batch.results}

    # Lever: Python Backend Engineer -> LOW_FIT_TECHNICAL (<= 55.0)
    assert lever_results["lever-1002"].opportunity_score is not None
    assert lever_results["lever-1002"].opportunity_score <= 55.0

    # Lever: Software Engineer — SEO Platform -> LOW_FIT_TECHNICAL (<= 55.0)
    assert lever_results["lever-1003"].opportunity_score is not None
    assert lever_results["lever-1003"].opportunity_score <= 55.0

    # Lever: Account Executive -> DISQUALIFIED (0.0, SKIP)
    assert lever_results["lever-1005"].opportunity_score == 0.0
    assert lever_results["lever-1005"].recommendation == Recommendation.SKIP

    # Lever: SEO Manager -> CORE_FIT (>= 85.0)
    assert lever_results["lever-1001"].opportunity_score is not None
    assert lever_results["lever-1001"].opportunity_score >= 85.0

    # Lever: Marketing Technology Manager -> CORE_FIT (>= 85.0)
    assert lever_results["lever-1007"].opportunity_score is not None
    assert lever_results["lever-1007"].opportunity_score >= 85.0


# ======================================================================
# TEST 11 — FULL PIPELINE HANDOFF ACROSS ASHBY
# ======================================================================

def test_multi_source_full_pipeline_handoff_ashby() -> None:
    coordinator = OpportunityIntakeCoordinator()
    scope = ApplicationScope.personalized()

    ashby_conn = _create_mock_ashby_connector(ASHBY_FIXTURE_JOBS)
    ashby_adapter = CompanyCareersSourceAdapter(
        config=SourceAdapterConfig(source_name="ashby_openai", source_type=SourceType.COMPANY_WEBSITE),
        connector=ashby_conn,
    )
    ashby_batch = coordinator.process_adapter(adapter=ashby_adapter, scope=scope)
    ashby_results = {r.external_id: r for r in ashby_batch.results}

    # Ashby: Python Backend Engineer -> LOW_FIT_TECHNICAL (<= 55.0)
    assert ashby_results["ashby-2002"].opportunity_score is not None
    assert ashby_results["ashby-2002"].opportunity_score <= 55.0

    # Ashby: Technical Writer -> SUPPORT_FIT (<= 60.0)
    assert ashby_results["ashby-2004"].opportunity_score is not None
    assert ashby_results["ashby-2004"].opportunity_score <= 60.0

    # Ashby: Account Executive -> DISQUALIFIED (0.0, SKIP)
    assert ashby_results["ashby-2005"].opportunity_score == 0.0
    assert ashby_results["ashby-2005"].recommendation == Recommendation.SKIP

    # Ashby: GEO Specialist -> CORE_FIT (>= 80.0)
    assert ashby_results["ashby-2006"].opportunity_score is not None
    assert ashby_results["ashby-2006"].opportunity_score >= 80.0

    # Ashby: Marketing Technology Manager -> CORE_FIT (>= 85.0)
    assert ashby_results["ashby-2007"].opportunity_score is not None
    assert ashby_results["ashby-2007"].opportunity_score >= 85.0


# ======================================================================
# TEST 12 — GREENHOUSE REGRESSION PROTECTION
# ======================================================================

def test_greenhouse_regression_protection() -> None:
    from app.tests.test_first_source_acquisition_integration import (
        GREENHOUSE_FIXTURE_JOBS,
        _create_mock_greenhouse_connector,
    )

    coordinator = OpportunityIntakeCoordinator()
    scope = ApplicationScope.personalized()

    gh_conn = _create_mock_greenhouse_connector(GREENHOUSE_FIXTURE_JOBS)
    gh_adapter = CompanyCareersSourceAdapter(
        config=SourceAdapterConfig(source_name="greenhouse_acme", source_type=SourceType.COMPANY_WEBSITE),
        connector=gh_conn,
    )
    gh_batch = coordinator.process_adapter(adapter=gh_adapter, scope=scope)
    assert gh_batch.total_received == 7
    gh_results = {r.external_id: r for r in gh_batch.results}

    assert gh_results["1001"].opportunity_score is not None
    assert gh_results["1001"].opportunity_score >= 85.0
    assert gh_results["1002"].opportunity_score is not None
    assert gh_results["1002"].opportunity_score <= 55.0
    assert gh_results["1005"].opportunity_score == 0.0
    assert gh_results["1005"].recommendation == Recommendation.SKIP
