from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Sequence
from uuid import UUID

from app.domain.raw_document import RawDocument, SourceType
from app.services.opportunity_identity import normalize_canonical_url


@dataclass(frozen=True, slots=True)
class ProposedDeletionCandidate:
    """Detailed record of an excess historical raw document candidate for future deletion."""
    raw_document_id: UUID
    source: str
    original_source_url: str | None
    normalized_url: str
    collected_at: datetime
    canonical_document_id: UUID
    linked_evidence_count: int
    linked_opportunity_count: int


@dataclass(frozen=True, slots=True)
class DuplicateGroupPlan:
    source: str
    normalized_url: str
    canonical_document_id: UUID
    canonical_collected_at: datetime
    canonical_evidence_count: int
    canonical_opportunity_count: int
    duplicate_document_ids: tuple[UUID, ...]
    duplicate_count: int
    evidence_count_total: int
    opportunity_count_total: int
    candidates: tuple[ProposedDeletionCandidate, ...]


@dataclass(frozen=True, slots=True)
class ProjectedCleanupState:
    projected_raw_documents: int
    projected_evidence: int
    projected_opportunities: int


@dataclass(frozen=True, slots=True)
class DeduplicationAuditReport:
    total_raw_documents: int
    distinct_logical_identities: int
    duplicate_groups_count: int
    excess_duplicate_rows_count: int
    null_source_url_count: int
    empty_source_url_count: int
    canonical_records_count: int
    canonical_records_in_deletion_set: int
    groups: tuple[DuplicateGroupPlan, ...]
    proposed_deletion_candidates: tuple[ProposedDeletionCandidate, ...]
    evidence_rows_affected: int
    opportunity_rows_affected: int
    canonical_evidence_protected: int
    canonical_opportunity_protected: int
    projected_state: ProjectedCleanupState
    is_dry_run: bool = True


