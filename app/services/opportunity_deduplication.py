from __future__ import annotations

from typing import Sequence
from uuid import UUID, uuid4

from app.domain.opportunity_identity import (
    DeduplicationDecision,
    DeduplicationStatus,
    IdentityMatchType,
    OpportunityIdentity,
)
from app.domain.opportunity_intake import NormalizedOpportunity
from app.services.opportunity_identity import (
    compute_canonical_fingerprint,
    normalize_canonical_url,
)


class OpportunityDeduplicationService:
    """
    Deterministic identity evaluation and deduplication service.
    Implements a strict priority hierarchy to classify incoming opportunities
    as NEW, DUPLICATE, UPDATE, or MERGE_CANDIDATE.
    """

    def build_identity(
        self,
        normalized: NormalizedOpportunity,
        canonical_opportunity_id: UUID | None = None,
    ) -> OpportunityIdentity:
        """
        Construct an OpportunityIdentity record from a normalized opportunity.
        """
        canonical_url = normalize_canonical_url(normalized.source_url)
        content_hash = normalized.provenance.content_hash
        fingerprint = compute_canonical_fingerprint(
            title=normalized.title,
            company=normalized.company_name,
            location=normalized.location_raw,
            employment_type=normalized.employment_type_raw,
        )

        return OpportunityIdentity(
            canonical_opportunity_id=canonical_opportunity_id or uuid4(),
            source_name=normalized.source_name,
            source_type=normalized.source_type,
            content_hash=content_hash,
            canonical_fingerprint=fingerprint,
            external_id=normalized.external_id,
            canonical_url=canonical_url,
            document_id=normalized.id,
            created_at=normalized.ingested_at,
            updated_at=normalized.ingested_at,
        )

    def evaluate(
        self,
        normalized: NormalizedOpportunity,
        existing_identities: Sequence[OpportunityIdentity],
    ) -> DeduplicationDecision:
        """
        Evaluate an incoming normalized opportunity against existing identities in strict priority order:
        1. Exact Source Identity (source_name + external_id)
        2. Canonical URL Match
        3. Exact Content Hash Match
        4. Canonical Fingerprint Match
        5. No Match (NEW)
        """
        incoming_url = normalize_canonical_url(normalized.source_url)
        incoming_hash = normalized.provenance.content_hash
        incoming_fingerprint = compute_canonical_fingerprint(
            title=normalized.title,
            company=normalized.company_name,
            location=normalized.location_raw,
            employment_type=normalized.employment_type_raw,
        )

        # -------------------------------------------------------------
        # Level 1 — Exact Source Identity (source_name + external_id)
        # -------------------------------------------------------------
        if normalized.external_id:
            for existing in existing_identities:
                if (
                    existing.source_name == normalized.source_name
                    and existing.external_id
                    and existing.external_id == normalized.external_id
                ):
                    if existing.content_hash == incoming_hash:
                        return DeduplicationDecision(
                            status=DeduplicationStatus.DUPLICATE,
                            canonical_opportunity_id=existing.canonical_opportunity_id,
                            match_type=IdentityMatchType.SOURCE_EXTERNAL_ID,
                            confidence=1.0,
                            matched_source_name=existing.source_name,
                            matched_external_id=existing.external_id,
                            matched_document_id=existing.document_id,
                            reason=(
                                f"Exact match on source '{normalized.source_name}' "
                                f"and external ID '{normalized.external_id}'."
                            ),
                        )
                    else:
                        return DeduplicationDecision(
                            status=DeduplicationStatus.UPDATE,
                            canonical_opportunity_id=existing.canonical_opportunity_id,
                            match_type=IdentityMatchType.SOURCE_EXTERNAL_ID,
                            confidence=1.0,
                            matched_source_name=existing.source_name,
                            matched_external_id=existing.external_id,
                            matched_document_id=existing.document_id,
                            reason=(
                                f"Update detected for source '{normalized.source_name}' "
                                f"and external ID '{normalized.external_id}' with modified content."
                            ),
                        )

        # -------------------------------------------------------------
        # Level 2 — Canonical URL Match
        # -------------------------------------------------------------
        if incoming_url:
            for existing in existing_identities:
                if existing.canonical_url and existing.canonical_url == incoming_url:
                    if existing.content_hash == incoming_hash:
                        return DeduplicationDecision(
                            status=DeduplicationStatus.DUPLICATE,
                            canonical_opportunity_id=existing.canonical_opportunity_id,
                            match_type=IdentityMatchType.CANONICAL_URL,
                            confidence=0.98,
                            matched_source_name=existing.source_name,
                            matched_external_id=existing.external_id,
                            matched_document_id=existing.document_id,
                            reason=f"Exact match on canonical URL '{incoming_url}'.",
                        )
                    else:
                        return DeduplicationDecision(
                            status=DeduplicationStatus.UPDATE,
                            canonical_opportunity_id=existing.canonical_opportunity_id,
                            match_type=IdentityMatchType.CANONICAL_URL,
                            confidence=0.95,
                            matched_source_name=existing.source_name,
                            matched_external_id=existing.external_id,
                            matched_document_id=existing.document_id,
                            reason=f"Updated content detected on canonical URL '{incoming_url}'.",
                        )

        # -------------------------------------------------------------
        # Level 3 — Exact Content Hash Match
        # -------------------------------------------------------------
        for existing in existing_identities:
            if existing.content_hash == incoming_hash:
                return DeduplicationDecision(
                    status=DeduplicationStatus.DUPLICATE,
                    canonical_opportunity_id=existing.canonical_opportunity_id,
                    match_type=IdentityMatchType.CONTENT_HASH,
                    confidence=0.90,
                    matched_source_name=existing.source_name,
                    matched_external_id=existing.external_id,
                    matched_document_id=existing.document_id,
                    reason="Exact match on canonical content SHA-256 hash.",
                )

        # -------------------------------------------------------------
        # Level 4 — Deterministic Canonical Fingerprint Match
        # -------------------------------------------------------------
        if normalized.title and normalized.company_name:
            for existing in existing_identities:
                # Invariant: Same-source requisitions with different non-empty
                # external IDs must not match through Level-4 fingerprint fallback.
                if (
                    existing.source_name == normalized.source_name
                    and existing.external_id
                    and normalized.external_id
                    and existing.external_id.strip()
                    and normalized.external_id.strip()
                    and existing.external_id.strip() != normalized.external_id.strip()
                ):
                    continue

                if existing.canonical_fingerprint == incoming_fingerprint:
                    return DeduplicationDecision(
                        status=DeduplicationStatus.MERGE_CANDIDATE,
                        canonical_opportunity_id=existing.canonical_opportunity_id,
                        match_type=IdentityMatchType.CANONICAL_FINGERPRINT,
                        confidence=0.85,
                        matched_source_name=existing.source_name,
                        matched_external_id=existing.external_id,
                        matched_document_id=existing.document_id,
                        reason=(
                            f"Cross-source merge candidate matched on canonical fingerprint "
                            f"(title='{normalized.title}', company='{normalized.company_name}')."
                        ),
                    )

        # -------------------------------------------------------------
        # Level 5 — No Match (NEW)
        # -------------------------------------------------------------
        new_canonical_id = uuid4()
        return DeduplicationDecision(
            status=DeduplicationStatus.NEW,
            canonical_opportunity_id=new_canonical_id,
            match_type=IdentityMatchType.NONE,
            confidence=1.0,
            reason="No matching existing opportunity identity found.",
        )
