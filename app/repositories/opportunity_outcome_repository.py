from __future__ import annotations

from datetime import datetime, timezone
import json
from typing import Any
from uuid import UUID

from supabase import Client

from app.core.database import get_supabase_client
from app.domain.application_scope import LocationType, WorkArrangement
from app.domain.opportunity_outcome import (
    OpportunityOutcome,
    OutcomeDecisionSnapshot,
    OutcomeEventType,
    OutcomeLifecycleStatus,
    OutcomeEvent,
)
from app.domain.opportunity_recommendation import Recommendation
from app.domain.opportunity_score import PriorityTier
from app.domain.raw_document import SourceType
from app.repositories.exceptions import RepositoryError


class OpportunityOutcomeRepository:
    """
    Repository for persisting and retrieving OpportunityOutcome domain entities
    and append-only OutcomeEvent audit records.
    """

    def __init__(self, client: Client | None = None) -> None:
        self._client = client if client is not None else get_supabase_client()

    def save_outcome(self, outcome: OpportunityOutcome) -> OpportunityOutcome:
        """
        Persist an OpportunityOutcome record into the database.
        """
        payload = self._entity_to_payload(outcome)
        try:
            response = self._client.table("opportunity_outcomes").insert(payload).execute()
            if not response.data:
                raise RepositoryError("Failed to save OpportunityOutcome: empty response from database")
            return self._row_to_entity(response.data[0])
        except RepositoryError:
            raise
        except Exception as exc:
            raise RepositoryError(f"Database error while saving OpportunityOutcome: {exc}") from exc

    def update_outcome(self, outcome: OpportunityOutcome) -> OpportunityOutcome:
        """
        Update an existing OpportunityOutcome in the database.
        """
        id_str = str(outcome.id)
        payload = self._entity_to_payload(outcome)
        try:
            response = (
                self._client.table("opportunity_outcomes")
                .update(payload)
                .eq("id", id_str)
                .execute()
            )
            if not response.data:
                raise RepositoryError(f"Failed to update OpportunityOutcome '{id_str}': record not found")
            return self._row_to_entity(response.data[0])
        except RepositoryError:
            raise
        except Exception as exc:
            raise RepositoryError(f"Database error while updating OpportunityOutcome '{id_str}': {exc}") from exc

    def get_outcome_by_id(self, outcome_id: UUID | str) -> OpportunityOutcome | None:
        """
        Retrieve an OpportunityOutcome by its unique primary key.
        """
        id_str = str(outcome_id)
        try:
            response = (
                self._client.table("opportunity_outcomes")
                .select("*")
                .eq("id", id_str)
                .execute()
            )
            if not response.data:
                return None
            return self._row_to_entity(response.data[0])
        except Exception as exc:
            raise RepositoryError(
                f"Database error while retrieving OpportunityOutcome with id '{id_str}': {exc}"
            ) from exc

    def get_outcome_by_opportunity_id(self, opportunity_id: UUID | str) -> OpportunityOutcome | None:
        """
        Retrieve an OpportunityOutcome by its associated opportunity_id.
        """
        opp_id_str = str(opportunity_id)
        try:
            response = (
                self._client.table("opportunity_outcomes")
                .select("*")
                .eq("opportunity_id", opp_id_str)
                .execute()
            )
            if not response.data:
                return None
            return self._row_to_entity(response.data[0])
        except Exception as exc:
            raise RepositoryError(
                f"Database error while retrieving OpportunityOutcome for opportunity '{opp_id_str}': {exc}"
            ) from exc

    def get_outcome_by_document_id(self, source_document_id: UUID | str) -> OpportunityOutcome | None:
        """
        Retrieve an OpportunityOutcome by its associated source_document_id.
        """
        doc_id_str = str(source_document_id)
        try:
            response = (
                self._client.table("opportunity_outcomes")
                .select("*")
                .eq("source_document_id", doc_id_str)
                .execute()
            )
            if not response.data:
                return None
            return self._row_to_entity(response.data[0])
        except Exception as exc:
            raise RepositoryError(
                f"Database error while retrieving OpportunityOutcome for document '{doc_id_str}': {exc}"
            ) from exc

    def list_outcomes(
        self,
        status: OutcomeLifecycleStatus | str | None = None,
    ) -> list[OpportunityOutcome]:
        """
        List all recorded OpportunityOutcomes, optionally filtered by status.
        """
        try:
            query = self._client.table("opportunity_outcomes").select("*")
            if status is not None:
                status_val = status.value if isinstance(status, OutcomeLifecycleStatus) else str(status)
                query = query.eq("current_status", status_val)
            response = query.order("created_at").execute()
            if not response.data:
                return []
            return [self._row_to_entity(row) for row in response.data]
        except Exception as exc:
            raise RepositoryError(f"Database error while listing OpportunityOutcomes: {exc}") from exc

    def record_event(self, event: OutcomeEvent) -> OutcomeEvent:
        """
        Append a lifecycle event to the audit log.
        """
        payload = self._event_to_payload(event)
        try:
            response = self._client.table("opportunity_outcome_events").insert(payload).execute()
            if not response.data:
                raise RepositoryError("Failed to record OutcomeEvent: empty response from database")
            return self._row_to_event(response.data[0])
        except RepositoryError:
            raise
        except Exception as exc:
            raise RepositoryError(f"Database error while recording OutcomeEvent: {exc}") from exc

    def get_events_for_opportunity(self, opportunity_id: UUID | str) -> list[OutcomeEvent]:
        """
        Retrieve all lifecycle events for an opportunity, ordered chronologically.
        """
        opp_id_str = str(opportunity_id)
        try:
            response = (
                self._client.table("opportunity_outcome_events")
                .select("*")
                .eq("opportunity_id", opp_id_str)
                .order("occurred_at")
                .execute()
            )
            if not response.data:
                return []
            return [self._row_to_event(row) for row in response.data]
        except Exception as exc:
            raise RepositoryError(
                f"Database error while retrieving OutcomeEvents for opportunity '{opp_id_str}': {exc}"
            ) from exc

    def get_events_for_outcome(self, outcome_id: UUID | str) -> list[OutcomeEvent]:
        """
        Retrieve all lifecycle events for an outcome record, ordered chronologically.
        """
        out_id_str = str(outcome_id)
        try:
            response = (
                self._client.table("opportunity_outcome_events")
                .select("*")
                .eq("outcome_id", out_id_str)
                .order("occurred_at")
                .execute()
            )
            if not response.data:
                return []
            return [self._row_to_event(row) for row in response.data]
        except Exception as exc:
            raise RepositoryError(
                f"Database error while retrieving OutcomeEvents for outcome '{out_id_str}': {exc}"
            ) from exc

    # --- Serialization Helpers ---

    @staticmethod
    def _snapshot_to_dict(snapshot: OutcomeDecisionSnapshot) -> dict[str, Any]:
        return {
            "recommendation": snapshot.recommendation.value,
            "opportunity_score": float(snapshot.opportunity_score),
            "priority": snapshot.priority.value,
            "work_arrangement": snapshot.work_arrangement.value if snapshot.work_arrangement else None,
            "location_type": snapshot.location_type.value if snapshot.location_type else None,
            "compensation_type": snapshot.compensation_type,
            "expected_compensation": snapshot.expected_compensation,
            "source": snapshot.source.value if hasattr(snapshot.source, "value") else snapshot.source,
            "skill_matches": list(snapshot.skill_matches),
            "scope_version": snapshot.scope_version,
            "recommendation_confidence": float(snapshot.recommendation_confidence),
            "captured_at": snapshot.captured_at.isoformat(),
        }

    @staticmethod
    def _dict_to_snapshot(data: dict[str, Any]) -> OutcomeDecisionSnapshot:
        def parse_dt(val: Any) -> datetime | None:
            if val is None:
                return None
            if isinstance(val, str):
                return datetime.fromisoformat(val.replace("Z", "+00:00"))
            return val

        arr = WorkArrangement(data["work_arrangement"]) if data.get("work_arrangement") else None
        loc = LocationType(data["location_type"]) if data.get("location_type") else None
        src_raw = data.get("source")
        src: SourceType | str | None = None
        if src_raw:
            try:
                src = SourceType(src_raw)
            except ValueError:
                src = src_raw

        return OutcomeDecisionSnapshot(
            recommendation=Recommendation(data["recommendation"]),
            opportunity_score=float(data["opportunity_score"]),
            priority=PriorityTier(data["priority"]),
            work_arrangement=arr,
            location_type=loc,
            compensation_type=data.get("compensation_type"),
            expected_compensation=float(data["expected_compensation"]) if data.get("expected_compensation") is not None else None,
            source=src,
            skill_matches=tuple(data.get("skill_matches", ())),
            scope_version=data.get("scope_version"),
            recommendation_confidence=float(data.get("recommendation_confidence", 1.0)),
            captured_at=parse_dt(data.get("captured_at")) or datetime.now(timezone.utc),
        )

    def _entity_to_payload(self, outcome: OpportunityOutcome) -> dict[str, Any]:
        return {
            "id": str(outcome.id),
            "opportunity_id": str(outcome.opportunity_id),
            "source_document_id": str(outcome.source_document_id),
            "current_status": outcome.current_status.value,
            "decision_snapshot": self._snapshot_to_dict(outcome.decision_snapshot),
            "selected_at": outcome.selected_at.isoformat() if outcome.selected_at else None,
            "applied_at": outcome.applied_at.isoformat() if outcome.applied_at else None,
            "first_response_at": outcome.first_response_at.isoformat() if outcome.first_response_at else None,
            "closed_at": outcome.closed_at.isoformat() if outcome.closed_at else None,
            "response_time_hours": outcome.response_time_hours,
            "earned_compensation": outcome.earned_compensation,
            "supporting_evidence_ids": [str(e) for e in outcome.supporting_evidence_ids] if outcome.supporting_evidence_ids else None,
            "notes": outcome.notes,
            "created_at": outcome.created_at.isoformat(),
            "updated_at": outcome.updated_at.isoformat(),
        }

    def _row_to_entity(self, row: dict[str, Any]) -> OpportunityOutcome:
        def parse_dt(val: Any) -> datetime | None:
            if val is None:
                return None
            if isinstance(val, str):
                return datetime.fromisoformat(val.replace("Z", "+00:00"))
            return val

        raw_snapshot = row["decision_snapshot"]
        if isinstance(raw_snapshot, str):
            raw_snapshot = json.loads(raw_snapshot)

        snapshot = self._dict_to_snapshot(raw_snapshot)
        evidence_ids = tuple(
            UUID(e) for e in (row.get("supporting_evidence_ids") or [])
        )

        return OpportunityOutcome(
            id=UUID(row["id"]),
            opportunity_id=UUID(row["opportunity_id"]),
            source_document_id=UUID(row["source_document_id"]),
            current_status=OutcomeLifecycleStatus(row["current_status"]),
            decision_snapshot=snapshot,
            selected_at=parse_dt(row.get("selected_at")),
            applied_at=parse_dt(row.get("applied_at")),
            first_response_at=parse_dt(row.get("first_response_at")),
            closed_at=parse_dt(row.get("closed_at")),
            response_time_hours=row.get("response_time_hours"),
            earned_compensation=row.get("earned_compensation"),
            supporting_evidence_ids=evidence_ids,
            notes=row.get("notes"),
            created_at=parse_dt(row["created_at"]) or datetime.now(timezone.utc),
            updated_at=parse_dt(row["updated_at"]) or datetime.now(timezone.utc),
        )

    @staticmethod
    def _event_to_payload(event: OutcomeEvent) -> dict[str, Any]:
        return {
            "id": str(event.id),
            "outcome_id": str(event.outcome_id) if event.outcome_id else None,
            "opportunity_id": str(event.opportunity_id),
            "source_document_id": str(event.source_document_id),
            "event_type": event.event_type.value,
            "occurred_at": event.occurred_at.isoformat(),
            "reason": event.reason,
            "metadata": event.metadata,
        }

    @staticmethod
    def _row_to_event(row: dict[str, Any]) -> OutcomeEvent:
        def parse_dt(val: Any) -> datetime:
            if isinstance(val, str):
                return datetime.fromisoformat(val.replace("Z", "+00:00"))
            return val or datetime.now(timezone.utc)

        raw_meta = row.get("metadata", {})
        if isinstance(raw_meta, str):
            raw_meta = json.loads(raw_meta)

        return OutcomeEvent(
            id=UUID(row["id"]),
            outcome_id=UUID(row["outcome_id"]) if row.get("outcome_id") else None,
            opportunity_id=UUID(row["opportunity_id"]),
            source_document_id=UUID(row["source_document_id"]),
            event_type=OutcomeEventType(row["event_type"]),
            occurred_at=parse_dt(row["occurred_at"]),
            reason=row.get("reason"),
            metadata=raw_meta or {},
        )
