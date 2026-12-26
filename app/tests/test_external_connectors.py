from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Mapping

import pytest

from app.domain.opportunity_intake import IntakeStatus
from app.domain.raw_document import SourceType
from app.infrastructure.connectors.base import (
    ConnectorFetchResult,
    ConnectorRequest,
    ConnectorResponse,
    ConnectorStatus,
    ExternalConnectorProtocol,
)
from app.infrastructure.connectors.exceptions import (
    ConnectorAuthenticationError,
    ConnectorConnectionError,
    ConnectorNotFoundError,
    ConnectorPayloadError,
    ConnectorRateLimitError,
    ConnectorServerError,
    ConnectorTimeoutError,
)
from app.infrastructure.connectors.http_transport import (
    HttpTransport,
    RateLimiter,
    RetryPolicy,
    validate_url_safe,
)
from app.infrastructure.security.credentials import (
    CredentialProviderProtocol,
    EnvironmentCredentialProvider,
    InMemoryCredentialProvider,
    sanitize_sensitive_data,
)
from app.services.source_adapters.company_careers import CompanyCareersSourceAdapter
from app.services.source_adapters.feed import FeedSourceAdapter
from app.services.source_adapters.structured_api import StructuredApiSourceAdapter


class MockConnector:
    """Mock external connector complying with ExternalConnectorProtocol."""

    def __init__(self, pages: list[list[dict]] | None = None) -> None:
        self._pages = pages or []
        self._page_idx = 0

    def fetch_raw(
        self,
        since: datetime | None = None,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> ConnectorFetchResult:
        idx = int(cursor) if cursor and cursor.isdigit() else 0
        if idx < len(self._pages):
            records = self._pages[idx]
            next_cursor = str(idx + 1) if (idx + 1) < len(self._pages) else None
            return ConnectorFetchResult(
                raw_records=tuple(records),
                status=ConnectorStatus.SUCCESS,
                next_cursor=next_cursor,
            )
        return ConnectorFetchResult(
            raw_records=(),
            status=ConnectorStatus.SUCCESS,
            next_cursor=None,
        )


def test_connector_protocol_compliance() -> None:
    connector = MockConnector()
    assert isinstance(connector, ExternalConnectorProtocol)


def test_credential_provider_resolution() -> None:
    provider = InMemoryCredentialProvider({"GREENHOUSE_API_KEY": "secret_token_12345"})
    assert isinstance(provider, CredentialProviderProtocol)
    assert provider.resolve_secret("GREENHOUSE_API_KEY") == "secret_token_12345"
    assert provider.resolve_secret("UNKNOWN_KEY") is None


def test_credential_sanitization() -> None:
    sensitive_msg = "Error connecting to https://api.lever.co with Bearer abc123def456ghi789 token"
    sanitized = sanitize_sensitive_data(sensitive_msg)
    assert "abc123def456ghi789" not in sanitized
    assert "[REDACTED]" in sanitized


def test_http_transport_success() -> None:
    def fake_handler(req: ConnectorRequest) -> ConnectorResponse:
        return ConnectorResponse(
            status_code=200,
            headers=(("content-type", "application/json"),),
            body='{"jobs": [{"title": "Software Engineer"}]}',
            raw_data=[{"title": "Software Engineer"}],
        )

    transport = HttpTransport(
        request_handler=fake_handler,
        allow_local_urls=True,
    )
    req = ConnectorRequest(url="https://api.example.com/jobs")
    resp = transport.execute(req)

    assert resp.is_success
    assert resp.status_code == 200
    assert len(resp.raw_data) == 1
    assert resp.raw_data[0]["title"] == "Software Engineer"


def test_http_transport_ssrf_protection() -> None:
    transport = HttpTransport(allow_local_urls=False)

    # Localhost should be blocked
    with pytest.raises(ValueError, match="blocked for security"):
        transport.execute(ConnectorRequest(url="http://localhost/api"))

    with pytest.raises(ValueError, match="blocked for security"):
        transport.execute(ConnectorRequest(url="http://127.0.0.1:8080/jobs"))

    with pytest.raises(ValueError, match="blocked for security"):
        transport.execute(ConnectorRequest(url="http://10.0.0.1/jobs"))

    with pytest.raises(ValueError, match="blocked for security"):
        transport.execute(ConnectorRequest(url="http://169.254.169.254/latest/meta-data"))


def test_http_transport_retries_transient_failures() -> None:
    attempts = 0

    def fail_twice_then_succeed(req: ConnectorRequest) -> ConnectorResponse:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            return ConnectorResponse(status_code=503, body="Service Unavailable")
        return ConnectorResponse(status_code=200, body="OK")

    slept_durations: list[float] = []

    transport = HttpTransport(
        retry_policy=RetryPolicy(max_attempts=3, base_delay_seconds=0.01),
        request_handler=fail_twice_then_succeed,
        allow_local_urls=True,
        sleep_fn=slept_durations.append,
    )

    req = ConnectorRequest(url="https://api.example.com/jobs")
    resp = transport.execute(req)

    assert resp.status_code == 200
    assert attempts == 3
    assert len(slept_durations) >= 2


def test_http_transport_auth_failure_is_non_retryable() -> None:
    attempts = 0

    def auth_fail_handler(req: ConnectorRequest) -> ConnectorResponse:
        nonlocal attempts
        attempts += 1
        return ConnectorResponse(status_code=401, body="Unauthorized")

    transport = HttpTransport(
        retry_policy=RetryPolicy(max_attempts=3),
        request_handler=auth_fail_handler,
        allow_local_urls=True,
    )

    req = ConnectorRequest(url="https://api.example.com/jobs")
    with pytest.raises(ConnectorAuthenticationError):
        transport.execute(req)

    assert attempts == 1  # No retries on 401


def test_http_transport_rate_limiting_and_retry_after() -> None:
    attempts = 0

    def rate_limited_handler(req: ConnectorRequest) -> ConnectorResponse:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return ConnectorResponse(
                status_code=429,
                headers=(("retry-after", "0.05"),),
                body="Too Many Requests",
            )
        return ConnectorResponse(status_code=200, body="Success")

    slept_durations: list[float] = []

    transport = HttpTransport(
        retry_policy=RetryPolicy(max_attempts=3),
        request_handler=rate_limited_handler,
        allow_local_urls=True,
        sleep_fn=slept_durations.append,
    )

    req = ConnectorRequest(url="https://api.example.com/jobs")
    resp = transport.execute(req)

    assert resp.status_code == 200
    assert attempts == 2
    assert any(d >= 0.05 for d in slept_durations)


def test_company_careers_adapter_with_connector_and_cursor() -> None:
    page1 = [
        {"id": "job_1", "title": "Staff Engineer", "url": "https://company.com/job1", "content": "Python job"},
        {"id": "job_2", "title": "Principal Engineer", "url": "https://company.com/job2", "content": "Rust job"},
    ]
    page2 = [
        {"id": "job_3", "title": "Engineering Manager", "url": "https://company.com/job3", "content": "Leadership"},
    ]
    connector = MockConnector(pages=[page1, page2])

    adapter = CompanyCareersSourceAdapter(connector=connector)

    # Fetch page 1
    res1 = adapter.fetch_with_result()
    assert res1.status == IntakeStatus.SUCCESS
    assert res1.payload_count == 2
    assert res1.cursor == "1"

    # Fetch page 2
    res2 = adapter.fetch_with_result(cursor=res1.cursor)
    assert res2.status == IntakeStatus.SUCCESS
    assert res2.payload_count == 1
    assert res2.cursor is None  # End of pagination


def test_feed_adapter_with_connector_and_cursor() -> None:
    page1 = [
        {"title": "Job Posting 1", "link": "https://feed.com/1", "description": "Backend dev"},
    ]
    connector = MockConnector(pages=[page1])
    adapter = FeedSourceAdapter(connector=connector)

    res = adapter.fetch_with_result()
    assert res.status == IntakeStatus.SUCCESS
    assert res.payload_count == 1
    assert res.payloads[0].source_url == "https://feed.com/1"


def test_structured_api_adapter_with_connector_and_cursor() -> None:
    page1 = [
        {"job_id": "api_1", "source_url": "https://api.com/1", "title": "Lead Architect"},
    ]
    connector = MockConnector(pages=[page1])
    adapter = StructuredApiSourceAdapter(connector=connector)

    res = adapter.fetch_with_result()
    assert res.status == IntakeStatus.SUCCESS
    assert res.payload_count == 1
    assert res.payloads[0].external_id == "api_1"
