from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from supabase import Client

from app.core.database import execute_with_retry, get_supabase_client
from app.domain.raw_document import DocumentType, RawDocument, SourceType
from app.repositories.exceptions import DuplicateDocumentError, RepositoryError


def _is_duplicate_conflict_error(exc: Exception) -> bool:
    """Return True if an exception represents a unique constraint (23505) or HTTP 409 conflict."""
    raw_dict: dict[str, Any] = {}
    if isinstance(exc, dict):
        raw_dict = exc
    elif callable(getattr(exc, "json", None)):
        try:
            parsed = exc.json()
            if isinstance(parsed, dict):
                raw_dict = parsed
        except Exception:
            pass

    code = getattr(exc, "code", None) or raw_dict.get("code")
    if code is not None and str(code) in ("23505", "409"):
        return True

    status = (
        getattr(exc, "status_code", None)
        or getattr(exc, "status", None)
        or raw_dict.get("status_code")
        or raw_dict.get("status")
        or getattr(getattr(exc, "response", None), "status_code", None)
    )
    if status is not None and str(status) == "409":
        return True

    msg = " ".join(
        str(part)
        for part in (
            getattr(exc, "message", None),
            getattr(exc, "details", None),
            raw_dict.get("message"),
            raw_dict.get("details"),
            exc,
        )
        if part is not None
    ).lower()
    if "23505" in msg or "duplicate key value violates unique constraint" in msg:
        return True
    if "409" in msg and any(
        token in msg for token in ("conflict", "duplicate", "already exists", "unique")
    ):
        return True
    return False


class RawDocumentRepository:
    """Repository for persisting and retrieving RawDocument domain objects."""

    def __init__(self, client: Client | None = None) -> None:
        self._client = client if client is not None else get_supabase_client()

    def save(self, document: RawDocument) -> RawDocument:
        """
        Persist a RawDocument record into the database.

        Converts the domain entity to the database payload, inserts it,
        and returns the reconstructed RawDocument entity.
        """
        payload: dict[str, Any] = {
            "id": str(document.id),
            "source": document.source.value,
            "document_type": document.document_type.value,
            "raw_content": document.raw_content,
            "source_url": document.source_url,
            "collected_at": document.collected_at.isoformat(),
        }

        try:
            response = self._client.table("raw_documents").insert(payload).execute()
            if not response.data:
                raise RepositoryError(
                    "Failed to save RawDocument: empty response from database"
                )
            return self._row_to_entity(response.data[0])

        except RepositoryError:
            raise

        except Exception as exc:
            if _is_duplicate_conflict_error(exc):
                raise DuplicateDocumentError(
                    f"RawDocument duplicate detected for "
                    f"source='{document.source.value}' "
                    f"and URL='{document.source_url}'."
                ) from exc

            raise RepositoryError(
                f"Database error while saving RawDocument: {exc}"
            ) from exc

    def get_by_id(self, document_id: UUID | str) -> RawDocument | None:
        """
        Retrieve a RawDocument by its unique identifier.

        Returns None if no matching document exists.
        """
        id_str = str(document_id)

        try:
            response = execute_with_retry(
                lambda: (
                    self._client.table("raw_documents")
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
                f"Database error while retrieving RawDocument "
                f"with id '{id_str}': {exc}"
            ) from exc

    def get_by_source_and_url(
        self,
        source: SourceType,
        source_url: str,
    ) -> RawDocument | None:
        """
        Retrieve a RawDocument by the unique (source, source_url) key.
        """
        try:
            response = execute_with_retry(
                lambda: (
                    self._client.table("raw_documents")
                    .select("*")
                    .eq("source", source.value)
                    .eq("source_url", source_url)
                    .limit(1)
                    .execute()
                )
            )

            if not response.data:
                return None

            return self._row_to_entity(response.data[0])

        except Exception as exc:
            raise RepositoryError(
                f"Database error while retrieving RawDocument for "
                f"source='{source.value}', source_url='{source_url}': {exc}"
            ) from exc

    @staticmethod
    def _row_to_entity(row: dict[str, Any]) -> RawDocument:
        """Convert a database record row into a RawDocument domain entity."""
        collected_at_str = row["collected_at"]

        if isinstance(collected_at_str, str):
            collected_at = datetime.fromisoformat(
                collected_at_str.replace("Z", "+00:00")
            )
        else:
            collected_at = collected_at_str

        return RawDocument(
            id=UUID(row["id"]),
            source=SourceType(row["source"]),
            document_type=DocumentType(row["document_type"]),
            raw_content=row["raw_content"],
            source_url=row.get("source_url"),
            collected_at=collected_at,
        )