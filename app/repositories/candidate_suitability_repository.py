from __future__ import annotations

from datetime import datetime, timezone
import json
from typing import Any, Mapping, Sequence
from uuid import UUID, uuid4

from supabase import Client

from app.core.database import get_supabase_client
from app.domain.candidate_profile import EvidenceState
from app.domain.candidate_suitability import (
    ACTIVE_CANDIDATE_PROFILE_VERSION,
    ACTIVE_SUITABILITY_EVALUATOR_VERSION,
    ASSESSMENT_SCHEMA_VERSION,
    CandidateSuitabilityAssessment,
    CandidateSuitabilityAssessmentRecord,
    EnrichedQueueItem,
    SuitabilityDimensionResult,
    SuitabilityRecommendation,
)
from app.domain.opportunity import Opportunity, PipelineStatus
from app.repositories.exceptions import RepositoryError
from app.repositories.opportunity_repository import OpportunityRepository


class CandidateSuitabilityRepository:
    """
    Repository for persisting and querying append-only, physically immutable
    Stage B Candidate Suitability Assessment records.
    Provides parameterized current-assessment retrieval and 1:1 bounded
    queue projection enrichment.
    """

    def __init__(
        self,
        client: Client | None = None,
        opportunity_repo: OpportunityRepository | None = None,
    ) -> None:
        self._client = client if client is not None else get_supabase_client()
        self._opportunity_repo = opportunity_repo or OpportunityRepository(client=self._client)

    def save_assessment(
        self,
        record: CandidateSuitabilityAssessmentRecord,
    ) -> CandidateSuitabilityAssessmentRecord:
        """
        Persist an immutable CandidateSuitabilityAssessmentRecord.
        Idempotent insertion: If an identical (opportunity_id, profile_version,
        evaluator_version, job_input_fingerprint) assessment already exists,
        this operation is a NO-OP and returns the existing assessment record.
        Existing records are NEVER updated or mutated.
        """
        payload = self._entity_to_payload(record)
        try:
            # PostgREST upsert with ignore_duplicates=True executes:
            # INSERT ... ON CONFLICT (opportunity_id, candidate_profile_version, evaluator_version, job_input_fingerprint) DO NOTHING
            response = (
                self._client.table("candidate_suitability_assessments")
                .upsert(
                    payload,
                    on_conflict="opportunity_id,candidate_profile_version,evaluator_version,job_input_fingerprint",
                    ignore_duplicates=True,
                )
                .execute()
            )
            if response.data and len(response.data) > 0:
                return self._row_to_entity(response.data[0])

            # Duplicate encountered: retrieve and return the existing immutable row
            existing = (
                self._client.table("candidate_suitability_assessments")
                .select("*")
                .eq("opportunity_id", str(record.opportunity_id))
                .eq("candidate_profile_version", record.candidate_profile_version)
                .eq("evaluator_version", record.evaluator_version)
                .eq("job_input_fingerprint", record.job_input_fingerprint)
                .execute()
            )
            if existing.data and len(existing.data) > 0:
                return self._row_to_entity(existing.data[0])

            return record
        except RepositoryError:
            raise
        except Exception as exc:
            raise RepositoryError(
                f"Database error while saving CandidateSuitabilityAssessmentRecord: {exc}"
            ) from exc

    def get_by_id(
        self,
        assessment_id: UUID | str,
    ) -> CandidateSuitabilityAssessmentRecord | None:
        """
        Retrieve a specific assessment record by primary key UUID.
        """
        id_str = str(assessment_id)
        try:
            response = (
                self._client.table("candidate_suitability_assessments")
                .select("*")
                .eq("id", id_str)
                .execute()
            )
            if not response.data:
                return None
            return self._row_to_entity(response.data[0])
        except Exception as exc:
            raise RepositoryError(
                f"Database error while retrieving assessment '{id_str}': {exc}"
            ) from exc

    def get_current_assessment(
        self,
        opportunity_id: UUID | str,
        profile_version: str = ACTIVE_CANDIDATE_PROFILE_VERSION,
        evaluator_version: str = ACTIVE_SUITABILITY_EVALUATOR_VERSION,
    ) -> CandidateSuitabilityAssessmentRecord | None:
        """
        Authoritative current-assessment query for an opportunity:
        Filters strictly by:
          - opportunity_id
          - active candidate_profile_version
          - active evaluator_version
        Orders deterministically by:
          - assessed_at DESC
          - id DESC
        Limits strictly to 1.
        Does NOT filter by job_input_fingerprint.
        """
        opp_id_str = str(opportunity_id)
        try:
            response = (
                self._client.table("candidate_suitability_assessments")
                .select("*")
                .eq("opportunity_id", opp_id_str)
                .eq("candidate_profile_version", profile_version)
                .eq("evaluator_version", evaluator_version)
                .order("assessed_at", desc=True)
                .order("id", desc=True)
                .limit(1)
                .execute()
            )
            if not response.data:
                return None
            return self._row_to_entity(response.data[0])
        except Exception as exc:
            raise RepositoryError(
                f"Database error while retrieving current assessment for opportunity '{opp_id_str}': {exc}"
            ) from exc

    def get_queued_suitability_projection(
        self,
        profile_version: str = ACTIVE_CANDIDATE_PROFILE_VERSION,
        evaluator_version: str = ACTIVE_SUITABILITY_EVALUATOR_VERSION,
        current_fingerprints: Mapping[UUID | str, str] | None = None,
    ) -> list[EnrichedQueueItem]:
        """
        Retrieve Stage A queued opportunities enriched with at most one current
        Stage B assessment per queue opportunity.
        Guarantees strict 1:1 cardinality:
          len(result) == len(queued_opportunities)
        Preserves original Stage A queue ordering (queue_position ASC).
        Computes derived advisory staleness without modifying database state.
        """
        try:
            # 1. Fetch bounded Stage A queued opportunities in queue order
            queued_opps = self._opportunity_repo.get_daily_opportunities(
                status=PipelineStatus.QUEUED
            )
            if not queued_opps:
                return []

            opp_ids = [str(o.id) for o in queued_opps]

            # 2. Fetch all matching assessments for queued opportunities and active versions
            # Ordered deterministically by assessed_at DESC, id DESC
            response = (
                self._client.table("candidate_suitability_assessments")
                .select("*")
                .in_("opportunity_id", opp_ids)
                .eq("candidate_profile_version", profile_version)
                .eq("evaluator_version", evaluator_version)
                .order("assessed_at", desc=True)
                .order("id", desc=True)
                .execute()
            )

            # 3. Deterministic in-memory reduction: keep only the first (latest) per opportunity
            latest_by_opp: dict[str, CandidateSuitabilityAssessmentRecord] = {}
            if response.data:
                for row in response.data:
                    record = self._row_to_entity(row)
                    opp_key = str(record.opportunity_id)
                    if opp_key not in latest_by_opp:
                        latest_by_opp[opp_key] = record

            # 4. Construct enriched projection items in Stage A queue order
            projection: list[EnrichedQueueItem] = []
            fingerprint_lookup = current_fingerprints or {}

            for opp in queued_opps:
                opp_key = str(opp.id)
                assessment = latest_by_opp.get(opp_key)

                is_stale = False
                stale_reason = None
                if assessment is not None:
                    curr_fp = fingerprint_lookup.get(opp_key) or fingerprint_lookup.get(opp.id)
                    if curr_fp is not None and assessment.job_input_fingerprint != curr_fp:
                        is_stale = True
                        stale_reason = "JOB_CONTENT_CHANGED"

                projection.append(
                    EnrichedQueueItem(
                        opportunity=opp,
                        suitability_assessment=assessment,
                        is_stale=is_stale,
                        stale_reason=stale_reason,
                    )
                )

            return projection
        except Exception as exc:
            raise RepositoryError(
                f"Database error while retrieving queued suitability projection: {exc}"
            ) from exc

    def get_assessments_by_opportunity_id(
        self,
        opportunity_id: UUID | str,
    ) -> list[CandidateSuitabilityAssessmentRecord]:
        """
        Retrieve all historical assessment records for an opportunity ordered by
        assessed_at DESC, id DESC.
        """
        opp_id_str = str(opportunity_id)
        try:
            response = (
                self._client.table("candidate_suitability_assessments")
                .select("*")
                .eq("opportunity_id", opp_id_str)
                .order("assessed_at", desc=True)
                .order("id", desc=True)
                .execute()
            )
            if not response.data:
                return []
            return [self._row_to_entity(row) for row in response.data]
        except Exception as exc:
            raise RepositoryError(
                f"Database error while retrieving assessment history for opportunity '{opp_id_str}': {exc}"
            ) from exc

    # -------------------------------------------------------------------------
    # Entity <-> DB Payload Mapping Helpers
    # -------------------------------------------------------------------------

    def _entity_to_payload(
        self,
        record: CandidateSuitabilityAssessmentRecord,
    ) -> dict[str, Any]:
        """Convert a CandidateSuitabilityAssessmentRecord domain entity to database row dict."""
        return {
            "id": str(record.id),
            "opportunity_id": str(record.opportunity_id),
            "candidate_profile_version": record.candidate_profile_version,
            "evaluator_version": record.evaluator_version,
            "assessment_schema_version": record.assessment_schema_version,
            "suitability_score": float(record.suitability_score),
            "recommendation": record.recommendation.value,
            "confidence": float(record.confidence),
            "dimensions": [self._dimension_to_dict(d) for d in record.dimensions],
            "badges": list(record.badges),
            "critical_blockers": list(record.critical_blockers),
            "review_reasons": list(record.review_reasons),
            "positive_highlights": list(record.positive_highlights),
            "summary": record.summary,
            "job_input_fingerprint": record.job_input_fingerprint,
            "assessed_at": record.assessed_at.isoformat(),
            "created_at": record.created_at.isoformat(),
        }

    def _row_to_entity(
        self,
        row: dict[str, Any],
    ) -> CandidateSuitabilityAssessmentRecord:
        """Convert a database row dict to CandidateSuitabilityAssessmentRecord domain entity."""
        assessed_at_raw = row.get("assessed_at")
        created_at_raw = row.get("created_at")

        assessed_at = (
            datetime.fromisoformat(assessed_at_raw)
            if isinstance(assessed_at_raw, str)
            else (assessed_at_raw or datetime.now(timezone.utc))
        )
        created_at = (
            datetime.fromisoformat(created_at_raw)
            if isinstance(created_at_raw, str)
            else (created_at_raw or datetime.now(timezone.utc))
        )

        dimensions_raw = row.get("dimensions") or []
        if isinstance(dimensions_raw, str):
            dimensions_raw = json.loads(dimensions_raw)

        dimensions = tuple(self._dict_to_dimension(d) for d in dimensions_raw)

        return CandidateSuitabilityAssessmentRecord(
            id=UUID(str(row["id"])),
            opportunity_id=UUID(str(row["opportunity_id"])),
            candidate_profile_version=str(row["candidate_profile_version"]),
            evaluator_version=str(row["evaluator_version"]),
            assessment_schema_version=int(row.get("assessment_schema_version", 1)),
            suitability_score=float(row["suitability_score"]),
            recommendation=SuitabilityRecommendation(str(row["recommendation"]).lower()),
            confidence=float(row["confidence"]),
            dimensions=dimensions,
            badges=tuple(row.get("badges") or ()),
            critical_blockers=tuple(row.get("critical_blockers") or ()),
            review_reasons=tuple(row.get("review_reasons") or ()),
            positive_highlights=tuple(row.get("positive_highlights") or ()),
            summary=str(row.get("summary") or ""),
            job_input_fingerprint=str(row["job_input_fingerprint"]),
            assessed_at=assessed_at,
            created_at=created_at,
        )

    def _dimension_to_dict(self, d: SuitabilityDimensionResult) -> dict[str, Any]:
        """Convert a SuitabilityDimensionResult to JSON-serializable dictionary."""
        return {
            "dimension_code": d.dimension_code,
            "dimension_name": d.dimension_name,
            "score": float(d.score),
            "weight": float(d.weight),
            "evidence_state": d.evidence_state.value,
            "positive_signals": list(d.positive_signals),
            "negative_signals": list(d.negative_signals),
            "unknowns": list(d.unknowns),
            "learnable_gaps": list(d.learnable_gaps),
            "summary": d.summary,
        }

    def _dict_to_dimension(self, d: dict[str, Any]) -> SuitabilityDimensionResult:
        """Convert a dictionary to SuitabilityDimensionResult."""
        evidence_state_raw = d.get("evidence_state", "unknown")
        try:
            evidence_state = EvidenceState(evidence_state_raw)
        except ValueError:
            evidence_state = EvidenceState.UNKNOWN

        return SuitabilityDimensionResult(
            dimension_code=str(d.get("dimension_code", "")),
            dimension_name=str(d.get("dimension_name", "")),
            score=float(d.get("score", 0.0)),
            weight=float(d.get("weight", 0.0)),
            evidence_state=evidence_state,
            positive_signals=tuple(d.get("positive_signals") or ()),
            negative_signals=tuple(d.get("negative_signals") or ()),
            unknowns=tuple(d.get("unknowns") or ()),
            learnable_gaps=tuple(d.get("learnable_gaps") or ()),
            summary=str(d.get("summary") or ""),
        )


