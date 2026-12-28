from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from supabase import Client

from app.core.database import execute_with_retry, get_supabase_client
from app.domain.evidence import Evidence, EvidenceCategory
from app.repositories.exceptions import RepositoryError


class EvidenceRepository:
    """Repository for persisting and retrieving Evidence domain objects."""

    def __init__(self, client: Client | None = None) -> None:
        self._client = client if client is not None else get_supabase_client()

    def save(self, evidence: Evidence) -> Evidence:
        """
        Persist a single Evidence record into the database.

        Converts the domain entity to the database payload, inserts it,
        and returns the reconstructed Evidence entity.
        """
        payload = self._entity_to_payload(evidence)
        try:
            response = self._client.table("evidence").insert(payload).execute()
            if not response.data:
                raise RepositoryError("Failed to save Evidence: empty response from database")
            return self._row_to_entity(response.data[0])
        except RepositoryError:
            raise
        except Exception as exc:
            raise RepositoryError(f"Database error while saving Evidence: {exc}") from exc

    def save_batch(self, evidence_list: list[Evidence]) -> list[Evidence]:
        """
        Persist multiple Evidence records in a single batch operation.

        Returns the list of reconstructed Evidence entities.
        """
        if not evidence_list:
            return []

        payloads = [self._entity_to_payload(item) for item in evidence_list]
        try:
            response = self._client.table("evidence").insert(payloads).execute()
            if not response.data:
                raise RepositoryError("Failed to save Evidence batch: empty response from database")
            return [self._row_to_entity(row) for row in response.data]
        except RepositoryError:
            raise
        except Exception as exc:
            raise RepositoryError(f"Database error while saving Evidence batch: {exc}") from exc

    def get_by_id(self, evidence_id: UUID | str) -> Evidence | None:
        """
        Retrieve an Evidence record by its unique identifier.

        Returns None if no matching evidence exists.
        """
        id_str = str(evidence_id)
        try:
            response = execute_with_retry(
                lambda: (
                    self._client.table("evidence")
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
                f"Database error while retrieving Evidence with id '{id_str}': {exc}"
            ) from exc

    def get_by_document_id(self, document_id: UUID | str) -> list[Evidence]:
        """
        Retrieve all Evidence records associated with a given RawDocument identifier.

        Returns an empty list if no evidence is found.
        """
        doc_id_str = str(document_id)
        try:
            response = execute_with_retry(
                lambda: (
                    self._client.table("evidence")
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
                f"Database error while retrieving Evidence for document '{doc_id_str}': {exc}"
            ) from exc

    @staticmethod
    def _entity_to_payload(evidence: Evidence) -> dict[str, Any]:
        """Convert an Evidence domain entity into a database dictionary payload."""
        return {
            "id": str(evidence.id),
            "category": evidence.category.value,
            "value": evidence.value,
            "supporting_text": evidence.supporting_text,
            "source_document_id": str(evidence.source_document_id),
            "confidence": float(evidence.confidence),
            "extracted_by": evidence.extracted_by,
            "extracted_at": evidence.extracted_at.isoformat(),
        }

    @staticmethod
    def _row_to_entity(row: dict[str, Any]) -> Evidence:
        """Convert a database record row into an Evidence domain entity."""
        extracted_at_str = row["extracted_at"]
        if isinstance(extracted_at_str, str):
            extracted_at = datetime.fromisoformat(extracted_at_str.replace("Z", "+00:00"))
        else:
            extracted_at = extracted_at_str

        return Evidence(
            id=UUID(row["id"]),
            category=EvidenceCategory(row["category"]),
            value=row["value"],
            supporting_text=row["supporting_text"],
            source_document_id=UUID(row["source_document_id"]),
            confidence=float(row["confidence"]),
            extracted_by=row["extracted_by"],
            extracted_at=extracted_at,
        )
