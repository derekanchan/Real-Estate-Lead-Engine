from unittest.mock import MagicMock, call
from uuid import uuid4

import pytest

from app.domain.evidence import Evidence, EvidenceCategory
from app.domain.raw_document import DocumentType, RawDocument, SourceType
from app.repositories.exceptions import RepositoryError
from app.services.document_persistence_service import (
    DocumentPersistenceService,
    PersistedDocument,
)


def test_persist_document_with_evidence_success():
    mock_doc_repo = MagicMock()
    mock_evidence_repo = MagicMock()

    doc_id = uuid4()
    doc = RawDocument(
        id=doc_id,
        source=SourceType.LINKEDIN,
        document_type=DocumentType.JOB_POSTING,
        raw_content="Job content",
    )
    ev1 = Evidence(
        category=EvidenceCategory.JOB_TITLE,
        value="Software Engineer",
        supporting_text="Software Engineer",
        source_document_id=doc_id,
    )
    ev2 = Evidence(
        category=EvidenceCategory.TECHNOLOGY,
        value="Python",
        supporting_text="Python",
        source_document_id=doc_id,
    )

    mock_doc_repo.save.return_value = doc
    mock_evidence_repo.save_batch.return_value = [ev1, ev2]

    service = DocumentPersistenceService(
        raw_document_repository=mock_doc_repo,
        evidence_repository=mock_evidence_repo,
    )

    result = service.persist_document_with_evidence(doc, [ev1, ev2])

    mock_doc_repo.save.assert_called_once_with(doc)
    mock_evidence_repo.save_batch.assert_called_once_with([ev1, ev2])

    assert isinstance(result, PersistedDocument)
    assert result.document == doc
    assert result.evidence == [ev1, ev2]
    assert result.document.id == doc_id
    assert all(item.source_document_id == doc_id for item in result.evidence)


def test_persistence_order():
    mock_doc_repo = MagicMock()
    mock_evidence_repo = MagicMock()
    parent_mock = MagicMock()
    parent_mock.attach_mock(mock_doc_repo, "doc_repo")
    parent_mock.attach_mock(mock_evidence_repo, "evidence_repo")

    doc_id = uuid4()
    doc = RawDocument(
        id=doc_id,
        source=SourceType.MANUAL,
        document_type=DocumentType.JOB_POSTING,
        raw_content="Job description",
    )
    ev = Evidence(
        category=EvidenceCategory.TECHNOLOGY,
        value="FastAPI",
        supporting_text="FastAPI",
        source_document_id=doc_id,
    )

    mock_doc_repo.save.return_value = doc
    mock_evidence_repo.save_batch.return_value = [ev]

    service = DocumentPersistenceService(
        raw_document_repository=mock_doc_repo,
        evidence_repository=mock_evidence_repo,
    )

    service.persist_document_with_evidence(doc, [ev])

    expected_calls = [
        call.doc_repo.save(doc),
        call.evidence_repo.save_batch([ev]),
    ]
    assert parent_mock.mock_calls == expected_calls


def test_persist_document_with_empty_evidence():
    mock_doc_repo = MagicMock()
    mock_evidence_repo = MagicMock()

    doc = RawDocument(
        source=SourceType.INDEED,
        document_type=DocumentType.JOB_POSTING,
        raw_content="Simple text",
    )
    mock_doc_repo.save.return_value = doc

    service = DocumentPersistenceService(
        raw_document_repository=mock_doc_repo,
        evidence_repository=mock_evidence_repo,
    )

    result = service.persist_document_with_evidence(doc, [])

    mock_doc_repo.save.assert_called_once_with(doc)
    mock_evidence_repo.save_batch.assert_not_called()

    assert result.document == doc
    assert result.evidence == []


def test_persist_document_mismatched_evidence_source_id():
    mock_doc_repo = MagicMock()
    mock_evidence_repo = MagicMock()

    doc_id = uuid4()
    other_doc_id = uuid4()

    doc = RawDocument(
        id=doc_id,
        source=SourceType.LINKEDIN,
        document_type=DocumentType.JOB_POSTING,
        raw_content="Job description",
    )
    mismatched_ev = Evidence(
        category=EvidenceCategory.TECHNOLOGY,
        value="FastAPI",
        supporting_text="FastAPI",
        source_document_id=other_doc_id,
    )

    service = DocumentPersistenceService(
        raw_document_repository=mock_doc_repo,
        evidence_repository=mock_evidence_repo,
    )

    with pytest.raises(ValueError, match="does not match the target RawDocument.id"):
        service.persist_document_with_evidence(doc, [mismatched_ev])

    mock_doc_repo.save.assert_not_called()
    mock_evidence_repo.save_batch.assert_not_called()


