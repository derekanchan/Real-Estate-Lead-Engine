from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4
from unittest.mock import MagicMock
import pytest
from postgrest.exceptions import APIError

from app.domain.evidence import Evidence, EvidenceCategory
from app.domain.raw_document import DocumentType, RawDocument, SourceType
from app.repositories.exceptions import DuplicateDocumentError, RepositoryError
from app.repositories.raw_document_repository import RawDocumentRepository
from app.services.document_persistence_service import DocumentPersistenceService, PersistedDocument


def _make_test_raw_doc(
    url: str = "https://boards.greenhouse.io/cloudflare/jobs/123",
) -> RawDocument:
    return RawDocument(
        id=uuid4(),
        source=SourceType.COMPANY_WEBSITE,
        document_type=DocumentType.JOB_POSTING,
        raw_content="Software Engineer job posting",
        source_url=url,
        collected_at=datetime.now(timezone.utc),
    )


def test_raw_document_repository_save_success() -> None:
    doc = _make_test_raw_doc()
    mock_client = MagicMock()
    mock_response = MagicMock()
    mock_response.data = [{
        "id": str(doc.id),
        "source": doc.source.value,
        "document_type": doc.document_type.value,
        "raw_content": doc.raw_content,
        "source_url": doc.source_url,
        "collected_at": doc.collected_at.isoformat(),
    }]
    mock_client.table.return_value.insert.return_value.execute.return_value = mock_response

    repo = RawDocumentRepository(client=mock_client)
    saved = repo.save(doc)
    assert saved.id == doc.id
    assert saved.source_url == doc.source_url


def test_raw_document_repository_save_raises_duplicate_on_23505() -> None:
    doc = _make_test_raw_doc()
    mock_client = MagicMock()
    api_error = APIError({
        "message": "duplicate key value violates unique constraint",
        "code": "23505",
        "details": f"Key (source, source_url)=({doc.source.value}, {doc.source_url}) already exists.",
        "hint": None,
    })
    mock_client.table.return_value.insert.return_value.execute.side_effect = api_error

    repo = RawDocumentRepository(client=mock_client)
    with pytest.raises(DuplicateDocumentError) as exc_info:
        repo.save(doc)

    assert "duplicate detected" in str(exc_info.value)
    assert doc.source_url in str(exc_info.value)


def test_raw_document_repository_save_raises_duplicate_on_http_409_without_23505() -> None:
    doc = _make_test_raw_doc()
    mock_client = MagicMock()
    conflict_error = APIError({
        "message": "Conflict: duplicate row",
        "code": "409",
        "details": None,
        "hint": None,
    })
    mock_client.table.return_value.insert.return_value.execute.side_effect = conflict_error

    repo = RawDocumentRepository(client=mock_client)
    with pytest.raises(DuplicateDocumentError):
        repo.save(doc)

    # Also handle an HTTP 409 status_code attribute without code=="23505"
    status_conflict = Exception("409 Conflict")
    setattr(status_conflict, "status_code", 409)
    mock_client.table.return_value.insert.return_value.execute.side_effect = status_conflict

    with pytest.raises(DuplicateDocumentError):
        repo.save(doc)


def test_raw_document_repository_save_raises_generic_repository_error_on_unrelated_failure() -> None:
    doc = _make_test_raw_doc()
    mock_client = MagicMock()
    unrelated_error = APIError({
        "message": "connection timeout or internal error",
        "code": "57014",
        "details": "query_canceled",
        "hint": None,
    })
    mock_client.table.return_value.insert.return_value.execute.side_effect = unrelated_error

    repo = RawDocumentRepository(client=mock_client)
    with pytest.raises(RepositoryError) as exc_info:
        repo.save(doc)

    # Must NOT be DuplicateDocumentError
    assert not isinstance(exc_info.value, DuplicateDocumentError)
    assert "Database error while saving RawDocument" in str(exc_info.value)


def test_document_persistence_service_gracefully_skips_on_duplicate_document_error() -> None:
    doc = _make_test_raw_doc()
    evidence_item = Evidence(
        id=uuid4(),
        category=EvidenceCategory.JOB_TITLE,
        value="Software Engineer",
        supporting_text="Title: Software Engineer",
        source_document_id=doc.id,
        confidence=1.0,
        extracted_by="TestAgent",
        extracted_at=datetime.now(timezone.utc),
    )

    mock_raw_repo = MagicMock(spec=RawDocumentRepository)
    mock_raw_repo.save.side_effect = DuplicateDocumentError("Duplicate detected")
    mock_evidence_repo = MagicMock()

    service = DocumentPersistenceService(
        raw_document_repository=mock_raw_repo,
        evidence_repository=mock_evidence_repo,
    )

    result: PersistedDocument = service.persist_document_with_evidence(
        document=doc,
        evidence=[evidence_item],
    )

    assert result.is_duplicate is True
    assert result.evidence == []
    # Verify Evidence was NOT inserted
    mock_evidence_repo.save_batch.assert_not_called()
