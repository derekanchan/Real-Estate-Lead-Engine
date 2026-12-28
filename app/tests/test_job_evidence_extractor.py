from app.domain.evidence import EvidenceCategory
from app.domain.raw_document import (
    DocumentType,
    RawDocument,
    SourceType,
)
from app.services.job_evidence_extractor import JobEvidenceExtractor


def test_job_evidence_extractor():
    document = RawDocument(
        source=SourceType.MANUAL,
        document_type=DocumentType.JOB_POSTING,
        raw_content="""Position: Workflow Automation Specialist

We need someone with Python, n8n and FastAPI.

This is a fully remote position.
""",
    )

    extractor = JobEvidenceExtractor()

    evidence = extractor.extract(document)

    categories = [item.category for item in evidence]
    values = [item.value for item in evidence]

    assert EvidenceCategory.JOB_TITLE in categories
    assert EvidenceCategory.TECHNOLOGY in categories
    assert EvidenceCategory.REMOTE_POLICY in categories

    assert "Workflow Automation Specialist" in values
    assert "Python" in values
    assert "n8n" in values
    assert "FastAPI" in values
    assert "Remote" in values

    for item in evidence:
        assert item.source_document_id == document.id
        assert item.supporting_text
        assert item.confidence == 1.0
        assert item.extracted_by == "JobEvidenceExtractor"


def test_real_estate_broker_evidence_extraction():
    document = RawDocument(
        source=SourceType.MANUAL,
        document_type=DocumentType.JOB_POSTING,
        raw_content=(
            "Commercial Real Estate Broker — Mumbai / Thane Corridor. "
            "Seeking a seasoned property advisor to source off-market residential "
            "and mixed-use development plots in Mira Road East, Ghodbunder Road, and Thane West. "
            "Requirements: 5+ years of MahaRERA compliance experience, direct developer "
            "relationships, deal structuring from LOI to registration, and proficiency in "
            "CRM pipeline tracking. Compensation: retainer plus 2% brokerage on closed transactions."
        ),
    )

    extractor = JobEvidenceExtractor()
    evidence = extractor.extract(document)

    assert len(evidence) > 0
    by_category = {}
    for item in evidence:
        by_category.setdefault(item.category, set()).add(item.value)
        assert item.source_document_id == document.id
        assert item.supporting_text
        assert item.confidence == 1.0
        assert item.extracted_by == "JobEvidenceExtractor"

    assert "Commercial Real Estate Broker" in by_category[EvidenceCategory.JOB_TITLE]

    locations = by_category[EvidenceCategory.LOCATION]
    for expected_loc in ("Mumbai / Thane Corridor", "Mumbai", "Mira Road East", "Ghodbunder Road", "Thane West"):
        assert expected_loc in locations

    skills = by_category[EvidenceCategory.SKILL]
    for expected_skill in (
        "Commercial Real Estate",
        "Residential",
        "Mixed-Use",
        "Development Plots",
        "Off-Market",
        "MahaRERA",
        "LOI",
        "Registration",
        "Deal Structuring",
        "Developer Relationships",
        "CRM Pipeline Tracking",
    ):
        assert expected_skill in skills

    assert "5+ years" in by_category[EvidenceCategory.EXPERIENCE]
    assert any("retainer" in v.lower() and "2% brokerage" in v.lower() for v in by_category[EvidenceCategory.SALARY])