def test_persist_document_raw_document_repo_failure():
    mock_doc_repo = MagicMock()
    mock_evidence_repo = MagicMock()

    mock_doc_repo.save.side_effect = RepositoryError("DB connection failed")

    doc_id = uuid4()
    doc = RawDocument(
        id=doc_id,
        source=SourceType.MANUAL,
        document_type=DocumentType.JOB_POSTING,
        raw_content="Job description",
    )
    ev = Evidence(
        category=EvidenceCategory.TECHNOLOGY,
        value="FastAPI",
        supporting_text="FastAPI",
        source_document_id=doc_id,
    )

    service = DocumentPersistenceService(
        raw_document_repository=mock_doc_repo,
        evidence_repository=mock_evidence_repo,
    )

    with pytest.raises(RepositoryError, match="DB connection failed"):
        service.persist_document_with_evidence(doc, [ev])

    mock_doc_repo.save.assert_called_once_with(doc)
    mock_evidence_repo.save_batch.assert_not_called()


def test_persist_document_evidence_repo_failure():
    mock_doc_repo = MagicMock()
    mock_evidence_repo = MagicMock()

    doc_id = uuid4()
    doc = RawDocument(
        id=doc_id,
        source=SourceType.MANUAL,
        document_type=DocumentType.JOB_POSTING,
        raw_content="Job description",
    )
    ev = Evidence(
        category=EvidenceCategory.TECHNOLOGY,
        value="FastAPI",
        supporting_text="FastAPI",
        source_document_id=doc_id,
    )

    mock_doc_repo.save.return_value = doc
    mock_evidence_repo.save_batch.side_effect = RepositoryError("Failed to save evidence batch")

    service = DocumentPersistenceService(
        raw_document_repository=mock_doc_repo,
        evidence_repository=mock_evidence_repo,
    )

    with pytest.raises(RepositoryError, match="Failed to save evidence batch"):
        service.persist_document_with_evidence(doc, [ev])

    mock_doc_repo.save.assert_called_once_with(doc)
    mock_evidence_repo.save_batch.assert_called_once_with([ev])


def test_get_document_with_evidence_found():
    mock_doc_repo = MagicMock()
    mock_evidence_repo = MagicMock()

    doc_id = uuid4()
    doc = RawDocument(
        id=doc_id,
        source=SourceType.COMPANY_WEBSITE,
        document_type=DocumentType.JOB_POSTING,
        raw_content="Careers page listing",
    )
    ev = Evidence(
        category=EvidenceCategory.COMPANY,
        value="Acme Corp",
        supporting_text="Acme Corp is hiring",
        source_document_id=doc_id,
    )

    mock_doc_repo.get_by_id.return_value = doc
    mock_evidence_repo.get_by_document_id.return_value = [ev]

    service = DocumentPersistenceService(
        raw_document_repository=mock_doc_repo,
        evidence_repository=mock_evidence_repo,
    )

    result = service.get_document_with_evidence(doc_id)

    mock_doc_repo.get_by_id.assert_called_once_with(doc_id)
    mock_evidence_repo.get_by_document_id.assert_called_once_with(doc_id)

    assert result is not None
    assert result.document == doc
    assert result.evidence == [ev]


def test_get_document_with_evidence_not_found():
    mock_doc_repo = MagicMock()
    mock_evidence_repo = MagicMock()

    doc_id = uuid4()
    mock_doc_repo.get_by_id.return_value = None

    service = DocumentPersistenceService(
        raw_document_repository=mock_doc_repo,
        evidence_repository=mock_evidence_repo,
    )

    result = service.get_document_with_evidence(doc_id)

    mock_doc_repo.get_by_id.assert_called_once_with(doc_id)
    mock_evidence_repo.get_by_document_id.assert_not_called()

    assert result is None
