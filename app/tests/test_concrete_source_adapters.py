from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from app.domain.opportunity_intake import IntakeStatus, SourceOpportunityPayload
from app.domain.raw_document import SourceType
from app.domain.source_adapter import SourceAdapterConfig, SourceAdapterResult
from app.services.source_adapter import SourceAdapter
from app.services.source_adapters.company_careers import CompanyCareersSourceAdapter
from app.services.source_adapters.feed import FeedSourceAdapter
from app.services.source_adapters.manual import ManualOpportunitySourceAdapter
from app.services.source_adapters.structured_api import StructuredApiSourceAdapter


def test_all_concrete_adapters_satisfy_source_adapter_protocol():
    manual = ManualOpportunitySourceAdapter()
    careers = CompanyCareersSourceAdapter()
    feed = FeedSourceAdapter()
    api = StructuredApiSourceAdapter()

    for adapter in (manual, careers, feed, api):
        assert isinstance(adapter, SourceAdapter)
        assert isinstance(adapter.source_name, str)
        assert isinstance(adapter.source_type, SourceType)
        assert isinstance(adapter.adapter_version, str)
        assert callable(adapter.fetch_opportunities)


# -------------------------------------------------------------------
# Manual Opportunity Adapter Tests
# -------------------------------------------------------------------

def test_manual_adapter_with_string_and_dict_submissions():
    items = [
        "Senior Backend Engineer at Acme Corp",
        {
            "description": "Full Stack Engineer (Python/React)",
            "url": "https://example.com/job/2",
            "id": "manual-002",
            "metadata": {"source": "referral"},
        },
        SourceOpportunityPayload(
            source_type=SourceType.MANUAL,
            source_name="manual_import",
            raw_payload="DevOps Engineer",
            external_id="manual-003",
        ),
    ]

    adapter = ManualOpportunitySourceAdapter(submissions_provider=items)
    result = adapter.fetch_with_result(limit=2)

    assert result.status == IntakeStatus.SUCCESS
    assert result.payload_count == 2
    assert len(result.payloads) == 2
    assert result.payloads[0].raw_payload == "Senior Backend Engineer at Acme Corp"
    assert result.payloads[1].external_id == "manual-002"
    assert result.payloads[1].source_url == "https://example.com/job/2"


def test_manual_adapter_disabled_config():
    config = SourceAdapterConfig(
        source_name="manual_test",
        source_type=SourceType.MANUAL,
        enabled=False,
    )
    adapter = ManualOpportunitySourceAdapter(config=config, submissions_provider=["Job 1"])
    result = adapter.fetch_with_result()

    assert result.status == IntakeStatus.SOURCE_UNAVAILABLE
    assert result.payload_count == 0
    assert "disabled" in result.errors[0].lower()


def test_manual_adapter_error_isolation():
    items = [
        "Valid Job Posting",
        12345,  # Invalid type
        "Another Valid Job",
    ]
    adapter = ManualOpportunitySourceAdapter(submissions_provider=items)
    result = adapter.fetch_with_result()

    assert result.payload_count == 2
    assert len(result.errors) == 1
    assert "Unsupported record type" in result.errors[0]


# -------------------------------------------------------------------
# Company Careers Adapter Tests
# -------------------------------------------------------------------

def test_company_careers_adapter_mapping():
    now = datetime(2026, 8, 21, 10, 0, 0, tzinfo=timezone.utc)
    records = [
        {
            "id": "gh-101",
            "job_url": "https://boards.greenhouse.io/stripe/jobs/101",
            "title": "Staff Infrastructure Engineer",
            "company": "Stripe",
            "location": "Remote",
            "content": "Join our infrastructure core team building reliable payments.",
            "retrieved_at": now,
            "metadata": {"dept": "Core Platform"},
        },
        {
            "id": "gh-102",
            "job_url": "https://boards.greenhouse.io/stripe/jobs/102",
            "title": "Frontend Engineer",
            "company": "Stripe",
            "location": "San Francisco",
            "content": "Build merchant onboarding flows in React.",
            "retrieved_at": now - timedelta(days=2),
        },
    ]

    config = SourceAdapterConfig(
        source_name="greenhouse_stripe",
        source_type=SourceType.COMPANY_WEBSITE,
    )
    adapter = CompanyCareersSourceAdapter(config=config, records_provider=records)

    # Test since filtering
    since_time = now - timedelta(days=1)
    payloads = adapter.fetch_opportunities(since=since_time)

    assert len(payloads) == 1
    assert payloads[0].source_name == "greenhouse_stripe"
    assert payloads[0].source_type == SourceType.COMPANY_WEBSITE
    assert payloads[0].external_id == "gh-101"
    assert payloads[0].source_url == "https://boards.greenhouse.io/stripe/jobs/101"
    assert dict(payloads[0].source_metadata)["title"] == "Staff Infrastructure Engineer"
    assert dict(payloads[0].source_metadata)["dept"] == "Core Platform"


