from app.domain.raw_document import (
    RawDocument,
    SourceType,
    DocumentType,
)


def test_raw_document_creation():
    document = RawDocument(
        source=SourceType.LINKEDIN,
        document_type=DocumentType.JOB_POSTING,
        raw_content="Senior Python Developer",
    )

    assert document.source == SourceType.LINKEDIN
    assert document.document_type == DocumentType.JOB_POSTING
    assert document.raw_content == "Senior Python Developer"
    assert document.id is not None
    assert document.collected_at is not None