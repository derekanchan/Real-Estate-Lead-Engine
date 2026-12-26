from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from app.domain.application_scope import (
    ApplicationScope,
    LocationType,
    PriorityStrategy,
    WorkArrangement,
)
from app.domain.opportunity_intake import IntakeStatus
from app.domain.raw_document import SourceType
from app.domain.source_adapter import SourceAdapterConfig
from app.domain.source_registry import AdapterStatus
from app.infrastructure.connectors.ashby import AshbyConnector
from app.infrastructure.connectors.base import (
    ConnectorRequest,
    ConnectorResponse,
    ConnectorStatus,
    ExternalConnectorProtocol,
)
from app.infrastructure.connectors.feed_connector import RssFeedConnector
from app.infrastructure.connectors.greenhouse import GreenhouseConnector
from app.infrastructure.connectors.http_transport import HttpTransport
from app.infrastructure.connectors.lever import LeverConnector
from app.infrastructure.connectors.structured_connector import StructuredApiConnector
from app.infrastructure.security.credentials import InMemoryCredentialProvider
from app.services.controlled_opportunity_acquisition import (
    ControlledOpportunityAcquisitionService,
)
from app.services.opportunity_intake_coordinator import OpportunityIntakeCoordinator
from app.services.source_adapters.company_careers import CompanyCareersSourceAdapter
from app.services.source_adapters.feed import FeedSourceAdapter
from app.services.source_adapters.structured_api import StructuredApiSourceAdapter
from app.services.source_registry import SourceRegistry


def _build_test_scope() -> ApplicationScope:
    return ApplicationScope(
        accepted_arrangements=frozenset(
            {
                WorkArrangement.CONTRACT,
                WorkArrangement.PERMANENT,
            }
        ),
        accepted_locations=frozenset(
            {
                LocationType.REMOTE,
            }
        ),
        daily_opportunity_target=5,
        priority_strategy=PriorityStrategy.BALANCED,
    )


# ======================================================================
# GreenhouseConnector Tests
# ======================================================================


def test_greenhouse_connector_success_and_field_extraction() -> None:
    fake_payload = {
        "jobs": [
            {
                "id": 12345,
                "internal_job_id": 999,
                "title": "Senior Backend Engineer",
                "location": {"name": "Remote, US"},
                "departments": [
                    {"name": "Engineering"},
                    {"name": "Infrastructure"},
                ],
                "absolute_url": "https://boards.greenhouse.io/openai/jobs/12345",
                "content": "<p>We are seeking a Senior Backend Engineer...</p>",
                "updated_at": "2026-08-01T12:00:00Z",
            }
        ]
    }

    def greenhouse_handler(req: ConnectorRequest) -> ConnectorResponse:
        assert "openai/jobs" in req.url
        assert "content=true" in req.url
        return ConnectorResponse(
            status_code=200,
            body=json.dumps(fake_payload),
            raw_data=fake_payload,
        )

    transport = HttpTransport(
        request_handler=greenhouse_handler,
        allow_local_urls=True,
    )
    connector = GreenhouseConnector(
        board_token="openai",
        transport=transport,
    )

    assert isinstance(connector, ExternalConnectorProtocol)
    res = connector.fetch_raw(limit=10)

    assert res.status == ConnectorStatus.SUCCESS
    assert res.record_count == 1
    rec = res.raw_records[0]
    assert rec["id"] == "12345"
    assert rec["title"] == "Senior Backend Engineer"
    assert rec["location"] == "Remote, US"
    assert "Engineering" in rec["department"]
    assert rec["url"] == "https://boards.greenhouse.io/openai/jobs/12345"
    assert "Senior Backend Engineer" in rec["content"]


