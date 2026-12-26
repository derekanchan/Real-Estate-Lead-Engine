from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence

from app.domain.opportunity_intake import IntakeStatus, SourceOpportunityPayload
from app.domain.raw_document import SourceType


@dataclass(frozen=True, slots=True)
class SourceAdapterConfig:
    """
    Immutable configuration for a SourceAdapter instance.
    Contains no secrets, credentials, or live network endpoints.
    """

    source_name: str
    source_type: SourceType
    adapter_version: str = "1.0.0"
    enabled: bool = True
    metadata: tuple[tuple[str, Any], ...] = ()

    def __init__(
        self,
        source_name: str,
        source_type: SourceType,
        adapter_version: str = "1.0.0",
        enabled: bool = True,
        metadata: Mapping[str, Any] | Sequence[tuple[str, Any]] = (),
    ) -> None:
        if not isinstance(source_type, SourceType):
            raise ValueError(f"source_type must be an instance of SourceType enum, got {type(source_type)}")
        if not source_name or not str(source_name).strip():
            raise ValueError("source_name must be a non-empty string.")

        if isinstance(metadata, Mapping):
            meta_tuple = tuple((str(k), v) for k, v in metadata.items())
        else:
            meta_tuple = tuple((str(k), v) for k, v in metadata)

        object.__setattr__(self, "source_name", str(source_name).strip())
        object.__setattr__(self, "source_type", source_type)
        object.__setattr__(self, "adapter_version", str(adapter_version).strip())
        object.__setattr__(self, "enabled", bool(enabled))
        object.__setattr__(self, "metadata", meta_tuple)


@dataclass(frozen=True, slots=True)
class SourceAdapterResult:
    """
    Deterministic result container for an adapter fetch operation.
    """

    source_name: str
    source_type: SourceType
    adapter_version: str
    status: IntakeStatus
    payloads: tuple[SourceOpportunityPayload, ...]
    cursor: str | None = None
    retrieved_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    errors: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()

    @property
    def payload_count(self) -> int:
        return len(self.payloads)
