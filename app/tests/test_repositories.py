from datetime import datetime, timezone
from unittest.mock import MagicMock
from uuid import UUID, uuid4

import pytest

from app.domain.evidence import Evidence, EvidenceCategory
from app.domain.raw_document import DocumentType, RawDocument, SourceType
from app.repositories.evidence_repository import EvidenceRepository
from app.repositories.exceptions import RepositoryError
from app.repositories.raw_document_repository import RawDocumentRepository


# --- Helpers for Mocking Supabase Client ---

def create_mock_supabase_client():
    mock_client = MagicMock()
    return mock_client


# --- RawDocumentRepository Tests ---

def test_raw_document_repository_save_success():
    mock_client = create_mock_supabase_client()
    doc_id = uuid4()
    now = datetime(2026, 7, 24, 12, 0, 0, tzinfo=timezone.utc)

    doc = RawDocument(
        id=doc_id,
        source=SourceType.LINKEDIN,
        document_type=DocumentType.JOB_POSTING,
        raw_content="Looking for Python FastAPI developer",
        source_url="https://linkedin.com/jobs/123",
        collected_at=now,
    )

    mock_response = MagicMock()
    mock_response.data = [
        {
            "id": str(doc_id),
            "source": "linkedin",
            "document_type": "job_posting",
            "raw_content": "Looking for Python FastAPI developer",
            "source_url": "https://linkedin.com/jobs/123",
            "collected_at": "2026-07-24T12:00:00+00:00",
        }
    ]

    mock_table = MagicMock()
    mock_table.insert.return_value.execute.return_value = mock_response
    mock_client.table.return_value = mock_table

    repo = RawDocumentRepository(client=mock_client)
    saved_doc = repo.save(doc)

    mock_client.table.assert_called_once_with("raw_documents")
    mock_table.insert.assert_called_once_with(
        {
            "id": str(doc_id),
            "source": "linkedin",
            "document_type": "job_posting",
            "raw_content": "Looking for Python FastAPI developer",
            "source_url": "https://linkedin.com/jobs/123",
            "collected_at": "2026-07-24T12:00:00+00:00",
        }
    )

    assert isinstance(saved_doc, RawDocument)
    assert saved_doc.id == doc_id
    assert saved_doc.source == SourceType.LINKEDIN
    assert saved_doc.document_type == DocumentType.JOB_POSTING
    assert saved_doc.raw_content == "Looking for Python FastAPI developer"
    assert saved_doc.source_url == "https://linkedin.com/jobs/123"
    assert saved_doc.collected_at == now


def test_raw_document_repository_save_database_error():
    mock_client = create_mock_supabase_client()
    mock_client.table.side_effect = RuntimeError("Connection timeout")

    doc = RawDocument(
        source=SourceType.MANUAL,
        document_type=DocumentType.JOB_POSTING,
        raw_content="Content",
    )

    repo = RawDocumentRepository(client=mock_client)

    with pytest.raises(RepositoryError, match="Database error while saving RawDocument"):
        repo.save(doc)


def test_raw_document_repository_get_by_id_found():
    mock_client = create_mock_supabase_client()
    doc_id = uuid4()

    mock_response = MagicMock()
    mock_response.data = [
        {
            "id": str(doc_id),
            "source": "manual",
            "document_type": "job_posting",
            "raw_content": "Senior Python Engineer",
            "source_url": None,
            "collected_at": "2026-07-24T12:00:00Z",
        }
    ]

    mock_query = MagicMock()
    mock_query.eq.return_value.execute.return_value = mock_response
    mock_table = MagicMock()
    mock_table.select.return_value = mock_query
    mock_client.table.return_value = mock_table

    repo = RawDocumentRepository(client=mock_client)
    result = repo.get_by_id(doc_id)

    mock_client.table.assert_called_once_with("raw_documents")
    mock_table.select.assert_called_once_with("*")
    mock_query.eq.assert_called_once_with("id", str(doc_id))

    assert result is not None
    assert result.id == doc_id
    assert result.source == SourceType.MANUAL
    assert result.document_type == DocumentType.JOB_POSTING
    assert result.raw_content == "Senior Python Engineer"
    assert result.source_url is None


