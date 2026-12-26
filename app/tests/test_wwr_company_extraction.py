from __future__ import annotations

from datetime import datetime, timezone
import pytest

from app.domain.opportunity_intake import IntakeStatus
from app.domain.raw_document import SourceType
from app.domain.source_adapter import SourceAdapterConfig
from app.infrastructure.connectors.base import (
    ConnectorRequest,
    ConnectorResponse,
    ConnectorStatus,
)
from app.infrastructure.connectors.feed_connector import (
    RssFeedConnector,
    parse_wwr_title,
)
from app.infrastructure.connectors.http_transport import HttpTransport
from app.services.opportunity_intake_normalizer import OpportunityIntakeNormalizer
from app.services.source_adapters.feed import FeedSourceAdapter


# ======================================================================
# Section 8: Focused Regression Tests for WWR Parsing
# ======================================================================

def test_wwr_parsing_test_1_normal_company_job_title() -> None:
    """TEST 1: Normal Company: Job Title."""
    raw = "Uttr: Senior Performance Marketing Manager"
    company, title = parse_wwr_title(raw, is_wwr=True)
    assert company == "Uttr"
    assert title == "Senior Performance Marketing Manager"


def test_wwr_parsing_test_2_company_containing_spaces() -> None:
    """TEST 2: Company containing spaces."""
    raw = "Coalition Technologies: Freelance Copywriter"
    company, title = parse_wwr_title(raw, is_wwr=True)
    assert company == "Coalition Technologies"
    assert title == "Freelance Copywriter"


def test_wwr_parsing_test_3_ambiguous_colon() -> None:
    """TEST 3: Ambiguous colon (discipline/category prefix must not fabricate company)."""
    raw_seo = "SEO: Technical Content Specialist"
    company, title = parse_wwr_title(raw_seo, is_wwr=True)
    assert company is None
    assert title == "SEO: Technical Content Specialist"

    raw_mktg = "Marketing: Director of Growth"
    company, title = parse_wwr_title(raw_mktg, is_wwr=True)
    assert company is None
    assert title == "Marketing: Director of Growth"

    raw_remote = "Remote: Content Strategist"
    company, title = parse_wwr_title(raw_remote, is_wwr=True)
    assert company is None
    assert title == "Remote: Content Strategist"


def test_wwr_parsing_test_4_no_colon() -> None:
    """TEST 4: Title without colon remains intact with no fabricated company."""
    raw = "Senior Digital Marketing Specialist"
    company, title = parse_wwr_title(raw, is_wwr=True)
    assert company is None
    assert title == "Senior Digital Marketing Specialist"


def test_wwr_parsing_test_5_multiple_colons() -> None:
    """TEST 5: Multiple colons split strictly on the first colon; subsequent colons preserved in title."""
    raw = "Animalz: Senior Content Marketer, SEO: Enterprise"
    company, title = parse_wwr_title(raw, is_wwr=True)
    assert company == "Animalz"
    assert title == "Senior Content Marketer, SEO: Enterprise"


def test_wwr_parsing_test_6_whitespace_normalization() -> None:
    """TEST 6: Extra whitespace around separator is normalized without damaging text."""
    raw = "Beefree   :   Sale Manager (SaaS)"
    company, title = parse_wwr_title(raw, is_wwr=True)
    assert company == "Beefree"
    assert title == "Sale Manager (SaaS)"

    raw_tabs = "ZoomInfo Technologies LLC\t:\tHead of Data Partnership"
    company, title = parse_wwr_title(raw_tabs, is_wwr=True)
    assert company == "ZoomInfo Technologies LLC"
    assert title == "Head of Data Partnership"


def test_wwr_parsing_test_7_empty_and_malformed_sides() -> None:
    """TEST 7: Leading, trailing, or solitary colons do not create misleading metadata."""
    cases = [
        ": Job Title",
        "Company:",
        ":",
        "",
        "   ",
        "A: Job Title",  # Single character prefix rejected as company
    ]
    for case in cases:
        company, title = parse_wwr_title(case, is_wwr=True)
        assert company is None
        assert title == case.strip()


