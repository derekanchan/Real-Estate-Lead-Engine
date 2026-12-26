from datetime import datetime, timezone
from uuid import uuid4

import pytest

from app.domain.opportunity_identity import (
    DeduplicationStatus,
    IdentityMatchType,
    OpportunityIdentity,
)
from app.domain.opportunity_intake import (
    NormalizedOpportunity,
    SourceProvenance,
)
from app.domain.raw_document import SourceType
from app.services.opportunity_deduplication import OpportunityDeduplicationService


@pytest.fixture
def dedup_service():
    return OpportunityDeduplicationService()


def create_mock_normalized_opportunity(
    source_name: str = "greenhouse_stripe",
    source_type: SourceType = SourceType.COMPANY_WEBSITE,
    external_id: str | None = "gh-101",
    source_url: str | None = "https://boards.greenhouse.io/stripe/jobs/101",
    raw_content: str = "Senior Backend Engineer at Stripe, Remote",
    title: str | None = "Senior Backend Engineer",
    company_name: str | None = "Stripe",
    location_raw: str | None = "Remote",
    employment_type_raw: str | None = "Full-time",
) -> NormalizedOpportunity:
    provenance = SourceProvenance.create(
        source_type=source_type,
        source_name=source_name,
        raw_content=raw_content,
        source_url=source_url,
        external_id=external_id,
    )
    return NormalizedOpportunity(
        source_type=source_type,
        source_name=source_name,
        raw_content=raw_content,
        provenance=provenance,
        external_id=external_id,
        source_url=source_url,
        title=title,
        company_name=company_name,
        location_raw=location_raw,
        employment_type_raw=employment_type_raw,
    )


# -------------------------------------------------------------------
# Priority 1: Exact Source Identity Match (source_name + external_id)
# -------------------------------------------------------------------

def test_exact_source_and_external_id_duplicate(dedup_service):
    incoming = create_mock_normalized_opportunity(
        source_name="greenhouse_stripe",
        external_id="gh-101",
        raw_content="Senior Backend Engineer at Stripe",
    )
    existing_id = dedup_service.build_identity(incoming)

    decision = dedup_service.evaluate(incoming, [existing_id])

    assert decision.status == DeduplicationStatus.DUPLICATE
    assert decision.match_type == IdentityMatchType.SOURCE_EXTERNAL_ID
    assert decision.canonical_opportunity_id == existing_id.canonical_opportunity_id
    assert decision.confidence == 1.0
    assert decision.is_duplicate


def test_exact_source_and_external_id_with_modified_content_produces_update(dedup_service):
    original = create_mock_normalized_opportunity(
        source_name="greenhouse_stripe",
        external_id="gh-101",
        raw_content="Version 1: Senior Backend Engineer at Stripe ($150k)",
    )
    existing_id = dedup_service.build_identity(original)

    # Incoming record from same source & external_id, but with updated salary
    incoming = create_mock_normalized_opportunity(
        source_name="greenhouse_stripe",
        external_id="gh-101",
        raw_content="Version 2: Senior Backend Engineer at Stripe ($170k)",
    )

    decision = dedup_service.evaluate(incoming, [existing_id])

    assert decision.status == DeduplicationStatus.UPDATE
    assert decision.match_type == IdentityMatchType.SOURCE_EXTERNAL_ID
    assert decision.canonical_opportunity_id == existing_id.canonical_opportunity_id
    assert decision.confidence == 1.0
    assert decision.is_update


def test_different_source_with_same_external_id_not_duplicate_on_source_id(dedup_service):
    # Provider A has "job-101" (Marketing), Provider B has "job-101" (Engineering)
    record_a = create_mock_normalized_opportunity(
        source_name="linkedin",
        external_id="job-101",
        raw_content="Marketing Lead at Acme",
        title="Marketing Lead",
        company_name="Acme",
        source_url="https://linkedin.com/jobs/101",
    )
    existing_id_a = dedup_service.build_identity(record_a)

    record_b = create_mock_normalized_opportunity(
        source_name="lever_other",
        external_id="job-101",
        raw_content="Staff SRE at Beta",
        title="Staff SRE",
        company_name="Beta",
        source_url="https://lever.co/beta/101",
    )

    decision = dedup_service.evaluate(record_b, [existing_id_a])

    # External ID matching is strictly source-scoped
    assert decision.match_type != IdentityMatchType.SOURCE_EXTERNAL_ID
    assert decision.status == DeduplicationStatus.NEW
    assert decision.canonical_opportunity_id != existing_id_a.canonical_opportunity_id