def test_raw_document_repository_get_by_id_not_found():
    mock_client = create_mock_supabase_client()
    mock_response = MagicMock()
    mock_response.data = []

    mock_query = MagicMock()
    mock_query.eq.return_value.execute.return_value = mock_response
    mock_table = MagicMock()
    mock_table.select.return_value = mock_query
    mock_client.table.return_value = mock_table

    repo = RawDocumentRepository(client=mock_client)
    result = repo.get_by_id(uuid4())

    assert result is None


def test_raw_document_repository_get_by_id_error():
    mock_client = create_mock_supabase_client()
    mock_client.table.side_effect = RuntimeError("DB failure")

    repo = RawDocumentRepository(client=mock_client)

    with pytest.raises(RepositoryError, match="Database error while retrieving RawDocument"):
        repo.get_by_id(uuid4())


# --- EvidenceRepository Tests ---

def test_evidence_repository_save_success():
    mock_client = create_mock_supabase_client()
    ev_id = uuid4()
    doc_id = uuid4()
    now = datetime(2026, 7, 24, 12, 0, 0, tzinfo=timezone.utc)

    evidence = Evidence(
        id=ev_id,
        category=EvidenceCategory.TECHNOLOGY,
        value="FastAPI",
        supporting_text="FastAPI required.",
        source_document_id=doc_id,
        confidence=1.0,
        extracted_by="JobEvidenceExtractor",
        extracted_at=now,
    )

    mock_response = MagicMock()
    mock_response.data = [
        {
            "id": str(ev_id),
            "category": "technology",
            "value": "FastAPI",
            "supporting_text": "FastAPI required.",
            "source_document_id": str(doc_id),
            "confidence": 1.0,
            "extracted_by": "JobEvidenceExtractor",
            "extracted_at": "2026-07-24T12:00:00+00:00",
        }
    ]

    mock_table = MagicMock()
    mock_table.insert.return_value.execute.return_value = mock_response
    mock_client.table.return_value = mock_table

    repo = EvidenceRepository(client=mock_client)
    saved = repo.save(evidence)

    mock_client.table.assert_called_once_with("evidence")
    mock_table.insert.assert_called_once_with(
        {
            "id": str(ev_id),
            "category": "technology",
            "value": "FastAPI",
            "supporting_text": "FastAPI required.",
            "source_document_id": str(doc_id),
            "confidence": 1.0,
            "extracted_by": "JobEvidenceExtractor",
            "extracted_at": "2026-07-24T12:00:00+00:00",
        }
    )

    assert isinstance(saved, Evidence)
    assert saved.id == ev_id
    assert saved.category == EvidenceCategory.TECHNOLOGY
    assert saved.value == "FastAPI"
    assert saved.supporting_text == "FastAPI required."
    assert saved.source_document_id == doc_id
    assert saved.confidence == 1.0
    assert saved.extracted_by == "JobEvidenceExtractor"
    assert saved.extracted_at == now


def test_evidence_repository_save_batch_success():
    mock_client = create_mock_supabase_client()
    doc_id = uuid4()
    ev1_id = uuid4()
    ev2_id = uuid4()

    ev1 = Evidence(
        id=ev1_id,
        category=EvidenceCategory.TECHNOLOGY,
        value="Python",
        supporting_text="Python",
        source_document_id=doc_id,
    )
    ev2 = Evidence(
        id=ev2_id,
        category=EvidenceCategory.REMOTE_POLICY,
        value="Remote",
        supporting_text="Remote position",
        source_document_id=doc_id,
    )

    mock_response = MagicMock()
    mock_response.data = [
        {
            "id": str(ev1_id),
            "category": "technology",
            "value": "Python",
            "supporting_text": "Python",
            "source_document_id": str(doc_id),
            "confidence": 1.0,
            "extracted_by": "DocumentIntakeAgent",
            "extracted_at": "2026-07-24T12:00:00Z",
        },
        {
            "id": str(ev2_id),
            "category": "remote_policy",
            "value": "Remote",
            "supporting_text": "Remote position",
            "source_document_id": str(doc_id),
            "confidence": 1.0,
            "extracted_by": "DocumentIntakeAgent",
            "extracted_at": "2026-07-24T12:00:00Z",
        },
    ]

    mock_table = MagicMock()
    mock_table.insert.return_value.execute.return_value = mock_response
    mock_client.table.return_value = mock_table

    repo = EvidenceRepository(client=mock_client)
    saved_batch = repo.save_batch([ev1, ev2])

    assert len(saved_batch) == 2
    assert saved_batch[0].id == ev1_id
    assert saved_batch[0].category == EvidenceCategory.TECHNOLOGY
    assert saved_batch[1].id == ev2_id
    assert saved_batch[1].category == EvidenceCategory.REMOTE_POLICY