def create_assessment_record(
    opportunity_id: UUID | str,
    assessment: CandidateSuitabilityAssessment,
    job_input_fingerprint: str,
    candidate_profile_version: str = ACTIVE_CANDIDATE_PROFILE_VERSION,
    evaluator_version: str = ACTIVE_SUITABILITY_EVALUATOR_VERSION,
    record_id: UUID | None = None,
    assessed_at: datetime | None = None,
) -> CandidateSuitabilityAssessmentRecord:
    """
    Factory helper to create a CandidateSuitabilityAssessmentRecord from a pure
    evaluator CandidateSuitabilityAssessment.
    """
    now_utc = datetime.now(timezone.utc)
    return CandidateSuitabilityAssessmentRecord(
        id=record_id or uuid4(),
        opportunity_id=UUID(str(opportunity_id)),
        candidate_profile_version=candidate_profile_version,
        evaluator_version=evaluator_version,
        assessment_schema_version=ASSESSMENT_SCHEMA_VERSION,
        suitability_score=assessment.suitability_score,
        recommendation=assessment.recommendation,
        confidence=assessment.confidence,
        dimensions=assessment.dimensions,
        badges=assessment.badges,
        critical_blockers=assessment.critical_blockers,
        review_reasons=assessment.review_reasons,
        positive_highlights=assessment.positive_highlights,
        summary=assessment.summary,
        job_input_fingerprint=job_input_fingerprint,
        assessed_at=assessed_at or now_utc,
        created_at=now_utc,
    )
