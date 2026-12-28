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


def test_india_commercial_broker_retainer_and_stage_a_scoring() -> None:
    from app.domain.application_scope import ApplicationScope
    from app.domain.opportunity_recommendation import Recommendation
    from app.domain.raw_document import DocumentType, RawDocument, SourceType
    from app.services.application_scope_evaluator import DeterministicApplicationScopeEvaluator
    from app.services.job_evidence_extractor import JobEvidenceExtractor
    from app.services.opportunity_recommendation import OpportunityRecommendationService
    from app.services.opportunity_scoring import OpportunityScoringService

    doc = RawDocument(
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
    evidence = JobEvidenceExtractor().extract(doc)

    # Real-estate scope avoids marketing SUPPORT_FIT cap & unconfirmed work arrangement warning
    scope = ApplicationScope.real_estate()
    eval_res = DeterministicApplicationScopeEvaluator().evaluate(scope, evidence)
    score_res = OpportunityScoringService().score(scope=scope, deterministic_result=eval_res, evidence=evidence)
    rec_res = OpportunityRecommendationService().recommend(
        scope=scope,
        deterministic_result=eval_res,
        score_result=score_res,
        evidence=evidence,
    )

    assert score_res.overall_score > 70.0
    assert score_res.priority.value in ("high", "medium")
    assert rec_res.recommendation in (Recommendation.APPLY, Recommendation.REVIEW)
    assert "real estate lead" in score_res.explanation.lower()

    # Even with ApplicationScope.personalized(), real-estate leads bypass the 60.0 SUPPORT_FIT cap
    pers_scope = ApplicationScope.personalized()
    pers_eval = DeterministicApplicationScopeEvaluator().evaluate(pers_scope, evidence)
    pers_score = OpportunityScoringService().score(scope=pers_scope, deterministic_result=pers_eval, evidence=evidence)
    assert pers_score.overall_score == score_res.overall_score
    assert pers_score.overall_score > 70.0


def test_us_commercial_broker_retainer_and_stage_a_scoring() -> None:
    from app.domain.application_scope import ApplicationScope
    from app.domain.opportunity_recommendation import Recommendation
    from app.domain.raw_document import DocumentType, RawDocument, SourceType
    from app.services.application_scope_evaluator import DeterministicApplicationScopeEvaluator
    from app.services.job_evidence_extractor import JobEvidenceExtractor
    from app.services.opportunity_recommendation import OpportunityRecommendationService
    from app.services.opportunity_scoring import OpportunityScoringService

    doc = RawDocument(
        source=SourceType.MANUAL,
        document_type=DocumentType.JOB_POSTING,
        raw_content=(
            "Commercial Real Estate Broker — Austin / Dallas Corridor. "
            "Seeking a seasoned property advisor to source off-market multifamily "
            "and mixed-use development plots in Downtown Austin and Dallas. "
            "Requirements: 5+ years of building permit and zoning experience, direct developer "
            "relationships, deal structuring from LOI to escrow, and CRM pipeline tracking. "
            "Compensation: retainer plus 3% commission on closed transactions."
        ),
    )
    evidence = JobEvidenceExtractor().extract(doc)

    scope = ApplicationScope.real_estate()
    eval_res = DeterministicApplicationScopeEvaluator().evaluate(scope, evidence)
    score_res = OpportunityScoringService().score(scope=scope, deterministic_result=eval_res, evidence=evidence)
    rec_res = OpportunityRecommendationService().recommend(
        scope=scope,
        deterministic_result=eval_res,
        score_result=score_res,
        evidence=evidence,
    )

    assert "us profile" in score_res.explanation.lower()
    assert score_res.overall_score >= 75.0
    assert score_res.priority.value == "high"
    assert rec_res.recommendation == Recommendation.APPLY
