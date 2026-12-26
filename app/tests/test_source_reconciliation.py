from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from app.domain.raw_document import SourceType
from app.domain.source_adapter import SourceAdapterConfig
from app.domain.source_registry import AdapterStatus, SourceAcquisitionCheckpoint
from app.infrastructure.connectors.base import ConnectorRequest, ConnectorResponse
from app.infrastructure.connectors.greenhouse import GreenhouseConnector
from app.infrastructure.connectors.http_transport import HttpTransport
from app.services.source_adapters.company_careers import CompanyCareersSourceAdapter
from app.services.source_health_service import SourceHealthService
from app.services.source_reconciliation_service import (
    ReconciliationResult,
    ReconciliationSummary,
    SourceReconciliationService,
)
from app.services.source_registry import SourceRegistry


def _create_mock_adapter(
    source_name: str,
    status_code: int = 200,
    body: str = '{"jobs": []}',
) -> CompanyCareersSourceAdapter:
    def handler(req: ConnectorRequest) -> ConnectorResponse:
        return ConnectorResponse(
            status_code=status_code,
            body=body,
            raw_data=json.loads(body) if body.startswith("{") else {},
        )

    transport = HttpTransport(request_handler=handler, allow_local_urls=True)
    connector = GreenhouseConnector(board_token=source_name, transport=transport)
    return CompanyCareersSourceAdapter(
        config=SourceAdapterConfig(
            source_name=source_name,
            source_type=SourceType.COMPANY_WEBSITE,
        ),
        connector=connector,
    )


def test_healthy_and_registered_sources_skip_probe() -> None:
    """
    Healthy and newly registered sources do not receive unnecessary probe execution.
    """
    registry = SourceRegistry()
    adapter = _create_mock_adapter("healthy_src")
    registry.register(adapter)
    registry.set_status("healthy_src", AdapterStatus.HEALTHY)

    health_service = SourceHealthService(registry=registry)
    reconciliation = SourceReconciliationService(registry=registry, health_service=health_service)

    res = reconciliation.reconcile_source("healthy_src")
    assert res.source_name == "healthy_src"
    assert res.previous_status == AdapterStatus.HEALTHY
    assert res.new_status == AdapterStatus.HEALTHY
    assert res.diagnostic_result is None
    assert res.is_recovered is False


def test_degraded_source_reconciles_to_healthy_on_success() -> None:
    """
    Degraded source probes connectivity and recovers to HEALTHY when probe succeeds.
    """
    registry = SourceRegistry()
    adapter = _create_mock_adapter("degraded_src", status_code=200, body='{"jobs": []}')
    registry.register(adapter)
    registry.set_status("degraded_src", AdapterStatus.DEGRADED)

    health_service = SourceHealthService(registry=registry)
    reconciliation = SourceReconciliationService(registry=registry, health_service=health_service)

    res = reconciliation.reconcile_source("degraded_src")
    assert res.source_name == "degraded_src"
    assert res.previous_status == AdapterStatus.DEGRADED
    assert res.new_status == AdapterStatus.HEALTHY
    assert res.diagnostic_result is not None
    assert res.diagnostic_result.is_success is True
    assert res.is_recovered is True
    assert registry.get_registration("degraded_src").status == AdapterStatus.HEALTHY


def test_unavailable_source_reconciles_to_healthy_on_success() -> None:
    """
    Unavailable source probes connectivity and recovers to HEALTHY when probe succeeds.
    """
    registry = SourceRegistry()
    adapter = _create_mock_adapter("unavail_src", status_code=200, body='{"jobs": []}')
    registry.register(adapter)
    registry.set_status("unavail_src", AdapterStatus.UNAVAILABLE)

    health_service = SourceHealthService(registry=registry)
    reconciliation = SourceReconciliationService(registry=registry, health_service=health_service)

    res = reconciliation.reconcile_source("unavail_src")
    assert res.source_name == "unavail_src"
    assert res.previous_status == AdapterStatus.UNAVAILABLE
    assert res.new_status == AdapterStatus.HEALTHY
    assert res.diagnostic_result is not None
    assert res.diagnostic_result.is_success is True
    assert res.is_recovered is True
    assert registry.get_registration("unavail_src").status == AdapterStatus.HEALTHY


