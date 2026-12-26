from __future__ import annotations

import pytest

from app.core.config import ProfileSettings
from app.profiles import (
    ProfileConfigurationError,
    ProfileLeadScorer,
    load_market_profile,
)


def test_load_us_real_estate_profile() -> None:
    profile = load_market_profile("us_real_estate")
    assert profile.market == "us"
    assert profile.currency == "USD"
    assert profile.matches_postal_code("78701") is True
    assert profile.matches_postal_code("78701-1234") is True
    assert profile.matches_postal_code("560066") is False
    assert abs(sum(profile.scoring_weights.values()) - 1.0) < 0.01


def test_load_india_real_estate_profile() -> None:
    profile = load_market_profile("india_real_estate")
    assert profile.market == "india"
    assert profile.currency == "INR"
    assert profile.matches_postal_code("560066") is True
    assert profile.matches_postal_code("060066") is False
    assert profile.matches_postal_code("78701") is False
    assert profile.matches_rera_id("PRM/KA/RERA/1251/446/PR/210219/003940") is True
    assert abs(sum(profile.scoring_weights.values()) - 1.0) < 0.01


def test_load_example_profile_template() -> None:
    profile = load_market_profile("example_profile")
    assert profile.market == "example_market"
    assert abs(sum(profile.scoring_weights.values()) - 1.0) < 0.01


def test_active_profile_selected_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ACTIVE_PROFILE", "india_real_estate")
    settings = ProfileSettings.from_env()
    assert settings.active_profile == "india_real_estate"
    profile = load_market_profile()
    assert profile.market == "india"


def test_missing_profile_raises_error() -> None:
    with pytest.raises(ProfileConfigurationError):
        load_market_profile("nonexistent_market_profile")


def test_us_scorer_evaluates_permit_and_brokerage_signals() -> None:
    profile = load_market_profile("us_real_estate")
    scorer = ProfileLeadScorer(profile)

    lead = {
        "id": "us-permit-101",
        "title": "Commercial Lease & Building Permit Expansion — Brokerage Hiring",
        "location": "Austin, TX",
        "zip_code": "78701",
        "property_type": "commercial",
        "transaction_status": "permit_issued",
        "permit_value_usd": 750000,
        "hiring_signal": True,
        "description": "Tenant improvement for 18,000 sqft commercial space; brokerage hiring local leasing directors.",
    }
    res = scorer.score_record(lead)

    assert res.disqualified is False
    assert res.currency == "USD"
    assert res.total_score >= 75.0
    assert res.priority_tier == "high"
    assert "Austin" in res.matched_locations
    assert "building permit" in res.matched_keywords


def test_india_scorer_evaluates_rera_crores_and_pin() -> None:
    profile = load_market_profile("india_real_estate")
    scorer = ProfileLeadScorer(profile)

    lead = {
        "id": "in-rera-201",
        "title": "Grade A Office & Ready to Move Commercial Floor in Whitefield",
        "location": "Whitefield, Bengaluru",
        "pin_code": "560066",
        "property_type": "office_it_park",
        "transaction_status": "ready_to_move",
        "rera_registration_id": "PRM/KA/RERA/1251/446/PR/210219/003940",
        "description": "2.4 Cr carpet area 3200 sq ft commercial lease inquiry.",
    }
    res = scorer.score_record(lead)

    assert res.disqualified is False
    assert res.currency == "INR"
    assert res.total_score >= 75.0
    assert res.priority_tier == "high"
    assert "Whitefield" in res.matched_locations


def test_negative_keyword_disqualifies_lead() -> None:
    profile = load_market_profile("india_real_estate")
    scorer = ProfileLeadScorer(profile)

    res = scorer.score_record({
        "id": "in-bad-1",
        "title": "Unregistered broker test entry",
        "location": "Bengaluru",
        "pin_code": "560001",
    })
    assert res.disqualified is True
    assert res.total_score == 0.0
    assert res.priority_tier == "disqualified"
