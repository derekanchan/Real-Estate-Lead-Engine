from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Mapping, Sequence

from app.domain.opportunity_intake_result import IntakePipelineBatchSummary
from app.domain.raw_document import SourceType


class AdapterStatus(Enum):
    """
    Lifecycle and operational health state of a registered source adapter.
    Explicitly distinguishes configuration state from runtime health.
    """

    # Lifecycle / Configuration State
    REGISTERED = "registered"
    ENABLED = "enabled"
    DISABLED = "disabled"

    # Operational Health State
    HEALTHY = "healthy"
    DEGRADED = "degraded"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True, slots=True)
class SourceRegistration:
    """
    Immutable domain representation of a registered source adapter.
    Contains metadata and lifecycle state without storing secrets or credentials.
    """

    source_name: str
    source_type: SourceType
    adapter_version: str = "1.0.0"
    status: AdapterStatus = AdapterStatus.REGISTERED
    enabled: bool = True
    metadata: tuple[tuple[str, Any], ...] = ()
    registered_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def __init__(
        self,
        source_name: str,
        source_type: SourceType,
        adapter_version: str = "1.0.0",
        status: AdapterStatus = AdapterStatus.REGISTERED,
        enabled: bool = True,
        metadata: Mapping[str, Any] | Sequence[tuple[str, Any]] = (),
        registered_at: datetime | None = None,
    ) -> None:
        if not source_name or not str(source_name).strip():
            raise ValueError("source_name must be a non-empty string.")
        if not isinstance(source_type, SourceType):
            raise ValueError(f"source_type must be an instance of SourceType enum, got {type(source_type)}")
        if not isinstance(status, AdapterStatus):
            raise ValueError(f"status must be an instance of AdapterStatus enum, got {type(status)}")

        if isinstance(metadata, Mapping):
            meta_tuple = tuple((str(k), v) for k, v in metadata.items())
        else:
            meta_tuple = tuple((str(k), v) for k, v in metadata)

        object.__setattr__(self, "source_name", str(source_name).strip())
        object.__setattr__(self, "source_type", source_type)
        object.__setattr__(self, "adapter_version", str(adapter_version).strip())
        object.__setattr__(self, "status", status)
        object.__setattr__(self, "enabled", bool(enabled))
        object.__setattr__(self, "metadata", meta_tuple)
        object.__setattr__(
            self,
            "registered_at",
            registered_at if registered_at is not None else datetime.now(timezone.utc),
        )


@dataclass(frozen=True, slots=True)
class SourceAcquisitionCheckpoint:
    """
    Immutable representation of an adapter's acquisition progress and temporal state.
    Deterministic, in-memory, suitable for future persistence.
    """

    source_name: str
    last_successful_retrieval_at: datetime | None = None
    last_attempted_retrieval_at: datetime | None = None
    cursor: str | None = None
    records_retrieved_last_run: int = 0

    def __post_init__(self) -> None:
        if not self.source_name or not str(self.source_name).strip():
            raise ValueError("source_name must be a non-empty string.")
        if self.records_retrieved_last_run < 0:
            raise ValueError("records_retrieved_last_run cannot be negative.")


@dataclass(frozen=True, slots=True)
class AcquisitionBatchReport:
    """
    Immutable audit summary for a single source acquisition cycle.
    """

    source_name: str
    status: AdapterStatus
    attempted_count: int = 0
    retrieved_count: int = 0
    intake_batch_summary: IntakePipelineBatchSummary | None = None
    checkpoint_advanced: bool = False
    checkpoint: SourceAcquisitionCheckpoint | None = None
    errors: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    executed_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    @property
    def is_successful(self) -> bool:
        return self.status in (AdapterStatus.HEALTHY, AdapterStatus.DEGRADED) and len(self.errors) == 0


@dataclass(frozen=True, slots=True)
class ControlledAcquisitionSummary:
    """
    Immutable aggregate report for a multi-source acquisition cycle across all enabled adapters.
    """

    reports: tuple[AcquisitionBatchReport, ...]
    total_sources_attempted: int
    successful_sources: int
    degraded_sources: int
    failed_sources: int
    total_records_retrieved: int
    executed_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    @classmethod
    def create(
        cls,
        reports: Sequence[AcquisitionBatchReport],
        executed_at: datetime | None = None,
    ) -> ControlledAcquisitionSummary:
        rep_tuple = tuple(reports)
        total_att = len(rep_tuple)
        succ = sum(1 for r in rep_tuple if r.status == AdapterStatus.HEALTHY)
        deg = sum(1 for r in rep_tuple if r.status == AdapterStatus.DEGRADED)
        failed = sum(1 for r in rep_tuple if r.status in (AdapterStatus.UNAVAILABLE, AdapterStatus.DISABLED) or len(r.errors) > 0)
        tot_records = sum(r.retrieved_count for r in rep_tuple)

        return cls(
            reports=rep_tuple,
            total_sources_attempted=total_att,
            successful_sources=succ,
            degraded_sources=deg,
            failed_sources=failed,
            total_records_retrieved=tot_records,
            executed_at=executed_at if executed_at is not None else datetime.now(timezone.utc),
        )