def test_company_careers_adapter_provider_failure():
    def failing_provider():
        raise RuntimeError("ATS Database unavailable")

    adapter = CompanyCareersSourceAdapter(records_provider=failing_provider)
    result = adapter.fetch_with_result()

    assert result.status == IntakeStatus.SOURCE_UNAVAILABLE
    assert result.payload_count == 0
    assert "ATS Database unavailable" in result.errors[0]


# -------------------------------------------------------------------
# Feed Source Adapter Tests
# -------------------------------------------------------------------

def test_feed_source_adapter_rss_mapping():
    now = datetime(2026, 8, 21, 11, 0, 0, tzinfo=timezone.utc)
    feed_items = [
        {
            "title": "Remote Python Developer",
            "link": "https://remoteok.com/jobs/999",
            "guid": "feed-item-999",
            "description": "Looking for Python / FastAPI remote developer.",
            "author": "TechHQ",
            "category": "Engineering",
            "retrieved_at": now,
        }
    ]

    config = SourceAdapterConfig(
        source_name="remoteok_feed",
        source_type=SourceType.COMPANY_WEBSITE,
    )
    adapter = FeedSourceAdapter(config=config, feed_provider=feed_items)
    payloads = adapter.fetch_opportunities()

    assert len(payloads) == 1
    p = payloads[0]
    assert p.source_name == "remoteok_feed"
    assert p.external_id == "feed-item-999"
    assert p.source_url == "https://remoteok.com/jobs/999"
    assert dict(p.source_metadata)["title"] == "Remote Python Developer"
    assert dict(p.source_metadata)["author"] == "TechHQ"


# -------------------------------------------------------------------
# Structured API Adapter Tests
# -------------------------------------------------------------------

def test_structured_api_source_adapter_mapping():
    api_items = [
        {
            "id": "job-api-501",
            "url": "https://api.lever.co/v0/postings/acme/501",
            "title": "Lead Security Architect",
            "company": "Acme Security",
            "location": "Remote",
            "description": "Architect cloud security and cryptographic foundations.",
            "tier": "enterprise",
        }
    ]

    config = SourceAdapterConfig(
        source_name="lever_acme",
        source_type=SourceType.COMPANY_WEBSITE,
    )
    adapter = StructuredApiSourceAdapter(config=config, api_provider=api_items)
    payloads = adapter.fetch_opportunities()

    assert len(payloads) == 1
    p = payloads[0]
    assert p.source_name == "lever_acme"
    assert p.external_id == "job-api-501"
    assert dict(p.source_metadata)["tier"] == "enterprise"


# -------------------------------------------------------------------
# Source Identity & Scoped External ID Tests
# -------------------------------------------------------------------

def test_source_scoped_external_ids():
    # Identical external_id "12345" across different adapters must remain distinct by source_name
    feed_adapter = FeedSourceAdapter(
        config=SourceAdapterConfig(source_name="feed_source", source_type=SourceType.COMPANY_WEBSITE),
        feed_provider=[{"guid": "12345", "link": "https://a.com/1", "description": "Feed job"}],
    )
    careers_adapter = CompanyCareersSourceAdapter(
        config=SourceAdapterConfig(source_name="greenhouse_stripe", source_type=SourceType.COMPANY_WEBSITE),
        records_provider=[{"id": "12345", "url": "https://b.com/1", "description": "Careers job"}],
    )

    feed_payload = feed_adapter.fetch_opportunities()[0]
    careers_payload = careers_adapter.fetch_opportunities()[0]

    assert feed_payload.external_id == careers_payload.external_id == "12345"
    assert feed_payload.source_name == "feed_source"
    assert careers_payload.source_name == "greenhouse_stripe"
    # Source identity pair (source_name, external_id) is unique
    assert (feed_payload.source_name, feed_payload.external_id) != (careers_payload.source_name, careers_payload.external_id)


# -------------------------------------------------------------------
# Architectural Invariants & Safety Tests
# -------------------------------------------------------------------

def test_adapters_never_modify_intelligence_or_decision_models():
    # Verify adapters do not expose or contain scoring, recommendation, or scope methods
    for adapter_cls in (ManualOpportunitySourceAdapter, CompanyCareersSourceAdapter, FeedSourceAdapter, StructuredApiSourceAdapter):
        methods = dir(adapter_cls)
        for forbidden in ("evaluate", "score", "recommend", "apply_scope", "calculate_priority"):
            assert forbidden not in methods, f"Forbidden intelligence method '{forbidden}' found on {adapter_cls.__name__}"
