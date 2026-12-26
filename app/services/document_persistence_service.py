from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence
from uuid import UUID

from app.domain.evidence import Evidence
from app.domain.raw_document import RawDocument
from app.repositories.evidence_repository import EvidenceRepository
from app.repositories.exceptions import DuplicateDocumentError, RepositoryError
from app.repositories.raw_document_repository import RawDocumentRepository


@dataclass(frozen=True, slots=True)
class PersistedDocument:
    """Represents a persisted RawDocument along with its associated Evidence records."""

    document: RawDocument
    evidence: list[Evidence]
    is_duplicate: bool = False


class DocumentPersistenceService:
    """
    Application-level service that coordinates persistence of RawDocuments
    and their extracted Evidence records across domain repositories.
    """

    def __init__(
        self,
        raw_document_repository: RawDocumentRepository | None = None,
        evidence_repository: EvidenceRepository | None = None,
    ) -> None:
        self._raw_document_repo = (
            raw_document_repository
            if raw_document_repository is not None
            else RawDocumentRepository()
        )
        self._evidence_repo = (
            evidence_repository
            if evidence_repository is not None
            else EvidenceRepository()
        )

    def persist_document_with_evidence(
        self,
        document: RawDocument,
        evidence: Sequence[Evidence] = (),
    ) -> PersistedDocument:
        """
        Persist a RawDocument and its extracted Evidence records.

        Validates that all Evidence items reference the target RawDocument.id,
        persists the RawDocument first, then persists the Evidence records in batch.
        """
        # Validate foreign key integrity before persisting
        for item in evidence:
            if item.source_document_id != document.id:
                raise ValueError(
                    f"Evidence record (id={item.id}) has "
                    f"source_document_id={item.source_document_id} "
                    f"which does not match the target "
                    f"RawDocument.id={document.id}."
                )

        # 1. Persist the parent RawDocument
        try:
            persisted_document = self._raw_document_repo.save(document)

        except DuplicateDocumentError:
            # A document with the same (source, source_url) already exists.
            # Recover that persisted document so downstream records reference
            # the real database UUID rather than the new in-memory UUID.
            if not document.source_url:
                raise

            existing_document = self._raw_document_repo.get_by_source_and_url(
                source=document.source,
                source_url=document.source_url,
            )

            if existing_document is None:
                raise RepositoryError(
                    f"RawDocument duplicate was reported, but the existing "
                    f"document could not be recovered for "
                    f"source='{document.source.value}' "
                    f"and URL='{document.source_url}'."
                )

            # Do not insert evidence from the new document because those
            # Evidence records reference the new in-memory document.id.
            return PersistedDocument(
                document=existing_document,
                evidence=[],
                is_duplicate=True,
            )

        # 2. Persist dependent Evidence records
        evidence_list = list(evidence)

        if evidence_list:
            persisted_evidence = self._evidence_repo.save_batch(evidence_list)
        else:
            persisted_evidence = []

        return PersistedDocument(
            document=persisted_document,
            evidence=persisted_evidence,
            is_duplicate=False,
        )

    def get_document_with_evidence(
        self,
        document_id: UUID | str,
    ) -> PersistedDocument | None:
        """
        Retrieve a RawDocument and all of its associated Evidence records by document ID.

        Returns None if the document does not exist.
        """
        document = self._raw_document_repo.get_by_id(document_id)

        if document is None:
            return None

        evidence = self._evidence_repo.get_by_document_id(document_id)

        return PersistedDocument(
            document=document,
            evidence=evidence,
        )