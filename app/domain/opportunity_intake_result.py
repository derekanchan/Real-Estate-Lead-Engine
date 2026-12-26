from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from uuid import UUID

from typing import TYPE_CHECKING

from app.domain.opportunity_identity import DeduplicationStatus, IdentityMatchType
from app.domain.opportunity_intake import IntakeStatus
from app.domain.opportunity_queue import DailyOpportunityQueue
from app.domain.opportunity_recommendation import Recommendation
from app.domain.raw_document import SourceType

if TYPE_CHECKING:
    from app.services.application_scope_evaluator import EvaluationStatus


@dataclass(frozen=True, slots=True)
class OrchestratedIntakeResult:
    """
    Immutable audit record representing the end-to-end outcome of a single
    opportunity ingestion attempt through the entire pipeline.
    """

    source_name: str
    source_type: SourceType
    intake_status: IntakeStatus
    deduplication_status: DeduplicationStatus
    identity_match_type: IdentityMatchType
    external_id: str | None = None
    source_url: str | None = None
    document_id: UUID | None = None
    canonical_opportunity_id: UUID | None = None
    evidence_count: int = 0
    evaluation_status: EvaluationStatus | None = None
    recommendation: Recommendation | None = None
    opportunity_score: float | None = None
    adaptive_score: float | None = None
    queue_eligible: bool = False
    errors: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    assessed_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    @property
    def is_duplicate(self) -> bool:
        return self.deduplication_status == DeduplicationStatus.DUPLICATE

    @property
    def is_new(self) -> bool:
        return self.deduplication_status == DeduplicationStatus.NEW

    @property
    def is_update(self) -> bool:
        return self.deduplication_status == DeduplicationStatus.UPDATE

    @property
    def is_merge_candidate(self) -> bool:
        return self.deduplication_status == DeduplicationStatus.MERGE_CANDIDATE

    @property
    def is_success(self) -> bool:
        return self.intake_status in (IntakeStatus.SUCCESS, IntakeStatus.PARTIAL) and not self.is_duplicate and len(self.errors) == 0


@dataclass(frozen=True, slots=True)
class IntakePipelineBatchSummary:
    """
    Immutable summary of a batch coordinator execution across an adapter or payload batch.
    """

    results: tuple[OrchestratedIntakeResult, ...]
    total_received: int
    new_count: int
    duplicate_count: int
    update_count: int
    merge_candidate_count: int
    invalid_count: int
    partial_count: int
    daily_queue: DailyOpportunityQueue | None = None
    duration_ms: float = 0.0
    cursor: str | None = None

    @classmethod
    def create(
        cls,
        results: tuple[OrchestratedIntakeResult, ...],
        daily_queue: DailyOpportunityQueue | None = None,
        duration_ms: float = 0.0,
        cursor: str | None = None,
    ) -> IntakePipelineBatchSummary:
        new_c = sum(1 for r in results if r.deduplication_status == DeduplicationStatus.NEW and r.intake_status != IntakeStatus.INVALID)
        dup_c = sum(1 for r in results if r.deduplication_status == DeduplicationStatus.DUPLICATE)
        upd_c = sum(1 for r in results if r.deduplication_status == DeduplicationStatus.UPDATE)
        merge_c = sum(1 for r in results if r.deduplication_status == DeduplicationStatus.MERGE_CANDIDATE)
        inv_c = sum(1 for r in results if r.intake_status == IntakeStatus.INVALID)
        part_c = sum(1 for r in results if r.intake_status == IntakeStatus.PARTIAL)

        return cls(
            results=results,
            total_received=len(results),
            new_count=new_c,
            duplicate_count=dup_c,
            update_count=upd_c,
            merge_candidate_count=merge_c,
            invalid_count=inv_c,
            partial_count=part_c,
            daily_queue=daily_queue,
            duration_ms=duration_ms,
            cursor=cursor,
        )
