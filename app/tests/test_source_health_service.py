from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from app.domain.raw_document import SourceType
from app.domain.source_adapter import SourceAdapterConfig
from app.domain.source_registry import AdapterStatus
from app.infrastructure.connectors.base import ConnectorRequest, ConnectorResponse
from app.infrastructure.connectors.greenhouse import GreenhouseConnector
from app.infrastructure.connectors.http_transport import HttpTransport
from app.services.source_adapters.company_careers import CompanyCareersSourceAdapter
from app.services.source_health_service import DiagnosticResult, SourceHealthService
from app.services.source_registry import SourceRegistry


def test_health_check_healthy_source() -> None:
    def ok_handler(req: ConnectorRequest) -> ConnectorResponse:
        return ConnectorResponse(
            status_code=200,
            body=json.dumps({"jobs": [{"id": 1, "title": "Dev"}]}),
            raw_data={"jobs": [{"id": 1, "title": "Dev"}]},
        )

    transport = HttpTransport(request_handler=ok_handler, allow_local_urls=True)
    connector = GreenhouseConnector(board_token="good_board", transport=transport)
    adapter = CompanyCareersSourceAdapter(
        config=SourceAdapterConfig(source_name="good_source", source_type=SourceType.COMPANY_WEBSITE),
        connector=connector,
    )

    registry = SourceRegistry()
    registry.register(adapter)

    health_service = SourceHealthService(registry=registry)
    res = health_service.check_source_health("good_source")

    assert res.is_success is True
    assert res.status == AdapterStatus.HEALTHY
    assert res.consecutive_failures == 0
    assert res.latency_ms >= 0.0
    assert registry.get_registration("good_source").status == AdapterStatus.HEALTHY


def test_health_check_transitions_degraded_and_unavailable() -> None:
    def failing_handler(req: ConnectorRequest) -> ConnectorResponse:
        return ConnectorResponse(
            status_code=500,
            body="Internal Server Error",
        )

    transport = HttpTransport(request_handler=failing_handler, allow_local_urls=True)
    connector = GreenhouseConnector(board_token="flaky_board", transport=transport)
    adapter = CompanyCareersSourceAdapter(
        config=SourceAdapterConfig(source_name="flaky_source", source_type=SourceType.COMPANY_WEBSITE),
        connector=connector,
    )

    registry = SourceRegistry()
    registry.register(adapter)

    health_service = SourceHealthService(
        registry=registry,
        degraded_failure_threshold=2,
        unavailable_failure_threshold=4,
    )

    # 1st failure -> stays HEALTHY (or DEGRADED if configured, threshold is 2)
    res1 = health_service.check_source_health("flaky_source")
    assert res1.is_success is False
    assert res1.consecutive_failures == 1
    assert res1.status == AdapterStatus.HEALTHY

    # 2nd failure -> DEGRADED
    res2 = health_service.check_source_health("flaky_source")
    assert res2.is_success is False
    assert res2.consecutive_failures == 2
    assert res2.status == AdapterStatus.DEGRADED
    assert registry.get_registration("flaky_source").status == AdapterStatus.DEGRADED

    # 3rd failure -> stays DEGRADED
    res3 = health_service.check_source_health("flaky_source")
    assert res3.consecutive_failures == 3
    assert res3.status == AdapterStatus.DEGRADED

    # 4th failure -> UNAVAILABLE
    res4 = health_service.check_source_health("flaky_source")
    assert res4.consecutive_failures == 4
    assert res4.status == AdapterStatus.UNAVAILABLE
    assert registry.get_registration("flaky_source").status == AdapterStatus.UNAVAILABLE


def test_health_check_recovery_after_failure() -> None:
    status_code = 503

    def dynamic_handler(req: ConnectorRequest) -> ConnectorResponse:
        if status_code == 200:
            return ConnectorResponse(
                status_code=200,
                body=json.dumps({"jobs": []}),
                raw_data={"jobs": []},
            )
        return ConnectorResponse(status_code=503, body="Unavailable")

    transport = HttpTransport(request_handler=dynamic_handler, allow_local_urls=True)
    connector = GreenhouseConnector(board_token="recovering_board", transport=transport)
    adapter = CompanyCareersSourceAdapter(
        config=SourceAdapterConfig(source_name="recovering_source", source_type=SourceType.COMPANY_WEBSITE),
        connector=connector,
    )

    registry = SourceRegistry()
    registry.register(adapter)
    health_service = SourceHealthService(registry=registry, degraded_failure_threshold=1)

    # Fail -> DEGRADED
    res_fail = health_service.check_source_health("recovering_source")
    assert res_fail.is_success is False
    assert res_fail.status == AdapterStatus.DEGRADED

    # Recover -> HEALTHY
    status_code = 200
    res_ok = health_service.check_source_health("recovering_source")
    assert res_ok.is_success is True
    assert res_ok.status == AdapterStatus.HEALTHY
    assert res_ok.consecutive_failures == 0
    assert registry.get_registration("recovering_source").status == AdapterStatus.HEALTHY


def test_health_check_unregistered_source() -> None:
    registry = SourceRegistry()
    health_service = SourceHealthService(registry=registry)

    res = health_service.check_source_health("non_existent_source")
    assert res.is_success is False
    assert res.status == AdapterStatus.UNAVAILABLE
    assert "not registered" in str(res.error_message)


def test_check_all_sources() -> None:
    def ok_handler(req: ConnectorRequest) -> ConnectorResponse:
        return ConnectorResponse(status_code=200, body="[]", raw_data=[])

    transport = HttpTransport(request_handler=ok_handler, allow_local_urls=True)
    adapter1 = CompanyCareersSourceAdapter(
        config=SourceAdapterConfig(source_name="src_1", source_type=SourceType.COMPANY_WEBSITE),
    )
    adapter2 = CompanyCareersSourceAdapter(
        config=SourceAdapterConfig(source_name="src_2", source_type=SourceType.COMPANY_WEBSITE),
    )

    registry = SourceRegistry()
    registry.register(adapter1)
    registry.register(adapter2)

    health_service = SourceHealthService(registry=registry)
    results = health_service.check_all_sources()

    assert len(results) == 2
    assert all(r.is_success for r in results)