def test_greenhouse_connector_returns_full_inventory_without_pagination() -> None:
    fake_jobs = [
        {"id": i, "title": f"Engineer #{i}"}
        for i in range(1, 6)
    ]

    def greenhouse_handler(req: ConnectorRequest) -> ConnectorResponse:
        # Greenhouse is treated as a full-inventory endpoint.
        # No synthetic page/per_page parameters should be sent.
        assert "per_page=" not in req.url
        assert "page=" not in req.url
        assert "content=true" in req.url

        return ConnectorResponse(
            status_code=200,
            body=json.dumps({"jobs": fake_jobs}),
            raw_data={"jobs": fake_jobs},
        )

    transport = HttpTransport(
        request_handler=greenhouse_handler,
        allow_local_urls=True,
    )

    connector = GreenhouseConnector(
        board_token="test_board",
        transport=transport,
    )

    # Pass cursor and limit deliberately to verify that the connector
    # accepts them for protocol compatibility but does not use them
    # as Greenhouse pagination controls.
    res = connector.fetch_raw(
        cursor="135",
        limit=10,
    )

    assert res.status == ConnectorStatus.SUCCESS
    assert res.record_count == 5
    assert res.next_cursor is None
    assert [record["id"] for record in res.raw_records] == [
        "1",
        "2",
        "3",
        "4",
        "5",
    ]


# ======================================================================
# LeverConnector Tests
# ======================================================================


def test_lever_connector_success_and_field_extraction() -> None:
    fake_postings = [
        {
            "id": "lever_abc_123",
            "text": "Staff Data Engineer",
            "hostedUrl": "https://jobs.lever.co/stripe/lever_abc_123",
            "descriptionPlain": "Build robust data pipelines in Python and SQL.",
            "additionalPlain": "Competitive salary and equity.",
            "categories": {
                "location": "San Francisco / Remote",
                "department": "Data Platform",
                "commitment": "Full-time",
            },
            "createdAt": 1750000000000,
        }
    ]

    def lever_handler(req: ConnectorRequest) -> ConnectorResponse:
        assert "stripe" in req.url
        assert "mode=json" in req.url
        return ConnectorResponse(
            status_code=200,
            body=json.dumps(fake_postings),
            raw_data=fake_postings,
        )

    transport = HttpTransport(
        request_handler=lever_handler,
        allow_local_urls=True,
    )
    connector = LeverConnector(
        site_name="stripe",
        transport=transport,
    )

    assert isinstance(connector, ExternalConnectorProtocol)
    res = connector.fetch_raw(limit=10)

    assert res.status == ConnectorStatus.SUCCESS
    assert res.record_count == 1
    rec = res.raw_records[0]
    assert rec["id"] == "lever_abc_123"
    assert rec["title"] == "Staff Data Engineer"
    assert rec["location"] == "San Francisco / Remote"
    assert rec["department"] == "Data Platform"
    assert rec["employment_type"] == "Full-time"
    assert "data pipelines" in rec["content"]


# ======================================================================
# AshbyConnector Tests
# ======================================================================


def test_ashby_connector_success_and_continuation_token() -> None:
    fake_ashby = {
        "jobs": [
            {
                "id": "ashby_job_777",
                "title": "Founding AI Engineer",
                "locationName": "Remote - Worldwide",
                "departmentName": "Artificial Intelligence",
                "employmentType": "FullTime",
                "jobUrl": "https://jobs.ashbyhq.com/startup/ashby_job_777",
                "descriptionPlain": "Pioneer agentic reasoning systems.",
                "isRemote": True,
                "publishedAt": "2026-08-10T00:00:00Z",
            }
        ],
        "nextCursor": "ashby_cursor_page_2",
    }

    def ashby_handler(req: ConnectorRequest) -> ConnectorResponse:
        assert "startup" in req.url
        return ConnectorResponse(
            status_code=200,
            body=json.dumps(fake_ashby),
            raw_data=fake_ashby,
        )

    transport = HttpTransport(
        request_handler=ashby_handler,
        allow_local_urls=True,
    )
    connector = AshbyConnector(
        organization="startup",
        transport=transport,
    )

    assert isinstance(connector, ExternalConnectorProtocol)
    res = connector.fetch_raw()

    assert res.status == ConnectorStatus.SUCCESS
    assert res.record_count == 1
    assert res.next_cursor == "ashby_cursor_page_2"
    rec = res.raw_records[0]
    assert rec["id"] == "ashby_job_777"
    assert rec["title"] == "Founding AI Engineer"
    assert rec["location"] == "Remote - Worldwide"
    assert rec["department"] == "Artificial Intelligence"


