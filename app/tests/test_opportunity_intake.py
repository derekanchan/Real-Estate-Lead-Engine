from dataclasses import FrozenInstanceError
from datetime import datetime, timezone
import hashlib
from uuid import UUID, uuid4

import pytest

from app.domain.opportunity_intake import (
    IntakeStatus,
    NormalizedOpportunity,
    OpportunityIntakeResult,
    SourceOpportunityPayload,
    SourceProvenance,
)
from app.domain.raw_document import DocumentType, RawDocument, SourceType


def test_source_opportunity_payload_creation_and_immutability():
    payload = SourceOpportunityPayload(
        source_type=SourceType.LINKEDIN,
        source_name="linkedin_us_remote",
        raw_payload="Looking for Senior Python Developer...",
        source_url="https://linkedin.com/jobs/view/123",
        external_id="job-12345",
        source_metadata=(("platform", "linkedin"), ("feed_id", "feed-1")),
    )

    assert payload.source_type == SourceType.LINKEDIN
    assert payload.source_name == "linkedin_us_remote"
    assert payload.external_id == "job-12345"

    with pytest.raises((FrozenInstanceError, AttributeError)):
        payload.source_name = "indeed"  # type: ignore


def test_source_opportunity_payload_validation():
    with pytest.raises(ValueError, match="source_name must be a non-empty string"):
        SourceOpportunityPayload(
            source_type=SourceType.MANUAL,
            source_name="",
            raw_payload="Job content",
        )


def test_source_provenance_creation_and_hash():
    raw_text = "Senior Python Engineer, fully remote, $150k"
    expected_hash = hashlib.sha256(raw_text.encode("utf-8")).hexdigest()

    provenance = SourceProvenance.create(
        source_type=SourceType.COMPANY_WEBSITE,
        source_name="greenhouse_openai",
        raw_content=raw_text,
        source_url="https://boards.greenhouse.io/openai/jobs/123",
        external_id="gh-123",
        adapter_version="1.0.0",
    )

    assert provenance.source_type == SourceType.COMPANY_WEBSITE
    assert provenance.source_name == "greenhouse_openai"
    assert provenance.content_hash == expected_hash
    assert provenance.external_id == "gh-123"
    assert provenance.adapter_version == "1.0.0"

    with pytest.raises((FrozenInstanceError, AttributeError)):
        provenance.content_hash = "tampered"  # type: ignore


def test_normalized_opportunity_to_raw_document_bridge():
    raw_text = "Looking for Senior FastApi Developer."
    provenance = SourceProvenance.create(
        source_type=SourceType.LINKEDIN,
        source_name="linkedin_feed",
        raw_content=raw_text,
        source_url="https://linkedin.com/jobs/view/999",
    )
    doc_id = uuid4()
    now = datetime.now(timezone.utc)

    normalized = NormalizedOpportunity(
        id=doc_id,
        source_type=SourceType.LINKEDIN,
        source_name="linkedin_feed",
        raw_content=raw_text,
        provenance=provenance,
        source_url="https://linkedin.com/jobs/view/999",
        title="Senior FastAPI Developer",
        company_name="TechCorp",
        location_raw="Remote",
        employment_type_raw="Contract",
        ingested_at=now,
    )

    raw_doc = normalized.to_raw_document()

    assert isinstance(raw_doc, RawDocument)
    assert raw_doc.id == doc_id
    assert raw_doc.source == SourceType.LINKEDIN
    assert raw_doc.document_type == DocumentType.JOB_POSTING
    assert raw_doc.raw_content == raw_text
    assert raw_doc.source_url == "https://linkedin.com/jobs/view/999"
    assert raw_doc.collected_at == now


def test_normalized_opportunity_validation():
    provenance = SourceProvenance.create(
        source_type=SourceType.MANUAL,
        source_name="manual_entry",
        raw_content="Valid content",
    )
    with pytest.raises(ValueError, match="raw_content must not be empty"):
        NormalizedOpportunity(
            source_type=SourceType.MANUAL,
            source_name="manual_entry",
            raw_content="   ",
            provenance=provenance,
        )


def test_source_opportunity_payload_metadata_defensive_copy():
    meta_dict = {"category": "tech", "priority": "high"}
    payload = SourceOpportunityPayload(
        source_type=SourceType.INDEED,
        source_name="indeed_api",
        raw_payload="Full-stack Developer",
        source_metadata=meta_dict,
    )
    # Mutate original dict
    meta_dict["category"] = "finance"
    meta_dict["new_key"] = "tampered"

    stored_dict = dict(payload.source_metadata)
    assert stored_dict["category"] == "tech"
    assert "new_key" not in stored_dict


def test_source_opportunity_payload_invalid_source_type():
    with pytest.raises(ValueError, match="source_type must be an instance of SourceType enum"):
        SourceOpportunityPayload(
            source_type="INVALID_STRING",  # type: ignore
            source_name="some_source",
            raw_payload="Content",
        )


def test_normalized_opportunity_immutability():
    provenance = SourceProvenance.create(
        source_type=SourceType.MANUAL,
        source_name="manual_entry",
        raw_content="Valid content",
    )
    normalized = NormalizedOpportunity(
        source_type=SourceType.MANUAL,
        source_name="manual_entry",
        raw_content="Valid content",
        provenance=provenance,
        title="Developer",
    )
    with pytest.raises((FrozenInstanceError, AttributeError)):
        normalized.title = "Manager"  # type: ignore


def test_opportunity_intake_result_immutability():
    result = OpportunityIntakeResult(
        status=IntakeStatus.SUCCESS,
        is_partial=False,
    )
    assert result.status == IntakeStatus.SUCCESS
    with pytest.raises((FrozenInstanceError, AttributeError)):
        result.status = IntakeStatus.INVALID  # type: ignore
