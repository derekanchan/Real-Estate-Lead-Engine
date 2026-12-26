from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from supabase import Client

from app.core.database import get_supabase_client
from app.domain.human_review import (
    HumanDecision,
    HumanDecisionSubStatus,
    HumanOpportunityReview,
)
from app.repositories.exceptions import RepositoryError
from app.repositories.opportunity_repository import OpportunityRepository


class HumanOpportunityReviewRepository:
    """
    Repository for persisting and querying immutable, append-only human review decisions.
    Preserves full decision history timeline while providing deterministic latest-state queries.
    """

    def __init__(
        self,
        client: Client | None = None,
        opportunity_repo: OpportunityRepository | None = None,
    ) -> None:
        self._client = client if client is not None else get_supabase_client()
        self._opp_repo = opportunity_repo or OpportunityRepository(client=self._client)

    def record_decision(
        self,
        review: HumanOpportunityReview,
    ) -> HumanOpportunityReview:
        """
        Record an immutable human review decision event.
        Guarantees:
        1. Target opportunity must exist.
        2. Idempotency: If the latest decision for this opportunity already matches the identical
           decision, sub-status, reason, notes, and fingerprint, this operation is a no-op
           and returns the existing record.
        3. History Preservation: Changing decisions (e.g. MAYBE -> YES) appends a new decision event.
        4. Existing records are never updated or mutated.
        """
        opp_id_str = str(review.opportunity_id)

        # 1. Verify opportunity exists
        opp = self._opp_repo.get_by_id(review.opportunity_id)
        if opp is None:
            raise RepositoryError(f"Cannot record human review: Opportunity '{opp_id_str}' not found.")

        # 2. Idempotency check: inspect latest decision
        current = self.get_current_decision(review.opportunity_id)
        if current is not None:
            if (
                current.decision == review.decision
                and current.sub_status == review.sub_status
                and current.decision_reason == review.decision_reason
                and current.notes == review.notes
                and current.job_input_fingerprint == review.job_input_fingerprint
            ):
                # Identical request retry: return existing without inserting duplicate
                return current

        # 3. Insert append-only event
        payload = self._entity_to_payload(review)
        try:
            response = (
                self._client.table("human_opportunity_reviews")
                .insert(payload)
                .execute()
            )
            if not response.data or len(response.data) == 0:
                raise RepositoryError(f"No row returned after inserting human review for opportunity '{opp_id_str}'")
            return self._row_to_entity(response.data[0])
        except RepositoryError:
            raise
        except Exception as exc:
            raise RepositoryError(
                f"Database error while recording human review for opportunity '{opp_id_str}': {exc}"
            ) from exc

    def get_current_decision(
        self,
        opportunity_id: UUID | str,
    ) -> HumanOpportunityReview | None:
        """
        Retrieve the latest human review decision for an opportunity.
        Deterministically ordered by decided_at DESC, id DESC.
        """
        opp_id_str = str(opportunity_id)
        try:
            response = (
                self._client.table("human_opportunity_reviews")
                .select("*")
                .eq("opportunity_id", opp_id_str)
                .order("decided_at", desc=True)
                .order("id", desc=True)
                .limit(1)
                .execute()
            )
            if not response.data:
                return None
            return self._row_to_entity(response.data[0])
        except Exception as exc:
            raise RepositoryError(
                f"Database error while retrieving current human review for opportunity '{opp_id_str}': {exc}"
            ) from exc

    def get_decision_history(
        self,
        opportunity_id: UUID | str,
    ) -> list[HumanOpportunityReview]:
        """
        Retrieve the chronological human review history for an opportunity.
        Ordered by decided_at ASC, id ASC.
        """
        opp_id_str = str(opportunity_id)
        try:
            response = (
                self._client.table("human_opportunity_reviews")
                .select("*")
                .eq("opportunity_id", opp_id_str)
                .order("decided_at", desc=False)
                .order("id", desc=False)
                .execute()
            )
            if not response.data:
                return []
            return [self._row_to_entity(row) for row in response.data]
        except Exception as exc:
            raise RepositoryError(
                f"Database error while retrieving human review history for opportunity '{opp_id_str}': {exc}"
            ) from exc

    def get_by_id(
        self,
        review_id: UUID | str,
    ) -> HumanOpportunityReview | None:
        """
        Retrieve a specific human review record by its primary key UUID.
        """
        id_str = str(review_id)
        try:
            response = (
                self._client.table("human_opportunity_reviews")
                .select("*")
                .eq("id", id_str)
                .execute()
            )
            if not response.data:
                return None
            return self._row_to_entity(response.data[0])
        except Exception as exc:
            raise RepositoryError(
                f"Database error while retrieving human review '{id_str}': {exc}"
            ) from exc

    # -------------------------------------------------------------------------
    # Entity <-> DB Payload Mapping Helpers
    # -------------------------------------------------------------------------

    def _entity_to_payload(
        self,
        record: HumanOpportunityReview,
    ) -> dict[str, Any]:
        """Convert a HumanOpportunityReview domain entity to database row dict."""
        return {
            "id": str(record.id),
            "opportunity_id": str(record.opportunity_id),
            "decision": record.decision.value,
            "sub_status": record.sub_status.value,
            "decision_reason": record.decision_reason,
            "notes": record.notes,
            "reviewer_identity": record.reviewer_identity,
            "stage_a_recommendation_snapshot": record.stage_a_recommendation_snapshot,
            "stage_a_score_snapshot": float(record.stage_a_score_snapshot),
            "stage_b_recommendation_snapshot": record.stage_b_recommendation_snapshot,
            "stage_b_suitability_score_snapshot": float(record.stage_b_suitability_score_snapshot),
            "candidate_profile_version": record.candidate_profile_version,
            "evaluator_version": record.evaluator_version,
            "job_input_fingerprint": record.job_input_fingerprint,
            "decided_at": record.decided_at.isoformat(),
            "created_at": record.created_at.isoformat(),
        }

    def _row_to_entity(
        self,
        row: dict[str, Any],
    ) -> HumanOpportunityReview:
        """Convert a database row dict to HumanOpportunityReview domain entity."""
        decided_at_raw = row.get("decided_at")
        created_at_raw = row.get("created_at")

        decided_at = (
            datetime.fromisoformat(decided_at_raw)
            if isinstance(decided_at_raw, str)
            else (decided_at_raw or datetime.now(timezone.utc))
        )
        created_at = (
            datetime.fromisoformat(created_at_raw)
            if isinstance(created_at_raw, str)
            else (created_at_raw or datetime.now(timezone.utc))
        )

        return HumanOpportunityReview(
            id=UUID(str(row["id"])),
            opportunity_id=UUID(str(row["opportunity_id"])),
            decision=HumanDecision(str(row["decision"]).lower()),
            sub_status=HumanDecisionSubStatus(str(row["sub_status"]).lower()),
            decision_reason=str(row.get("decision_reason") or ""),
            notes=str(row.get("notes") or ""),
            reviewer_identity=str(row.get("reviewer_identity") or "operator"),
            stage_a_recommendation_snapshot=str(row.get("stage_a_recommendation_snapshot") or ""),
            stage_a_score_snapshot=float(row.get("stage_a_score_snapshot", 0.0)),
            stage_b_recommendation_snapshot=str(row.get("stage_b_recommendation_snapshot") or ""),
            stage_b_suitability_score_snapshot=float(row.get("stage_b_suitability_score_snapshot", 0.0)),
            candidate_profile_version=str(row.get("candidate_profile_version") or ""),
            evaluator_version=str(row.get("evaluator_version") or ""),
            job_input_fingerprint=str(row.get("job_input_fingerprint") or ""),
            decided_at=decided_at,
            created_at=created_at,
        )
