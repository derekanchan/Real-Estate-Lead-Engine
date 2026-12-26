from __future__ import annotations

import time
from datetime import datetime, timezone

import pytest

from app.domain.application_scope import ApplicationScope
from app.domain.opportunity_intake import IntakeStatus, SourceOpportunityPayload
from app.domain.raw_document import SourceType
from app.domain.source_adapter import SourceAdapterConfig, SourceAdapterResult
from app.domain.source_registry import AdapterStatus, SourceRegistration
from app.infrastructure.scheduling.scheduler import (
    AcquisitionLease,
    AcquisitionScheduler,
    LeaseManager,
)
from app.services.controlled_opportunity_acquisition import (
    ControlledOpportunityAcquisitionService,
)
from app.services.source_adapters.company_careers import CompanyCareersSourceAdapter
from app.services.source_registry import SourceRegistry


class DummyAdapter:
    def __init__(self, name: str, payloads=None, should_fail: bool = False) -> None:
        self._name = name
        self._payloads = payloads or []
        self._should_fail = should_fail
        self._config = SourceAdapterConfig(source_name=name, source_type=SourceType.COMPANY_WEBSITE)

    @property
    def source_name(self) -> str:
        return self._name

    @property
    def source_type(self) -> SourceType:
        return SourceType.COMPANY_WEBSITE

    @property
    def adapter_version(self) -> str:
        return "1.0.0"

    def fetch_opportunities(self, since: datetime | None = None, limit: int | None = None):
        return tuple(self._payloads)

    def fetch_with_result(self, since: datetime | None = None, limit: int | None = None, cursor: str | None = None) -> SourceAdapterResult:
        if self._should_fail:
            raise RuntimeError(f"Simulated network outage for {self._name}")
        return SourceAdapterResult(
            source_name=self.source_name,
            source_type=self.source_type,
            adapter_version=self.adapter_version,
            status=IntakeStatus.SUCCESS,
            payloads=tuple(self._payloads),
        )


from app.domain.application_scope import (
    ApplicationScope,
    LocationType,
    PriorityStrategy,
    WorkArrangement,
)


def _build_test_scope() -> ApplicationScope:
    return ApplicationScope(
        accepted_arrangements=frozenset({WorkArrangement.CONTRACT, WorkArrangement.PERMANENT}),
        accepted_locations=frozenset({LocationType.REMOTE}),
        daily_opportunity_target=5,
        priority_strategy=PriorityStrategy.BALANCED,
    )


def test_lease_manager_acquire_and_release() -> None:
    manager = LeaseManager(default_ttl_seconds=10.0)
    lease = manager.acquire_lease("source_a")
    assert lease is not None
    assert lease.source_name == "source_a"
    assert manager.is_locked("source_a")

    # Second acquisition should fail while active
    lease2 = manager.acquire_lease("source_a")
    assert lease2 is None

    # Release lease
    released = manager.release_lease(lease)
    assert released is True
    assert not manager.is_locked("source_a")


def test_lease_manager_prevents_stale_token_release() -> None:
    manager = LeaseManager(default_ttl_seconds=10.0)
    lease1 = manager.acquire_lease("source_a")
    assert lease1 is not None

    # Simulate fake or old lease with different token
    stale_lease = AcquisitionLease(
        source_name="source_a",
        lease_token="stale_token_999",
        acquired_at=lease1.acquired_at,
        expires_at=lease1.expires_at,
    )
    released = manager.release_lease(stale_lease)
    assert released is False  # Stale worker cannot release active lease
    assert manager.is_locked("source_a")


def test_lease_manager_stale_lease_recovery() -> None:
    manager = LeaseManager(default_ttl_seconds=0.01)
    lease = manager.acquire_lease("source_a")
    assert lease is not None

    # Wait for TTL expiry
    time.sleep(0.02)
    assert lease.is_expired

    # New worker should successfully acquire lease over expired one
    new_lease = manager.acquire_lease("source_a")
    assert new_lease is not None
    assert new_lease.lease_token != lease.lease_token


def test_scheduler_executes_enabled_and_skips_disabled() -> None:
    registry = SourceRegistry()
    adapter_a = DummyAdapter(name="source_a")
    adapter_b = DummyAdapter(name="source_b")

    registry.register(adapter_a)
    registry.register(adapter_b)
    registry.disable("source_b")

    acq_service = ControlledOpportunityAcquisitionService(registry=registry)
    scheduler = AcquisitionScheduler(acquisition_service=acq_service, registry=registry)

    scope = _build_test_scope()
    # Default cycle: only enabled sources in registry are selected
    result_default = scheduler.run_scheduled_cycle(scope=scope)
    assert "source_a" in result_default.executed_sources
    assert "source_b" not in result_default.executed_sources
    assert result_default.total_executed == 1

    # Explicit list including disabled source
    result_explicit = scheduler.run_scheduled_cycle(scope=scope, source_names=["source_a", "source_b"])
    assert "source_a" in result_explicit.executed_sources
    assert "source_b" not in result_explicit.executed_sources
    assert any(name == "source_b" and "disabled" in msg for name, msg in result_explicit.skipped_sources)
    assert result_explicit.total_executed == 1


def test_scheduler_skips_currently_locked_sources() -> None:
    registry = SourceRegistry()
    adapter_a = DummyAdapter(name="source_a")
    registry.register(adapter_a)

    lease_manager = LeaseManager(default_ttl_seconds=60.0)
    # Simulate another worker holding the lease
    external_lease = lease_manager.acquire_lease("source_a")
    assert external_lease is not None

    acq_service = ControlledOpportunityAcquisitionService(registry=registry)
    scheduler = AcquisitionScheduler(
        acquisition_service=acq_service,
        registry=registry,
        lease_manager=lease_manager,
    )

    scope = _build_test_scope()
    result = scheduler.run_scheduled_cycle(scope=scope)

    assert "source_a" not in result.executed_sources
    assert any(name == "source_a" and "currently locked" in msg for name, msg in result.skipped_sources)
    assert result.total_executed == 0


def test_scheduler_isolates_source_failures() -> None:
    registry = SourceRegistry()
    failing_adapter = DummyAdapter(name="failing_source", should_fail=True)
    working_adapter = DummyAdapter(name="working_source", should_fail=False)

    registry.register(failing_adapter)
    registry.register(working_adapter)

    acq_service = ControlledOpportunityAcquisitionService(registry=registry)
    scheduler = AcquisitionScheduler(acquisition_service=acq_service, registry=registry)

    scope = _build_test_scope()
    result = scheduler.run_scheduled_cycle(scope=scope)

    # Both were attempted/executed, but failing_source reported UNAVAILABLE and working_source succeeded
    assert "failing_source" in result.executed_sources
    assert "working_source" in result.executed_sources

    report_failing = next(r for r in result.summary.reports if r.source_name == "failing_source")
    report_working = next(r for r in result.summary.reports if r.source_name == "working_source")

    assert report_failing.status == AdapterStatus.UNAVAILABLE
    assert report_working.status == AdapterStatus.HEALTHY
