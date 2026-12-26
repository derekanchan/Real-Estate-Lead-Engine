from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from uuid import UUID, uuid4

from app.domain.raw_document import SourceType


class IdentityMatchType(Enum):
    """Hierarchy of identity matching mechanisms."""

    SOURCE_EXTERNAL_ID = "source_external_id"
    CANONICAL_URL = "canonical_url"
    CONTENT_HASH = "content_hash"
    CANONICAL_FINGERPRINT = "canonical_fingerprint"
    NONE = "none"


class DeduplicationStatus(Enum):
    """Classification of an incoming record against existing opportunities."""

    NEW = "new"
    DUPLICATE = "duplicate"
    MERGE_CANDIDATE = "merge_candidate"
    UPDATE = "update"


@dataclass(frozen=True, slots=True)
class OpportunityIdentity:
    """
    Immutable identity representation of an opportunity record.
    Tracks canonical opportunity ID, source identity, external ID, canonical URL,
    canonical content hash, and canonical fingerprint.
    """

    canonical_opportunity_id: UUID
    source_name: str
    source_type: SourceType
    content_hash: str
    canonical_fingerprint: str
    external_id: str | None = None
    canonical_url: str | None = None
    document_id: UUID | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def __post_init__(self) -> None:
        if not self.source_name or not self.source_name.strip():
            raise ValueError("source_name must be a non-empty string.")
        if not self.content_hash or not self.content_hash.strip():
            raise ValueError("content_hash must be a non-empty string.")
        if not self.canonical_fingerprint or not self.canonical_fingerprint.strip():
            raise ValueError("canonical_fingerprint must be a non-empty string.")


@dataclass(frozen=True, slots=True)
class DeduplicationDecision:
    """
    Immutable result of evaluating an incoming opportunity against existing identities.
    Provides deterministic, explainable classification and matched context.
    """

    status: DeduplicationStatus
    canonical_opportunity_id: UUID
    match_type: IdentityMatchType
    confidence: float
    reason: str
    matched_source_name: str | None = None
    matched_external_id: str | None = None
    matched_document_id: UUID | None = None

    def __post_init__(self) -> None:
        if not (0.0 <= self.confidence <= 1.0):
            raise ValueError(f"confidence must be between 0.0 and 1.0, got {self.confidence}")

    @property
    def is_duplicate(self) -> bool:
        return self.status == DeduplicationStatus.DUPLICATE

    @property
    def is_new(self) -> bool:
        return self.status == DeduplicationStatus.NEW

    @property
    def is_update(self) -> bool:
        return self.status == DeduplicationStatus.UPDATE

    @property
    def is_merge_candidate(self) -> bool:
        return self.status == DeduplicationStatus.MERGE_CANDIDATE


@dataclass(frozen=True, slots=True)
class CanonicalOpportunity:
    """
    Immutable representation of a canonical job opportunity across potentially
    multiple source document records and versions.
    """

    id: UUID
    canonical_fingerprint: str
    source_identities: tuple[OpportunityIdentity, ...] = ()
    primary_title: str | None = None
    primary_company: str | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
