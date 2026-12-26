from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping

from app.domain.source_registry import AdapterStatus
from app.infrastructure.connectors.base import ConnectorStatus
from app.services.source_registry import SourceRegistry


@dataclass(frozen=True, slots=True)
class DiagnosticResult:
    """
    Result of a lightweight operational connectivity diagnostic check on a source.
    Contains no opportunity data, pipeline scoring, or deduplication artifacts.
    """
    source_name: str
    status: AdapterStatus
    is_success: bool
    latency_ms: float
    error_message: str | None
    checked_at: datetime
    consecutive_failures: int = 0


class SourceHealthService:
    """
    Service providing operational connectivity diagnostics and deterministic
    health lifecycle state transitions (HEALTHY, DEGRADED, UNAVAILABLE) without
    triggering the full opportunity acquisition or intelligence pipeline.
    """

    def __init__(
        self,
        registry: SourceRegistry,
        degraded_failure_threshold: int = 2,
        unavailable_failure_threshold: int = 4,
    ) -> None:
        self._registry = registry
        self._degraded_threshold = max(1, degraded_failure_threshold)
        self._unavailable_threshold = max(self._degraded_threshold + 1, unavailable_failure_threshold)
        self._consecutive_failures: dict[str, int] = {}

    def get_consecutive_failures(self, source_name: str) -> int:
        return self._consecutive_failures.get(source_name, 0)

    def check_source_health(self, source_name: str) -> DiagnosticResult:
        """
        Executes a lightweight diagnostic check on the source without ingesting opportunities.
        Updates the authoritative SourceRegistry adapter lifecycle status.
        """
        adapter = self._registry.get(source_name)
        if not adapter:
            return DiagnosticResult(
                source_name=source_name,
                status=AdapterStatus.UNAVAILABLE,
                is_success=False,
                latency_ms=0.0,
                error_message=f"Source '{source_name}' is not registered.",
                checked_at=datetime.now(timezone.utc),
                consecutive_failures=self.get_consecutive_failures(source_name),
            )

        start_time = time.perf_counter()
        now = datetime.now(timezone.utc)
        error_msg: str | None = None
        is_success = False

        try:
            # Check if adapter has an underlying connector
            connector = getattr(adapter, "_connector", None)
            if connector is not None and hasattr(connector, "fetch_raw"):
                # Lightweight probe with limit=1
                fetch_res = connector.fetch_raw(limit=1)
                if fetch_res.status == ConnectorStatus.SUCCESS:
                    is_success = True
                else:
                    is_success = False
                    error_msg = "; ".join(fetch_res.errors) if fetch_res.errors else f"Connector returned status {fetch_res.status.value}"
            else:
                # Fallback for manual or in-memory adapters: probe fetch_opportunities(limit=1)
                adapter.fetch_opportunities(limit=1)
                is_success = True
        except Exception as exc:
            is_success = False
            error_msg = str(exc)

        latency_ms = (time.perf_counter() - start_time) * 1000.0

        if is_success:
            self._consecutive_failures[source_name] = 0
            new_status = AdapterStatus.HEALTHY
        else:
            failures = self._consecutive_failures.get(source_name, 0) + 1
            self._consecutive_failures[source_name] = failures

            if failures >= self._unavailable_threshold:
                new_status = AdapterStatus.UNAVAILABLE
            elif failures >= self._degraded_threshold:
                new_status = AdapterStatus.DEGRADED
            else:
                # Under degraded threshold, retain existing or set DEGRADED
                new_status = AdapterStatus.DEGRADED if failures > 1 else AdapterStatus.HEALTHY

        # Update authoritative registry state
        self._registry.set_status(source_name, new_status)

        return DiagnosticResult(
            source_name=source_name,
            status=new_status,
            is_success=is_success,
            latency_ms=latency_ms,
            error_message=error_msg,
            checked_at=now,
            consecutive_failures=self._consecutive_failures.get(source_name, 0),
        )

    def check_all_sources(self) -> tuple[DiagnosticResult, ...]:
        """
        Runs diagnostic probes across all registered sources.
        """
        registrations = self._registry.list_registrations()
        results: list[DiagnosticResult] = []
        for reg in registrations:
            res = self.check_source_health(reg.source_name)
            results.append(res)
        return tuple(results)
