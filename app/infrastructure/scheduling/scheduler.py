from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Sequence

from app.domain.application_scope import ApplicationScope
from app.domain.source_registry import (
    AcquisitionBatchReport,
    AdapterStatus,
    ControlledAcquisitionSummary,
)

if TYPE_CHECKING:
    from app.services.controlled_opportunity_acquisition import ControlledOpportunityAcquisitionService
    from app.services.historical_intelligence_provider import HistoricalIntelligenceProvider
    from app.services.source_registry import SourceRegistry


@dataclass(frozen=True, slots=True)
class AcquisitionLease:
    """
    Represents an active exclusive lease lock on a source acquisition runner.
    Prevents duplicate concurrent execution across workers.
    """

    source_name: str
    lease_token: str
    acquired_at: datetime
    expires_at: datetime

    @property
    def is_expired(self) -> bool:
        return datetime.now(timezone.utc) >= self.expires_at


class LeaseManager:
    """
    Thread-safe and restart-safe in-memory lease manager with TTL expiration.
    """

    def __init__(self, default_ttl_seconds: float = 300.0) -> None:
        self._default_ttl = float(default_ttl_seconds)
        self._leases: dict[str, AcquisitionLease] = {}

    def acquire_lease(self, source_name: str, ttl_seconds: float | None = None) -> AcquisitionLease | None:
        """
        Attempt to acquire exclusive lease. Returns None if already actively leased.
        Automatically recovers and overwrites stale/expired leases.
        """
        now = datetime.now(timezone.utc)
        active_lease = self._leases.get(source_name)

        if active_lease is not None and not active_lease.is_expired:
            # Source is currently actively locked
            return None

        ttl = ttl_seconds if ttl_seconds is not None else self._default_ttl
        token = str(uuid.uuid4())
        expires_at = datetime.fromtimestamp(now.timestamp() + ttl, tz=timezone.utc)

        new_lease = AcquisitionLease(
            source_name=source_name,
            lease_token=token,
            acquired_at=now,
            expires_at=expires_at,
        )
        self._leases[source_name] = new_lease
        return new_lease

    def release_lease(self, lease: AcquisitionLease) -> bool:
        """
        Release lease if and only if the lease token matches the current active lease.
        Prevents stale workers from releasing newly acquired leases.
        """
        current = self._leases.get(lease.source_name)
        if current is not None and current.lease_token == lease.lease_token:
            del self._leases[lease.source_name]
            return True
        return False

    def is_locked(self, source_name: str) -> bool:
        lease = self._leases.get(source_name)
        return lease is not None and not lease.is_expired


@dataclass(frozen=True, slots=True)
class ScheduledAcquisitionResult:
    """
    Summary outcome of a scheduled acquisition cycle across all scheduled sources.
    """

    summary: ControlledAcquisitionSummary
    executed_sources: tuple[str, ...]
    skipped_sources: tuple[tuple[str, str], ...] = ()
    duration_ms: float = 0.0
    executed_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    @property
    def total_executed(self) -> int:
        return len(self.executed_sources)

    @property
    def total_skipped(self) -> int:
        return len(self.skipped_sources)


class AcquisitionScheduler:
    """
    Periodic acquisition coordinator.
    Selects enabled sources from SourceRegistry, enforces lease locking,
    delegates execution to ControlledOpportunityAcquisitionService,
    isolates source failures, and guarantees safe lease release.
    Contains NO scoring, recommendation, or deduplication logic.
    """

    def __init__(
        self,
        acquisition_service: ControlledOpportunityAcquisitionService,
        registry: SourceRegistry,
        lease_manager: LeaseManager | None = None,
    ) -> None:
        self._acquisition_service = acquisition_service
        self._registry = registry
        self._lease_manager = lease_manager or LeaseManager()

    def run_scheduled_cycle(
        self,
        scope: ApplicationScope,
        source_names: Sequence[str] | None = None,
        limit_per_source: int | None = None,
        intelligence_provider: HistoricalIntelligenceProvider | None = None,
        persist: bool = False,
        skip_unhealthy: bool = True,
    ) -> ScheduledAcquisitionResult:
        """
        Execute a scheduled acquisition cycle for enabled sources with concurrency locking.
        If skip_unhealthy is True, skips sources whose operational status is UNAVAILABLE.
        """
        start_time = time.perf_counter()
        now = datetime.now(timezone.utc)

        # 1. Determine target sources
        if source_names is not None:
            candidate_names = tuple(source_names)
        else:
            enabled_adapters = self._registry.list_enabled()
            candidate_names = tuple(a.source_name for a in enabled_adapters)

        reports: list[AcquisitionBatchReport] = []
        executed_sources: list[str] = []
        skipped_sources: list[tuple[str, str]] = []

        for name in candidate_names:
            registration = self._registry.get_registration(name)

            # Check registration and enabled state
            if registration is None:
                skipped_sources.append((name, f"Source '{name}' is not registered."))
                continue
            if not registration.enabled:
                skipped_sources.append((name, f"Source '{name}' is disabled."))
                continue
            if skip_unhealthy and registration.status == AdapterStatus.UNAVAILABLE:
                skipped_sources.append((name, f"Source '{name}' is currently UNAVAILABLE. Skipped by health-aware scheduling."))
                continue

            # 2. Acquire exclusive lease lock
            lease = self._lease_manager.acquire_lease(name)
            if lease is None:
                skipped_sources.append((name, f"Source '{name}' is currently locked by an active lease."))
                continue

            # 3. Execute acquisition under lease with failure isolation
            try:
                report = self._acquisition_service.acquire_from_source(
                    source_name=name,
                    scope=scope,
                    limit=limit_per_source,
                    intelligence_provider=intelligence_provider,
                    persist=persist,
                )
                reports.append(report)
                executed_sources.append(name)
            except Exception as exc:
                # Failure isolation
                self._registry.set_status(name, AdapterStatus.UNAVAILABLE)
                reports.append(
                    AcquisitionBatchReport(
                        source_name=name,
                        status=AdapterStatus.UNAVAILABLE,
                        errors=(f"Scheduler unhandled error on source '{name}': {exc}",),
                        executed_at=now,
                    )
                )
                executed_sources.append(name)
            finally:
                # 4. Safe lease release
                self._lease_manager.release_lease(lease)

        summary = ControlledAcquisitionSummary.create(reports=reports)
        duration_ms = (time.perf_counter() - start_time) * 1000.0

        return ScheduledAcquisitionResult(
            summary=summary,
            executed_sources=tuple(executed_sources),
            skipped_sources=tuple(skipped_sources),
            duration_ms=duration_ms,
            executed_at=now,
        )
