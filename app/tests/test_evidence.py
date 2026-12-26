from uuid import uuid4

from app.domain.evidence import (
    Evidence,
    EvidenceCategory,
)


def test_evidence_creation():

    evidence = Evidence(
        category=EvidenceCategory.TECHNOLOGY,
        value="FastAPI",
        supporting_text="Experience with FastAPI required.",
        source_document_id=uuid4(),
    )

    assert evidence.category == EvidenceCategory.TECHNOLOGY
    assert evidence.value == "FastAPI"
    assert evidence.confidence == 1.0
    assert evidence.id is not None