# -------------------------------------------------------------------
# Priority 2: Canonical URL Match
# -------------------------------------------------------------------

def test_canonical_url_match_duplicate(dedup_service):
    existing = create_mock_normalized_opportunity(
        source_name="feed_a",
        external_id=None,
        source_url="https://jobs.example.com/view/500?utm_source=rss",
        raw_content="Cloud Architect",
    )
    existing_id = dedup_service.build_identity(existing)

    # Incoming with different tracking params, same canonical URL
    incoming = create_mock_normalized_opportunity(
        source_name="feed_b",
        external_id=None,
        source_url="HTTPS://Jobs.Example.Com/view/500?utm_source=twitter&ref=123",
        raw_content="Cloud Architect",
    )

    decision = dedup_service.evaluate(incoming, [existing_id])

    assert decision.status == DeduplicationStatus.DUPLICATE
    assert decision.match_type == IdentityMatchType.CANONICAL_URL
    assert decision.canonical_opportunity_id == existing_id.canonical_opportunity_id


# -------------------------------------------------------------------
# Priority 3: Exact Content Hash Match
# -------------------------------------------------------------------

def test_exact_content_hash_match_duplicate(dedup_service):
    content = "Unique Job Description for Cryptography Researcher at Protocol Labs."
    existing = create_mock_normalized_opportunity(
        source_name="source_x",
        external_id="x-1",
        source_url="https://x.com/1",
        raw_content=content,
    )
    existing_id = dedup_service.build_identity(existing)

    incoming = create_mock_normalized_opportunity(
        source_name="source_y",
        external_id="y-2",
        source_url="https://y.com/2",
        raw_content=content,
    )

    decision = dedup_service.evaluate(incoming, [existing_id])

    assert decision.status == DeduplicationStatus.DUPLICATE
    assert decision.match_type == IdentityMatchType.CONTENT_HASH
    assert decision.canonical_opportunity_id == existing_id.canonical_opportunity_id


# -------------------------------------------------------------------
# Priority 4: Canonical Fingerprint Cross-Source Matching
# -------------------------------------------------------------------

def test_cross_source_canonical_fingerprint_merge_candidate(dedup_service):
    # Same job across LinkedIn and Company Careers
    existing = create_mock_normalized_opportunity(
        source_name="linkedin",
        external_id="li-999",
        source_url="https://linkedin.com/jobs/999",
        raw_content="Senior WordPress Developer at Acme Corp, Mumbai.",
        title="Senior WordPress Developer",
        company_name="Acme Corp",
        location_raw="Mumbai",
        employment_type_raw="Full-time",
    )
    existing_id = dedup_service.build_identity(existing)

    incoming = create_mock_normalized_opportunity(
        source_name="company_careers",
        external_id="acme-001",
        source_url="https://acme.com/careers/001",
        raw_content="Acme Careers: We are hiring a Senior WordPress Developer in Mumbai.",
        title="Senior WordPress Developer",
        company_name="Acme Corp.",
        location_raw="Mumbai",
        employment_type_raw="Full-time",
    )

    decision = dedup_service.evaluate(incoming, [existing_id])

    assert decision.status == DeduplicationStatus.MERGE_CANDIDATE
    assert decision.match_type == IdentityMatchType.CANONICAL_FINGERPRINT
    assert decision.canonical_opportunity_id == existing_id.canonical_opportunity_id
    assert decision.is_merge_candidate


# -------------------------------------------------------------------
# False Positive Protection Tests
# -------------------------------------------------------------------

def test_false_positive_protection_mumbai_vs_remote_not_merged(dedup_service):
    existing_mumbai = create_mock_normalized_opportunity(
        source_name="source_a",
        external_id=None,
        source_url="https://a.com/job1",
        title="Senior WordPress Developer",
        company_name="Acme Corp",
        location_raw="Mumbai",
        raw_content="Senior WordPress Developer at Acme Corp in Mumbai office",
    )
    existing_id = dedup_service.build_identity(existing_mumbai)

    incoming_remote = create_mock_normalized_opportunity(
        source_name="source_b",
        external_id=None,
        source_url="https://b.com/job2",
        title="Senior WordPress Developer",
        company_name="Acme Corp",
        location_raw="Remote",
        raw_content="Senior WordPress Developer at Acme Corp - 100% remote anywhere",
    )

    decision = dedup_service.evaluate(incoming_remote, [existing_id])

    # Location differs materially -> Must NOT be merged
    assert decision.status == DeduplicationStatus.NEW
    assert decision.match_type == IdentityMatchType.NONE
    assert decision.canonical_opportunity_id != existing_id.canonical_opportunity_id