class HistoricalDeduplicationPlanner:
    """
    Non-destructive planner and dry-run engine for historical RawDocument deduplication.
    Identifies duplicate groups, selects canonical records, and maps dependent records.
    """

    @classmethod
    def normalize_logical_identity(cls, source: str | SourceType, url: str | None) -> tuple[str, str] | None:
        if url is None:
            return None
        cleaned_url = str(url).strip()
        if not cleaned_url:
            return None

        src_str = source.value if isinstance(source, SourceType) else str(source).lower().strip()
        norm_url = normalize_canonical_url(cleaned_url)
        if not norm_url:
            return None
        return src_str, norm_url

    def plan_deduplication(
        self,
        raw_documents: Sequence[RawDocument | dict[str, Any]],
        evidence_records: Sequence[dict[str, Any]] | None = None,
        opportunity_records: Sequence[dict[str, Any]] | None = None,
    ) -> DeduplicationAuditReport:
        evidence_counts: dict[UUID, int] = defaultdict(int)
        for ev in (evidence_records or []):
            doc_id = ev.get("source_document_id") if isinstance(ev, dict) else getattr(ev, "source_document_id", None)
            if doc_id:
                evidence_counts[UUID(str(doc_id))] += 1

        opportunity_counts: dict[UUID, int] = defaultdict(int)
        for opp in (opportunity_records or []):
            doc_id = opp.get("source_document_id") if isinstance(opp, dict) else getattr(opp, "source_document_id", None)
            if doc_id:
                opportunity_counts[UUID(str(doc_id))] += 1

        grouped_docs: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
        null_count = 0
        empty_count = 0

        for item in raw_documents:
            if isinstance(item, RawDocument):
                d_id = item.id
                src = item.source.value
                url = item.source_url
                c_at = item.collected_at
            else:
                d_id = UUID(str(item["id"]))
                src = item.get("source", "company_website")
                url = item.get("source_url")
                c_at_raw = item.get("collected_at")
                c_at = datetime.fromisoformat(c_at_raw.replace("Z", "+00:00")) if isinstance(c_at_raw, str) else (c_at_raw or datetime.min)

            if url is None:
                null_count += 1
                continue
            if not str(url).strip():
                empty_count += 1
                continue

            identity = self.normalize_logical_identity(src, url)
            if identity is None:
                empty_count += 1
                continue

            grouped_docs[identity].append({
                "id": d_id,
                "source": src,
                "source_url": url,
                "collected_at": c_at,
            })

        duplicate_groups: list[DuplicateGroupPlan] = []
        all_deletion_candidates: list[ProposedDeletionCandidate] = []
        total_excess_rows = 0
        total_ev_affected = 0
        total_opp_affected = 0
        total_canonical_ev = 0
        total_canonical_opp = 0
        canonical_ids_set: set[UUID] = set()

        for (norm_src, norm_url), docs in grouped_docs.items():
            # Deterministic sort: earliest collected_at, tie-breaker: str(id) ASC
            docs.sort(key=lambda d: (d["collected_at"], str(d["id"])))

            canonical = docs[0]
            canonical_id = canonical["id"]
            canonical_ids_set.add(canonical_id)
            c_ev = evidence_counts[canonical_id]
            c_opp = opportunity_counts[canonical_id]
            total_canonical_ev += c_ev
            total_canonical_opp += c_opp

            if len(docs) <= 1:
                continue

            duplicates = docs[1:]
            dup_ids = tuple(d["id"] for d in duplicates)

            group_candidates: list[ProposedDeletionCandidate] = []
            ev_in_dups = 0
            opp_in_dups = 0

            for d in duplicates:
                d_id = d["id"]
                ev_cnt = evidence_counts[d_id]
                opp_cnt = opportunity_counts[d_id]
                ev_in_dups += ev_cnt
                opp_in_dups += opp_cnt

                cand = ProposedDeletionCandidate(
                    raw_document_id=d_id,
                    source=d["source"],
                    original_source_url=d["source_url"],
                    normalized_url=norm_url,
                    collected_at=d["collected_at"],
                    canonical_document_id=canonical_id,
                    linked_evidence_count=ev_cnt,
                    linked_opportunity_count=opp_cnt,
                )
                group_candidates.append(cand)
                all_deletion_candidates.append(cand)

            duplicate_groups.append(
                DuplicateGroupPlan(
                    source=norm_src,
                    normalized_url=norm_url,
                    canonical_document_id=canonical_id,
                    canonical_collected_at=canonical["collected_at"],
                    canonical_evidence_count=c_ev,
                    canonical_opportunity_count=c_opp,
                    duplicate_document_ids=dup_ids,
                    duplicate_count=len(duplicates),
                    evidence_count_total=ev_in_dups,
                    opportunity_count_total=opp_in_dups,
                    candidates=tuple(group_candidates),
                )
            )

            total_excess_rows += len(duplicates)
            total_ev_affected += ev_in_dups
            total_opp_affected += opp_in_dups

        # Check canonical protection invariant
        deletion_ids_set = set(c.raw_document_id for c in all_deletion_candidates)
        canonical_overlap = len(canonical_ids_set.intersection(deletion_ids_set))

        # Calculate projected post-cleanup state
        total_raw = len(raw_documents)
        total_evi = len(evidence_records or [])
        total_opp = len(opportunity_records or [])

        projected = ProjectedCleanupState(
            projected_raw_documents=total_raw - total_excess_rows,
            projected_evidence=total_evi - total_ev_affected,
            projected_opportunities=total_opp - total_opp_affected,
        )

        return DeduplicationAuditReport(
            total_raw_documents=total_raw,
            distinct_logical_identities=len(grouped_docs),
            duplicate_groups_count=len(duplicate_groups),
            excess_duplicate_rows_count=total_excess_rows,
            null_source_url_count=null_count,
            empty_source_url_count=empty_count,
            canonical_records_count=len(grouped_docs),
            canonical_records_in_deletion_set=canonical_overlap,
            groups=tuple(duplicate_groups),
            proposed_deletion_candidates=tuple(all_deletion_candidates),
            evidence_rows_affected=total_ev_affected,
            opportunity_rows_affected=total_opp_affected,
            canonical_evidence_protected=total_canonical_ev,
            canonical_opportunity_protected=total_canonical_opp,
            projected_state=projected,
            is_dry_run=True,
        )