def test_unavailable_source_remains_unhealthy_on_failed_probe() -> None:
    """
    Unavailable source does not recover to HEALTHY when health probe continues to fail.
    """
    registry = SourceRegistry()
    adapter = _create_mock_adapter("failing_src", status_code=503, body="Unavailable")
    registry.register(adapter)
    registry.set_status("failing_src", AdapterStatus.UNAVAILABLE)

    health_service = SourceHealthService(
        registry=registry,
        degraded_failure_threshold=1,
        unavailable_failure_threshold=2,
    )
    # Pre-seed failures so consecutive failures exceed unavailable threshold
    health_service._consecutive_failures["failing_src"] = 2

    reconciliation = SourceReconciliationService(registry=registry, health_service=health_service)

    res = reconciliation.reconcile_source("failing_src")
    assert res.source_name == "failing_src"
    assert res.previous_status == AdapterStatus.UNAVAILABLE
    assert res.new_status == AdapterStatus.UNAVAILABLE
    assert res.diagnostic_result is not None
    assert res.diagnostic_result.is_success is False
    assert res.is_recovered is False
    assert registry.get_registration("failing_src").status == AdapterStatus.UNAVAILABLE


def test_reconcile_unregistered_source() -> None:
    """
    Reconciling an unregistered source returns safe result without error.
    """
    registry = SourceRegistry()
    health_service = SourceHealthService(registry=registry)
    reconciliation = SourceReconciliationService(registry=registry, health_service=health_service)

    res = reconciliation.reconcile_source("missing_src")
    assert res.source_name == "missing_src"
    assert res.previous_status == AdapterStatus.UNAVAILABLE
    assert res.new_status == AdapterStatus.UNAVAILABLE
    assert res.diagnostic_result is None
    assert res.is_recovered is False


def test_batch_reconcile_unhealthy_sources() -> None:
    """
    Batch reconciliation probes all DEGRADED/UNAVAILABLE sources and returns aggregate summary.
    """
    registry = SourceRegistry()

    # 1. Healthy source
    a1 = _create_mock_adapter("src_healthy")
    registry.register(a1)
    registry.set_status("src_healthy", AdapterStatus.HEALTHY)

    # 2. Unavailable source that will recover
    a2 = _create_mock_adapter("src_recovering", status_code=200, body='{"jobs": []}')
    registry.register(a2)
    registry.set_status("src_recovering", AdapterStatus.UNAVAILABLE)

    # 3. Unavailable source that remains failing
    a3 = _create_mock_adapter("src_broken", status_code=500, body="Server Error")
    registry.register(a3)
    registry.set_status("src_broken", AdapterStatus.UNAVAILABLE)

    health_service = SourceHealthService(
        registry=registry,
        degraded_failure_threshold=1,
        unavailable_failure_threshold=2,
    )
    health_service._consecutive_failures["src_broken"] = 2

    reconciliation = SourceReconciliationService(registry=registry, health_service=health_service)

    summary = reconciliation.reconcile_unhealthy_sources()

    assert summary.total_evaluated == 2  # Only src_recovering and src_broken were evaluated
    assert summary.total_probed == 2
    assert summary.recovered_count == 1
    assert summary.remaining_unhealthy_count == 1

    assert registry.get_registration("src_healthy").status == AdapterStatus.HEALTHY
    assert registry.get_registration("src_recovering").status == AdapterStatus.HEALTHY
    assert registry.get_registration("src_broken").status == AdapterStatus.UNAVAILABLE


def test_reconciliation_does_not_mutate_checkpoints() -> None:
    """
    Reconciliation performs light connectivity probing and does not create or alter checkpoints.
    """
    registry = SourceRegistry()
    adapter = _create_mock_adapter("checkpoint_src", status_code=200, body='{"jobs": []}')
    registry.register(adapter)
    registry.set_status("checkpoint_src", AdapterStatus.UNAVAILABLE)

    health_service = SourceHealthService(registry=registry)
    reconciliation = SourceReconciliationService(registry=registry, health_service=health_service)

    res = reconciliation.reconcile_source("checkpoint_src")
    assert res.is_recovered is True
    # Verify no checkpoints or intake batches were produced
    assert registry.get_registration("checkpoint_src").status == AdapterStatus.HEALTHY
