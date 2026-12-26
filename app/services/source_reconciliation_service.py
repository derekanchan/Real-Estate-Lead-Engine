from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Sequence

from app.domain.source_registry import AdapterStatus
from app.services.source_health_service import DiagnosticResult, SourceHealthService
from app.services.source_registry import SourceRegistry


@dataclass(frozen=True, slots=True)
class ReconciliationResult:
    """
    Immutable outcome of a single source recovery evaluation.
    """

    source_name: str
    previous_status: AdapterStatus
    new_status: AdapterStatus
    diagnostic_result: DiagnosticResult | None = None
    is_recovered: bool = False
    evaluated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


@dataclass(frozen=True, slots=True)
class ReconciliationSummary:
    """
    Aggregate summary of an automated source reconciliation cycle.
    """

    results: tuple[ReconciliationResult, ...]
    total_evaluated: int
    total_probed: int
    recovered_count: int
    remaining_unhealthy_count: int
    executed_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    @classmethod
    def create(
        cls,
        results: Sequence[ReconciliationResult],
        executed_at: datetime | None = None,
    ) -> ReconciliationSummary:
        res_tuple = tuple(results)
        total_eval = len(res_tuple)
        total_probed = sum(1 for r in res_tuple if r.diagnostic_result is not None)
        recovered = sum(1 for r in res_tuple if r.is_recovered)
        remaining_unhealthy = sum(
            1 for r in res_tuple if r.new_status in (AdapterStatus.DEGRADED, AdapterStatus.UNAVAILABLE)
        )

        return cls(
            results=res_tuple,
            total_evaluated=total_eval,
            total_probed=total_probed,
            recovered_count=recovered,
            remaining_unhealthy_count=remaining_unhealthy,
            executed_at=executed_at or datetime.now(timezone.utc),
        )


class SourceReconciliationService:
    """
    Operational recovery coordinator.
    Identifies registered sources in DEGRADED or UNAVAILABLE states and invokes
    the existing SourceHealthService to probe for connectivity recovery.
    Does NOT perform opportunity intake, scoring, ranking, or intelligence logic.
    """

    def __init__(
        self,
        registry: SourceRegistry,
        health_service: SourceHealthService,
    ) -> None:
        self._registry = registry
        self._health_service = health_service

    def reconcile_source(self, source_name: str) -> ReconciliationResult:
        """
        Evaluates and conditionally probes an individual source for health recovery.
        Healthy, enabled, or registered sources are skipped without probe overhead.
        """
        now = datetime.now(timezone.utc)
        registration = self._registry.get_registration(source_name)
        if registration is None:
            return ReconciliationResult(
                source_name=source_name,
                previous_status=AdapterStatus.UNAVAILABLE,
                new_status=AdapterStatus.UNAVAILABLE,
                diagnostic_result=None,
                is_recovered=False,
                evaluated_at=now,
            )

        previous_status = registration.status

        # If source is already healthy or in a non-failing configuration state, do not probe
        if previous_status not in (AdapterStatus.DEGRADED, AdapterStatus.UNAVAILABLE):
            return ReconciliationResult(
                source_name=source_name,
                previous_status=previous_status,
                new_status=previous_status,
                diagnostic_result=None,
                is_recovered=False,
                evaluated_at=now,
            )

        # Source is DEGRADED or UNAVAILABLE: invoke authoritative SourceHealthService
        diagnostic = self._health_service.check_source_health(source_name)

        # Read updated registration status after diagnostic evaluation
        updated_registration = self._registry.get_registration(source_name)
        new_status = updated_registration.status if updated_registration else previous_status
        is_recovered = (new_status == AdapterStatus.HEALTHY)

        return ReconciliationResult(
            source_name=source_name,
            previous_status=previous_status,
            new_status=new_status,
            diagnostic_result=diagnostic,
            is_recovered=is_recovered,
            evaluated_at=now,
        )

    def reconcile_unhealthy_sources(
        self,
        source_names: Sequence[str] | None = None,
    ) -> ReconciliationSummary:
        """
        Batch-reconciles all unhealthy (DEGRADED / UNAVAILABLE) sources or a targeted subset.
        """
        now = datetime.now(timezone.utc)

        if source_names is not None:
            target_names = tuple(source_names)
        else:
            all_regs = self._registry.list_registrations()
            target_names = tuple(
                r.source_name
                for r in all_regs
                if r.status in (AdapterStatus.DEGRADED, AdapterStatus.UNAVAILABLE)
            )

        results: list[ReconciliationResult] = []
        for name in target_names:
            res = self.reconcile_source(name)
            results.append(res)

        return ReconciliationSummary.create(results=results, executed_at=now)
