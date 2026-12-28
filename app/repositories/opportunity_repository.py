from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Sequence
from uuid import UUID

from supabase import Client

from app.core.database import execute_with_retry, get_supabase_client
from app.domain.opportunity import Opportunity, PipelineStatus
from app.domain.opportunity_recommendation import Recommendation
from app.domain.opportunity_score import PriorityTier
from app.repositories.exceptions import RepositoryError


class OpportunityRepository:
    """Repository for persisting and retrieving Opportunity domain entities."""

    def __init__(self, client: Client | None = None) -> None:
        self._client = client if client is not None else get_supabase_client()

    def save(self, opportunity: Opportunity) -> Opportunity:
        """
        Persist a new Opportunity record into the database.
        """
        payload = self._entity_to_payload(opportunity)
        try:
            response = self._client.table("opportunities").insert(payload).execute()
            if not response.data:
                raise RepositoryError(
                    "Failed to save Opportunity: empty response from database"
                )
            return self._row_to_entity(response.data[0])
        except RepositoryError:
            raise
        except Exception as exc:
            raise RepositoryError(
                f"Database error while saving Opportunity: {exc}"
            ) from exc

    def update_evaluation_fields(
        self,
        opportunity_id: UUID | str,
        recommendation: Recommendation,
        opportunity_score: float,
        priority: PriorityTier,
        recommendation_confidence: float,
        evaluated_at: datetime | None = None,
    ) -> Opportunity | None:
        """
        Update the evaluated/scored fields of an existing Opportunity.

        This is deliberately limited to fields produced by the intake
        decision pipeline. Existing lifecycle status, queue position,
        selected_at timestamp, and primary opportunity UUID are preserved.
        """
        id_str = str(opportunity_id)

        payload: dict[str, Any] = {
            "recommendation": recommendation.value,
            "opportunity_score": float(opportunity_score),
            "priority": priority.value,
            "recommendation_confidence": float(recommendation_confidence),
            "evaluated_at": (
                evaluated_at.isoformat()
                if evaluated_at is not None
                else datetime.now(timezone.utc).isoformat()
            ),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }

        try:
            response = (
                self._client.table("opportunities")
                .update(payload)
                .eq("id", id_str)
                .execute()
            )

            if not response.data:
                return None

            return self._row_to_entity(response.data[0])

        except Exception as exc:
            raise RepositoryError(
                f"Database error while updating evaluation fields "
                f"for Opportunity '{id_str}': {exc}"
            ) from exc

    def get_by_id(self, opportunity_id: UUID | str) -> Opportunity | None:
        """
        Retrieve an Opportunity by its unique identifier.
        """
        id_str = str(opportunity_id)
        try:
            response = execute_with_retry(
                lambda: (
                    self._client.table("opportunities")
                    .select("*")
                    .eq("id", id_str)
                    .execute()
                )
            )
            if not response.data:
                return None
            return self._row_to_entity(response.data[0])
        except Exception as exc:
            raise RepositoryError(
                f"Database error while retrieving Opportunity "
                f"with id '{id_str}': {exc}"
            ) from exc

    def get_by_source_document_id(
        self,
        source_document_id: UUID | str,
    ) -> list[Opportunity]:
        """
        Retrieve all Opportunity records associated with a given RawDocument.
        """
        doc_id_str = str(source_document_id)
        try:
            response = execute_with_retry(
                lambda: (
                    self._client.table("opportunities")
                    .select("*")
                    .eq("source_document_id", doc_id_str)
                    .execute()
                )
            )
            if not response.data:
                return []
            return [self._row_to_entity(row) for row in response.data]
        except Exception as exc:
            raise RepositoryError(
                "Database error while retrieving Opportunities "
                f"for document '{doc_id_str}': {exc}"
            ) from exc

    def get_daily_opportunities(
        self,
        status: PipelineStatus | str | None = None,
    ) -> list[Opportunity]:
        """
        Retrieve opportunities selected for the daily queue,
        ordered by queue_position.
        """
        try:
            query = (
                self._client.table("opportunities")
                .select("*")
                .not_.is_("queue_position", "null")
            )

            if status is not None:
                status_val = (
                    status.value
                    if isinstance(status, PipelineStatus)
                    else str(status)
                )
                query = query.eq("status", status_val)

            response = execute_with_retry(
                lambda: query.order("queue_position").execute()
            )

            if not response.data:
                return []

            return [self._row_to_entity(row) for row in response.data]

        except Exception as exc:
            raise RepositoryError(
                f"Database error while retrieving daily opportunities: {exc}"
            ) from exc

    def count_opportunities(self) -> int:
        """
        Retrieve total count of opportunities without fetching rows.
        """
        if not hasattr(self, "_client") or self._client is None:
            return len(self.get_daily_opportunities())

        try:
            response = execute_with_retry(
                lambda: (
                    self._client
                    .table("opportunities")
                    .select("id", count="exact", head=True)
                    .execute()
                )
            )

            return response.count if response.count is not None else 0

        except Exception as exc:
            raise RepositoryError(
                f"Database error while counting opportunities: {exc}"
            ) from exc

    def list_all(
        self,
        offset: int = 0,
        limit: int = 25,
        stage_a: str | None = None,
        source_doc_ids: Sequence[UUID | str] | None = None,
        include_opp_ids: Sequence[UUID | str] | None = None,
        exclude_opp_ids: Sequence[UUID | str] | None = None,
        sort: str | None = None,
    ) -> tuple[list[Opportunity], int]:
        """
        Retrieve a paginated slice of opportunities across the entire
        stored universe.
        """
        if source_doc_ids is not None and len(source_doc_ids) == 0:
            return [], 0

        if include_opp_ids is not None and len(include_opp_ids) == 0:
            return [], 0

        bounded_limit = max(1, min(100, limit))
        bounded_offset = max(0, offset)

        try:
            query = self._client.table("opportunities").select(
                "*",
                count="exact",
            )

            if stage_a and stage_a.lower() != "all":
                query = query.eq("recommendation", stage_a.lower())

            if source_doc_ids is not None:
                doc_id_strs = [str(d) for d in source_doc_ids]
                query = query.in_("source_document_id", doc_id_strs)

            if include_opp_ids is not None:
                inc_strs = [str(i) for i in include_opp_ids]
                query = query.in_("id", inc_strs)

            if exclude_opp_ids is not None and len(exclude_opp_ids) > 0:
                exc_strs = [str(e) for e in exclude_opp_ids]
                query = query.not_.in_("id", exc_strs)

            if sort == "score_desc":
                query = (
                    query
                    .order("opportunity_score", desc=True)
                    .order("id")
                )

            elif sort == "newest":
                query = (
                    query
                    .order("evaluated_at", desc=True)
                    .order("id")
                )

            elif sort == "oldest":
                query = (
                    query
                    .order("evaluated_at", desc=False)
                    .order("id")
                )

            elif sort == "queue_first":
                query = (
                    query
                    .order("queue_position", nullsfirst=False)
                    .order("opportunity_score", desc=True)
                    .order("id")
                )

            else:
                query = (
                    query
                    .order("opportunity_score", desc=True)
                    .order("evaluated_at", desc=True)
                    .order("id")
                )

            response = execute_with_retry(
                lambda: query.range(
                    bounded_offset,
                    bounded_offset + bounded_limit - 1,
                ).execute()
            )

            total_count = (
                response.count
                if response.count is not None
                else len(response.data or [])
            )

            entities = [
                self._row_to_entity(row)
                for row in (response.data or [])
            ]

            return entities, total_count

        except Exception as exc:
            raise RepositoryError(
                f"Database error while listing opportunities: {exc}"
            ) from exc

    def get_active_opportunities(self) -> list[Opportunity]:
        """
        Retrieve all active/in-flight opportunities.
        """
        if not hasattr(self, "_client") or self._client is None:
            return self.get_daily_opportunities()

        try:
            query = (
                self._client.table("opportunities")
                .select("*")
                .in_("status", ["queued", "evaluated", "discovered"])
            )

            response = query.order(
                "queue_position",
                nullsfirst=False,
            ).execute()

            if not response.data:
                return []

            return [
                self._row_to_entity(row)
                for row in response.data
            ]

        except Exception as exc:
            raise RepositoryError(
                f"Database error while retrieving active opportunities: {exc}"
            ) from exc

    def update_pipeline_status(
        self,
        opportunity_id: UUID | str,
        status: PipelineStatus,
    ) -> Opportunity | None:
        """
        Update the pipeline lifecycle status of an Opportunity.
        """
        id_str = str(opportunity_id)

        payload = {
            "status": status.value,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }

        try:
            response = (
                self._client.table("opportunities")
                .update(payload)
                .eq("id", id_str)
                .execute()
            )

            if not response.data:
                return None

            return self._row_to_entity(response.data[0])

        except Exception as exc:
            raise RepositoryError(
                f"Database error while updating status "
                f"for Opportunity '{id_str}': {exc}"
            ) from exc

    def update_queue_state(
        self,
        opportunity_id: UUID | str,
        queue_position: int | None,
        selected_at: datetime | None,
        status: PipelineStatus = PipelineStatus.QUEUED,
    ) -> Opportunity | None:
        """
        Update the daily queue position and selection timestamp.
        """
        id_str = str(opportunity_id)

        payload: dict[str, Any] = {
            "queue_position": queue_position,
            "selected_at": (
                selected_at.isoformat()
                if selected_at
                else None
            ),
            "status": status.value,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }

        try:
            response = (
                self._client.table("opportunities")
                .update(payload)
                .eq("id", id_str)
                .execute()
            )

            if not response.data:
                return None

            return self._row_to_entity(response.data[0])

        except Exception as exc:
            raise RepositoryError(
                "Database error while updating queue state "
                f"for Opportunity '{id_str}': {exc}"
            ) from exc

    @staticmethod
    def _entity_to_payload(
        opportunity: Opportunity,
    ) -> dict[str, Any]:
        """Convert an Opportunity domain entity into a database payload."""
        return {
            "id": str(opportunity.id),
            "source_document_id": str(
                opportunity.source_document_id
            ),
            "status": opportunity.status.value,
            "recommendation": opportunity.recommendation.value,
            "opportunity_score": float(
                opportunity.opportunity_score
            ),
            "priority": opportunity.priority.value,
            "recommendation_confidence": float(
                opportunity.recommendation_confidence
            ),
            "evaluated_at": opportunity.evaluated_at.isoformat(),
            "selected_at": (
                opportunity.selected_at.isoformat()
                if opportunity.selected_at
                else None
            ),
            "queue_position": opportunity.queue_position,
            "created_at": opportunity.created_at.isoformat(),
            "updated_at": opportunity.updated_at.isoformat(),
        }

    @staticmethod
    def _row_to_entity(
        row: dict[str, Any],
    ) -> Opportunity:
        """Convert a database record row into an Opportunity entity."""

        def parse_dt(val: Any) -> datetime | None:
            if val is None:
                return None

            if isinstance(val, str):
                return datetime.fromisoformat(
                    val.replace("Z", "+00:00")
                )

            return val

        return Opportunity(
            id=UUID(row["id"]),
            source_document_id=UUID(
                row["source_document_id"]
            ),
            status=PipelineStatus(row["status"]),
            recommendation=Recommendation(
                row["recommendation"]
            ),
            opportunity_score=float(
                row["opportunity_score"]
            ),
            priority=PriorityTier(row["priority"]),
            recommendation_confidence=float(
                row.get("recommendation_confidence", 1.0)
            ),
            evaluated_at=(
                parse_dt(row["evaluated_at"])
                or datetime.now(timezone.utc)
            ),
            selected_at=parse_dt(
                row.get("selected_at")
            ),
            queue_position=row.get("queue_position"),
            created_at=(
                parse_dt(row["created_at"])
                or datetime.now(timezone.utc)
            ),
            updated_at=(
                parse_dt(row["updated_at"])
                or datetime.now(timezone.utc)
            ),
        )