def test_wwr_parsing_test_8_non_wwr_rss_behavior() -> None:
    """TEST 8: Non-WWR RSS feeds do not alter unrelated titles."""
    raw = "Acme Corp: Staff Systems Architect"
    company, title = parse_wwr_title(raw, is_wwr=False)
    assert company is None
    assert title == raw


# ======================================================================
# Integration Tests with Connector, Adapter, and Normalizer
# ======================================================================

def test_wwr_rss_connector_integration() -> None:
    """Verify RssFeedConnector extracts company and clean title for WWR feeds while keeping original_title."""
    xml_content = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0">
      <channel>
        <title>We Work Remotely: Remote Sales &amp; Marketing Jobs</title>
        <link>https://weworkremotely.com</link>
        <item>
          <title>UTTR: Senior Performance Marketing Manager (Part-Time)</title>
          <link>https://weworkremotely.com/remote-jobs/uttr-senior-performance-marketing-manager-part-time</link>
          <guid>https://weworkremotely.com/remote-jobs/uttr-senior-performance-marketing-manager-part-time</guid>
          <pubDate>Thu, 10 Sep 2026 12:00:00 +0000</pubDate>
          <description>Lead all growth and performance marketing campaigns.</description>
          <category>Sales and Marketing</category>
        </item>
      </channel>
    </rss>
    """

    def handler(req: ConnectorRequest) -> ConnectorResponse:
        return ConnectorResponse(
            status_code=200,
            body=xml_content,
            headers=(("content-type", "application/rss+xml"),),
        )

    transport = HttpTransport(request_handler=handler, allow_local_urls=True)
    connector = RssFeedConnector(
        feed_url="https://weworkremotely.com/categories/remote-sales-and-marketing-jobs.rss",
        transport=transport,
    )

    res = connector.fetch_raw()
    assert res.status == ConnectorStatus.SUCCESS
    assert res.record_count == 1

    rec = res.raw_records[0]
    assert rec["company"] == "UTTR"
    assert rec["title"] == "Senior Performance Marketing Manager (Part-Time)"
    assert rec["metadata"]["original_title"] == "UTTR: Senior Performance Marketing Manager (Part-Time)"
    assert rec["metadata"]["company"] == "UTTR"


def test_wwr_feed_source_adapter_and_normalizer_flow() -> None:
    """Verify end-to-end flow through FeedSourceAdapter into OpportunityIntakeNormalizer."""
    now = datetime(2026, 9, 11, 0, 0, 0, tzinfo=timezone.utc)
    feed_items = [
        {
            "id": "wwr-job-1",
            "title": "Senior Performance Marketing Manager (Part-Time)",
            "company": "UTTR",
            "original_title": "UTTR: Senior Performance Marketing Manager (Part-Time)",
            "url": "https://weworkremotely.com/remote-jobs/uttr-spmm",
            "description": "Lead performance marketing.",
            "retrieved_at": now,
        }
    ]

    config = SourceAdapterConfig(
        source_name="weworkremotely_marketing",
        source_type=SourceType.COMPANY_WEBSITE,
    )
    adapter = FeedSourceAdapter(config=config, feed_provider=feed_items)
    payloads = adapter.fetch_opportunities()

    assert len(payloads) == 1
    p = payloads[0]
    meta_dict = dict(p.source_metadata)
    assert meta_dict["company"] == "UTTR"
    assert meta_dict["title"] == "Senior Performance Marketing Manager (Part-Time)"
    assert meta_dict["original_title"] == "UTTR: Senior Performance Marketing Manager (Part-Time)"

    normalizer = OpportunityIntakeNormalizer()
    intake_res = normalizer.normalize(p)

    assert intake_res.status == IntakeStatus.SUCCESS
    assert intake_res.normalized_opportunity is not None
    assert intake_res.normalized_opportunity.company_name == "UTTR"
    assert intake_res.normalized_opportunity.title == "Senior Performance Marketing Manager (Part-Time)"
