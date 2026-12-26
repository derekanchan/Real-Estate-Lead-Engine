from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
import hashlib
from typing import Any, Mapping, Sequence
from uuid import UUID, uuid4

from app.domain.raw_document import DocumentType, RawDocument, SourceType


class IntakeStatus(Enum):
    """Status outcome of normalizing an external opportunity payload."""

    SUCCESS = "success"
    PARTIAL = "partial"
    INVALID = "invalid"
    DUPLICATE = "duplicate"
    SOURCE_UNAVAILABLE = "source_unavailable"


@dataclass(frozen=True, slots=True)
class SourceOpportunityPayload:
    """
    Immutable raw opportunity record directly received from an external SourceAdapter.
    Contains un-normalized external data and adapter metadata.
    Supports str, bytes, or mapping payloads.
    """

    source_type: SourceType
    source_name: str
    raw_payload: str | bytes | Mapping[str, Any]
    source_url: str | None = None
    external_id: str | None = None
    retrieved_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    source_metadata: tuple[tuple[str, Any], ...] = ()

    def __init__(
        self,
        source_type: SourceType,
        source_name: str,
        raw_payload: str | bytes | Mapping[str, Any],
        source_url: str | None = None,
        external_id: str | None = None,
        retrieved_at: datetime | None = None,
        source_metadata: Mapping[str, Any] | Sequence[tuple[str, Any]] = (),
    ) -> None:
        if not isinstance(source_type, SourceType):
            raise ValueError(f"source_type must be an instance of SourceType enum, got {type(source_type)}")
        if not source_name or not str(source_name).strip():
            raise ValueError("source_name must be a non-empty string.")

        # Defensive copy of metadata to immutable tuple
        if isinstance(source_metadata, Mapping):
            meta_tuple = tuple((str(k), v) for k, v in source_metadata.items())
        else:
            meta_tuple = tuple((str(k), v) for k, v in source_metadata)

        object.__setattr__(self, "source_type", source_type)
        object.__setattr__(self, "source_name", str(source_name).strip())
        object.__setattr__(self, "raw_payload", raw_payload)
        object.__setattr__(self, "source_url", str(source_url).strip() if source_url else None)
        object.__setattr__(self, "external_id", str(external_id).strip() if external_id else None)
        object.__setattr__(self, "retrieved_at", retrieved_at or datetime.now(timezone.utc))
        object.__setattr__(self, "source_metadata", meta_tuple)


@dataclass(frozen=True, slots=True)
class SourceProvenance:
    """
    Immutable audit record tracking origin, integrity, and temporal attributes of an ingested opportunity.
    Calculates deterministic SHA-256 content hash solely from canonical normalized text.
    """

    source_type: SourceType
    source_name: str
    content_hash: str
    retrieved_at: datetime
    discovered_at: datetime | None = None
    ingested_at: datetime | None = None
    source_url: str | None = None
    external_id: str | None = None
    adapter_version: str = "1.0.0"

    @classmethod
    def create(
        cls,
        source_type: SourceType,
        source_name: str,
        raw_content: str,
        retrieved_at: datetime | None = None,
        discovered_at: datetime | None = None,
        ingested_at: datetime | None = None,
        source_url: str | None = None,
        external_id: str | None = None,
        adapter_version: str = "1.0.0",
    ) -> SourceProvenance:
        content_bytes = raw_content.encode("utf-8")
        content_hash = hashlib.sha256(content_bytes).hexdigest()
        t_retrieved = retrieved_at or datetime.now(timezone.utc)
        return cls(
            source_type=source_type,
            source_name=source_name,
            content_hash=content_hash,
            retrieved_at=t_retrieved,
            discovered_at=discovered_at or t_retrieved,
            ingested_at=ingested_at or datetime.now(timezone.utc),
            source_url=source_url,
            external_id=external_id,
            adapter_version=adapter_version,
        )


@dataclass(frozen=True, slots=True)
class NormalizedOpportunity:
    """
    Standardized domain representation of an ingested opportunity ready for evidence extraction.
    Strictly separates source taxonomy (source_type) from instance name (source_name)
    and maintains immutable provenance.
    """

    source_type: SourceType
    source_name: str
    raw_content: str
    provenance: SourceProvenance
    external_id: str | None = None
    source_url: str | None = None
    title: str | None = None
    company_name: str | None = None
    location_raw: str | None = None
    employment_type_raw: str | None = None
    published_at: datetime | None = None
    discovered_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    ingested_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    source_metadata: tuple[tuple[str, Any], ...] = ()
    id: UUID = field(default_factory=uuid4)

    def __post_init__(self) -> None:
        if not self.raw_content or not self.raw_content.strip():
            raise ValueError("raw_content must not be empty.")
        if not self.source_name or not self.source_name.strip():
            raise ValueError("source_name must not be empty.")

    def to_raw_document(self) -> RawDocument:
        """
        Bridge the normalized intake envelope into the existing internal RawDocument.
        """
        return RawDocument(
            id=self.id,
            source=self.source_type,
            document_type=DocumentType.JOB_POSTING,
            raw_content=self.raw_content,
            source_url=self.source_url,
            collected_at=self.ingested_at,
        )


@dataclass(frozen=True, slots=True)
class OpportunityIntakeResult:
    """
    Encapsulates the outcome of an opportunity normalization attempt.
    """

    status: IntakeStatus
    normalized_opportunity: NormalizedOpportunity | None = None
    raw_document: RawDocument | None = None
    validation_errors: tuple[str, ...] = ()
    is_partial: bool = False