# ======================================================================
# RssFeedConnector Tests (RSS 2.0 and Atom)
# ======================================================================


def test_rss_feed_connector_rss20_parsing() -> None:
    rss_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0">
      <channel>
        <title>Tech Jobs Feed</title>
        <link>https://techjobs.example.com</link>
        <item>
          <title>Senior Python Developer</title>
          <link>https://techjobs.example.com/jobs/101</link>
          <guid>techjobs_101</guid>
          <pubDate>Mon, 18 Aug 2026 10:00:00 GMT</pubDate>
          <description>Exciting Python backend role.</description>
          <author>careers@example.com</author>
          <category>Software</category>
        </item>
      </channel>
    </rss>
    """

    def rss_handler(req: ConnectorRequest) -> ConnectorResponse:
        return ConnectorResponse(
            status_code=200,
            body=rss_xml,
            headers=(("content-type", "application/rss+xml"),),
        )

    transport = HttpTransport(
        request_handler=rss_handler,
        allow_local_urls=True,
    )
    connector = RssFeedConnector(
        feed_url="https://techjobs.example.com/rss",
        transport=transport,
    )

    assert isinstance(connector, ExternalConnectorProtocol)
    res = connector.fetch_raw()

    assert res.status == ConnectorStatus.SUCCESS
    assert res.record_count == 1
    rec = res.raw_records[0]
    assert rec["id"] == "techjobs_101"
    assert rec["title"] == "Senior Python Developer"
    assert rec["url"] == "https://techjobs.example.com/jobs/101"
    assert "Python backend" in rec["content"]
    assert rec["metadata"]["feed_format"] == "rss_2.0"


def test_rss_feed_connector_atom_parsing() -> None:
    atom_xml = """<?xml version="1.0" encoding="utf-8"?>
    <feed xmlns="http://www.w3.org/2005/Atom">
      <title>Atom Job Stream</title>
      <entry>
        <title>Staff Site Reliability Engineer</title>
        <link href="https://careers.example.org/jobs/sre-99" />
        <id>urn:job:sre-99</id>
        <updated>2026-08-19T08:30:00Z</updated>
        <summary>High-scale Kubernetes and observability engineering.</summary>
        <author><name>Talent Team</name></author>
      </entry>
    </feed>
    """

    def atom_handler(req: ConnectorRequest) -> ConnectorResponse:
        return ConnectorResponse(
            status_code=200,
            body=atom_xml,
            headers=(("content-type", "application/atom+xml"),),
        )

    transport = HttpTransport(
        request_handler=atom_handler,
        allow_local_urls=True,
    )
    connector = RssFeedConnector(
        feed_url="https://careers.example.org/atom",
        transport=transport,
    )

    res = connector.fetch_raw()

    assert res.status == ConnectorStatus.SUCCESS
    assert res.record_count == 1
    rec = res.raw_records[0]
    assert rec["id"] == "urn:job:sre-99"
    assert rec["title"] == "Staff Site Reliability Engineer"
    assert rec["url"] == "https://careers.example.org/jobs/sre-99"
    assert "Kubernetes" in rec["content"]
    assert rec["metadata"]["feed_format"] == "atom"


# ======================================================================
# StructuredApiConnector Tests
# ======================================================================


def test_structured_api_connector_enveloped_extraction() -> None:
    fake_api_response = {
        "status": "success",
        "data": {
            "items": [
                {
                    "job_id": "api_item_555",
                    "title": "Principal Distributed Systems Architect",
                    "url": "https://api.cloudplatform.com/jobs/555",
                    "description": "Architect distributed consensus algorithms.",
                }
            ],
            "next_page_token": "cursor_token_xyz",
        },
    }

    def api_handler(req: ConnectorRequest) -> ConnectorResponse:
        return ConnectorResponse(
            status_code=200,
            body=json.dumps(fake_api_response),
            raw_data=fake_api_response,
        )

    transport = HttpTransport(
        request_handler=api_handler,
        allow_local_urls=True,
    )
    connector = StructuredApiConnector(
        endpoint_url="https://api.cloudplatform.com/v1/jobs",
        transport=transport,
        items_path="data.items",
        next_cursor_path="data.next_page_token",
    )

    assert isinstance(connector, ExternalConnectorProtocol)
    res = connector.fetch_raw()

    assert res.status == ConnectorStatus.SUCCESS
    assert res.record_count == 1
    assert res.next_cursor == "cursor_token_xyz"
    rec = res.raw_records[0]
    assert rec["job_id"] == "api_item_555"
    assert rec["title"] == "Principal Distributed Systems Architect"


def test_structured_api_connector_with_credential_provider() -> None:
    cred_provider = InMemoryCredentialProvider(
        {"JOB_API_KEY": "super_secret_jwt_token"}
    )

    def auth_check_handler(req: ConnectorRequest) -> ConnectorResponse:
        auth_header = req.headers_dict.get("Authorization")
        assert auth_header == "Bearer super_secret_jwt_token"
        return ConnectorResponse(
            status_code=200,
            body=json.dumps(
                [
                    {
                        "id": "auth_1",
                        "title": "Secure Engineer",
                    }
                ]
            ),
            raw_data=[
                {
                    "id": "auth_1",
                    "title": "Secure Engineer",
                }
            ],
        )

    transport = HttpTransport(
        request_handler=auth_check_handler,
        allow_local_urls=True,
    )
    connector = StructuredApiConnector(
        endpoint_url="https://secure-jobs.api.internal/listings",
        transport=transport,
        credential_provider=cred_provider,
        secret_name="JOB_API_KEY",
    )

    res = connector.fetch_raw()

    assert res.status == ConnectorStatus.SUCCESS
    assert res.record_count == 1


# ======================================================================
# End-to-End Connector Ingestion Integration
# ======================================================================


def test_end_to_end_greenhouse_connector_through_acquisition_service() -> None:
    fake_jobs = {
        "jobs": [
            {
                "id": 98765,
                "title": "Software Engineer, Core Infrastructure",
                "company": "Scale AI",
                "location": {"name": "Remote"},
                "departments": [{"name": "Platform"}],
                "absolute_url": "https://boards.greenhouse.io/scale/jobs/98765",
                "content": "Work remotely as a Software Engineer on Core Infrastructure.",
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
        ]
    }

    def handler(req: ConnectorRequest) -> ConnectorResponse:
        return ConnectorResponse(
            status_code=200,
            body=json.dumps(fake_jobs),
            raw_data=fake_jobs,
        )

    transport = HttpTransport(
        request_handler=handler,
        allow_local_urls=True,
    )
    connector = GreenhouseConnector(
        board_token="scale",
        transport=transport,
    )

    adapter = CompanyCareersSourceAdapter(
        config=SourceAdapterConfig(
            source_name="greenhouse_scale",
            source_type=SourceType.COMPANY_WEBSITE,
        ),
        connector=connector,
    )

    registry = SourceRegistry()
    registry.register(adapter)

    coordinator = OpportunityIntakeCoordinator()

    service = ControlledOpportunityAcquisitionService(
        registry=registry,
        coordinator=coordinator,
    )

    scope = _build_test_scope()

    report = service.acquire_from_source(
        "greenhouse_scale",
        scope=scope,
    )

    assert report.status == AdapterStatus.HEALTHY
    assert report.retrieved_count == 1
    assert report.checkpoint_advanced is True
    assert report.intake_batch_summary.total_received == 1
    assert len(report.intake_batch_summary.results) == 1

    intake_res = report.intake_batch_summary.results[0]

    assert intake_res.intake_status == IntakeStatus.SUCCESS
    assert intake_res.external_id == "98765"
    assert intake_res.source_name == "greenhouse_scale"