def test_false_positive_protection_marketing_vs_senior_marketing_not_merged(dedup_service):
    existing = create_mock_normalized_opportunity(
        source_name="source_a",
        external_id=None,
        source_url="https://a.com/job1",
        title="Marketing Manager",
        company_name="Acme Corp",
        raw_content="Marketing Manager leading campaign operations at Acme",
    )
    existing_id = dedup_service.build_identity(existing)

    incoming = create_mock_normalized_opportunity(
        source_name="source_b",
        external_id=None,
        source_url="https://b.com/job2",
        title="Senior Marketing Manager",
        company_name="Acme Corp",
        raw_content="Senior Marketing Manager leading global executive brand strategy at Acme",
    )

    decision = dedup_service.evaluate(incoming, [existing_id])

    assert decision.status == DeduplicationStatus.NEW
    assert decision.canonical_opportunity_id != existing_id.canonical_opportunity_id


def test_invariants_deduplication_never_performs_intelligence(dedup_service):
    methods = dir(dedup_service)
    for forbidden in ("score", "recommend", "evaluate_scope", "apply_constraints", "select_queue"):
        assert forbidden not in methods, f"Forbidden intelligence method '{forbidden}' found on DeduplicationService"


# -------------------------------------------------------------------
# Level-4 Invariant Regression Tests
# -------------------------------------------------------------------

def test_same_source_different_external_ids_never_merge_level_4(dedup_service):
    """
    Invariant: For the SAME source, two records with different non-empty external IDs
    must NEVER merge through Level 4, even if their canonical fingerprints match.
    """
    existing = create_mock_normalized_opportunity(
        source_name="test_source",
        external_id="PAY-101",
        source_url="https://acme.com/jobs/PAY-101",
        title="Senior Software Engineer",
        company_name="Acme",
        location_raw="Mumbai",
        employment_type_raw="Full Time",
        raw_content="Payments Platform Team - Requisition PAY-101.",
    )
    existing_id = dedup_service.build_identity(existing)

    incoming = create_mock_normalized_opportunity(
        source_name="test_source",
        external_id="INFRA-204",
        source_url="https://acme.com/jobs/INFRA-204",
        title="Senior Software Engineer",
        company_name="Acme",
        location_raw="Mumbai",
        employment_type_raw="Full Time",
        raw_content="Core Infrastructure Team - Requisition INFRA-204.",
    )

    decision = dedup_service.evaluate(incoming, [existing_id])

    assert decision.status == DeduplicationStatus.NEW
    assert decision.canonical_opportunity_id != existing_id.canonical_opportunity_id
    assert decision.match_type == IdentityMatchType.NONE


def test_same_source_missing_external_ids_fingerprint_merge_eligible(dedup_service):
    """
    Missing/empty external IDs remain eligible for normal Level-4 fingerprint matching.
    """
    existing = create_mock_normalized_opportunity(
        source_name="test_source",
        external_id=None,
        source_url="https://acme.com/jobs/1",
        title="Senior Software Engineer",
        company_name="Acme",
        location_raw="Mumbai",
        employment_type_raw="Full Time",
        raw_content="Job description variant 1.",
    )
    existing_id = dedup_service.build_identity(existing)

    incoming = create_mock_normalized_opportunity(
        source_name="test_source",
        external_id=None,
        source_url="https://acme.com/jobs/2",
        title="Senior Software Engineer",
        company_name="Acme",
        location_raw="Mumbai",
        employment_type_raw="Full Time",
        raw_content="Job description variant 2.",
    )

    decision = dedup_service.evaluate(incoming, [existing_id])

    assert decision.status == DeduplicationStatus.MERGE_CANDIDATE
    assert decision.canonical_opportunity_id == existing_id.canonical_opportunity_id
    assert decision.match_type == IdentityMatchType.CANONICAL_FINGERPRINT