def test_evidence_repository_save_batch_empty():
    mock_client = create_mock_supabase_client()
    repo = EvidenceRepository(client=mock_client)

    result = repo.save_batch([])
    assert result == []
    mock_client.table.assert_not_called()


def test_evidence_repository_get_by_id_found():
    mock_client = create_mock_supabase_client()
    ev_id = uuid4()
    doc_id = uuid4()

    mock_response = MagicMock()
    mock_response.data = [
        {
            "id": str(ev_id),
            "category": "job_title",
            "value": "Software Engineer",
            "supporting_text": "Role: Software Engineer",
            "source_document_id": str(doc_id),
            "confidence": 1.0,
            "extracted_by": "JobEvidenceExtractor",
            "extracted_at": "2026-07-24T12:00:00+00:00",
        }
    ]

    mock_query = MagicMock()
    mock_query.eq.return_value.execute.return_value = mock_response
    mock_table = MagicMock()
    mock_table.select.return_value = mock_query
    mock_client.table.return_value = mock_table

    repo = EvidenceRepository(client=mock_client)
    result = repo.get_by_id(ev_id)

    assert result is not None
    assert result.id == ev_id
    assert result.category == EvidenceCategory.JOB_TITLE
    assert result.value == "Software Engineer"
    assert result.source_document_id == doc_id


def test_evidence_repository_get_by_id_not_found():
    mock_client = create_mock_supabase_client()
    mock_response = MagicMock()
    mock_response.data = []

    mock_query = MagicMock()
    mock_query.eq.return_value.execute.return_value = mock_response
    mock_table = MagicMock()
    mock_table.select.return_value = mock_query
    mock_client.table.return_value = mock_table

    repo = EvidenceRepository(client=mock_client)
    result = repo.get_by_id(uuid4())

    assert result is None


def test_evidence_repository_get_by_document_id():
    mock_client = create_mock_supabase_client()
    doc_id = uuid4()
    ev_id = uuid4()

    mock_response = MagicMock()
    mock_response.data = [
        {
            "id": str(ev_id),
            "category": "skill",
            "value": "PostgreSQL",
            "supporting_text": "Knowledge of PostgreSQL",
            "source_document_id": str(doc_id),
            "confidence": 0.95,
            "extracted_by": "JobEvidenceExtractor",
            "extracted_at": "2026-07-24T12:00:00+00:00",
        }
    ]

    mock_query = MagicMock()
    mock_query.eq.return_value.execute.return_value = mock_response
    mock_table = MagicMock()
    mock_table.select.return_value = mock_query
    mock_client.table.return_value = mock_table

    repo = EvidenceRepository(client=mock_client)
    results = repo.get_by_document_id(doc_id)

    mock_client.table.assert_called_once_with("evidence")
    mock_table.select.assert_called_once_with("*")
    mock_query.eq.assert_called_once_with("source_document_id", str(doc_id))

    assert len(results) == 1
    assert results[0].id == ev_id
    assert results[0].category == EvidenceCategory.SKILL
    assert results[0].value == "PostgreSQL"
    assert results[0].confidence == 0.95


def test_evidence_repository_database_errors():
    mock_client = create_mock_supabase_client()
    mock_client.table.side_effect = RuntimeError("Network partition")

    repo = EvidenceRepository(client=mock_client)
    ev = Evidence(
        category=EvidenceCategory.SALARY,
        value="$120k",
        supporting_text="Salary: $120k",
        source_document_id=uuid4(),
    )

    with pytest.raises(RepositoryError, match="Database error while saving Evidence"):
        repo.save(ev)

    with pytest.raises(RepositoryError, match="Database error while retrieving Evidence"):
        repo.get_by_id(uuid4())

    with pytest.raises(RepositoryError, match="Database error while retrieving Evidence for document"):
        repo.get_by_document_id(uuid4())
