from dataclasses import FrozenInstanceError
from uuid import UUID, uuid4

import pytest

from app.domain.opportunity_identity import (
    CanonicalOpportunity,
    DeduplicationDecision,
    DeduplicationStatus,
    IdentityMatchType,
    OpportunityIdentity,
)
from app.domain.raw_document import SourceType
from app.services.opportunity_identity import (
    compute_canonical_fingerprint,
    normalize_canonical_url,
)


def test_url_normalization_rules():
    # 1. Scheme and Hostname Lowercasing
    url1 = "HTTPS://Boards.Greenhouse.IO/Stripe/Jobs/101"
    assert normalize_canonical_url(url1) == "https://boards.greenhouse.io/Stripe/Jobs/101"

    # 2. Port removal
    url2 = "http://example.com:80/job/1"
    assert normalize_canonical_url(url2) == "http://example.com/job/1"

    url3 = "https://example.com:443/job/1"
    assert normalize_canonical_url(url3) == "https://example.com/job/1"

    # 3. Fragment removal
    url4 = "https://example.com/job/1#apply-now"
    assert normalize_canonical_url(url4) == "https://example.com/job/1"

    # 4. Trailing slash normalization
    url5 = "https://example.com/job/1/"
    assert normalize_canonical_url(url5) == "https://example.com/job/1"

    # 5. Tracking parameter removal and query sorting
    url6 = "https://example.com/job/1?utm_source=linkedin&role_id=99&utm_campaign=spring&dept=eng"
    assert normalize_canonical_url(url6) == "https://example.com/job/1?dept=eng&role_id=99"

    # 6. Malformed & Empty URLs
    assert normalize_canonical_url("") is None
    assert normalize_canonical_url("   ") is None
    assert normalize_canonical_url(None) is None


def test_canonical_fingerprint_computation():
    # Exact match for identical fields
    fp1 = compute_canonical_fingerprint("Senior Python Developer", "Acme Corp", "Remote", "Contract")
    fp2 = compute_canonical_fingerprint("senior python developer", "Acme Corp.", "remote", "contract")
    assert fp1 == fp2

    # Different company produces different fingerprint
    fp3 = compute_canonical_fingerprint("Senior Python Developer", "Beta AI", "Remote", "Contract")
    assert fp1 != fp3

    # Different location produces different fingerprint (Mumbai vs Remote)
    fp_mumbai = compute_canonical_fingerprint("Senior WordPress Developer", "Acme", "Mumbai", "Full-time")
    fp_remote = compute_canonical_fingerprint("Senior WordPress Developer", "Acme", "Remote", "Full-time")
    assert fp_mumbai != fp_remote

    # Different title produces different fingerprint (Marketing vs Senior Marketing)
    fp_mkt = compute_canonical_fingerprint("Marketing Manager", "Acme", "Remote")
    fp_sr_mkt = compute_canonical_fingerprint("Senior Marketing Manager", "Acme", "Remote")
    assert fp_mkt != fp_sr_mkt


def test_opportunity_identity_immutability():
    can_id = uuid4()
    identity = OpportunityIdentity(
        canonical_opportunity_id=can_id,
        source_name="linkedin_feed",
        source_type=SourceType.LINKEDIN,
        content_hash="abc123hash",
        canonical_fingerprint="fp123",
        external_id="ext-001",
    )

    assert identity.canonical_opportunity_id == can_id
    assert identity.source_name == "linkedin_feed"

    with pytest.raises((FrozenInstanceError, AttributeError)):
        identity.source_name = "indeed"  # type: ignore


def test_deduplication_decision_validation():
    can_id = uuid4()
    with pytest.raises(ValueError, match="confidence must be between 0.0 and 1.0"):
        DeduplicationDecision(
            status=DeduplicationStatus.NEW,
            canonical_opportunity_id=can_id,
            match_type=IdentityMatchType.NONE,
            confidence=1.5,  # Invalid confidence
            reason="Invalid",
        )
