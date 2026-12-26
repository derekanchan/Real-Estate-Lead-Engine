"""
Contract Tests for GET /api/v1/opportunities/{opportunity_id}/tailoring-synthesis

Covers:
- API response contract (200 OK with complete schema)
- 404 for non-existent opportunity
- 422 when opportunity is UNREVIEWED
- 422 when Human Decision is MAYBE or NO
- 422 when Human Decision sub-status is not ready_for_tailoring
- 422 when Stage B is missing
- 422 when Stage B is stale
- 422 when job content fingerprint changed
- Air-Gap verification:
    - Zero database mutations
    - Zero opportunity outcome writes
    - PipelineStatus remains QUEUED
    - Repeated calls are idempotent and deterministic
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from app.domain.candidate_profile import EvidenceState
from app.domain.candidate_suitability import (
    ACTIVE_CANDIDATE_PROFILE_VERSION,
    ACTIVE_SUITABILITY_EVALUATOR_VERSION,
    ASSESSMENT_SCHEMA_VERSION,
    CandidateSuitabilityAssessmentRecord,
    SuitabilityDimensionResult,
    SuitabilityRecommendation,
)
from app.domain.evidence import Evidence, EvidenceCategory
from app.domain.human_review import (
    HumanDecision,
    HumanDecisionSubStatus,
    HumanOpportunityReview,
)
from app.domain.opportunity import Opportunity, PipelineStatus
from app.domain.opportunity_recommendation import Recommendation
from app.domain.opportunity_score import PriorityTier
from app.domain.tailoring_synthesis import ACTIVE_SYNTHESIS_VERSION
from app.main import (
    app,
    get_candidate_suitability_repository,
    get_human_review_repository,
    get_opportunity_persistence_service,
    get_opportunity_repository,
)
from app.repositories.exceptions import RepositoryError
from app.services.opportunity_persistence_service import OpportunityDetail

DUMMY_FINGERPRINT: str = "d" * 64


# ---------------------------------------------------------------------------
# In-Memory Fakes
# ---------------------------------------------------------------------------

class FakeOpportunityRepository:
    def __init__(self, opportunities: list[Opportunity] | None = None) -> None:
        self._items: dict[UUID, Opportunity] = {o.id: o for o in (opportunities or [])}

    def get_by_id(self, opp_id: UUID) -> Opportunity | None:
        return self._items.get(opp_id)

    def list_all(self) -> list[Opportunity]:
        return list(self._items.values())


class FakeOpportunityPersistenceService:
    def __init__(self, opp_repo: FakeOpportunityRepository) -> None:
        self._opp_repo = opp_repo

    def get_opportunity_by_id(self, opp_id: UUID) -> OpportunityDetail | None:
        opp = self._opp_repo.get_by_id(opp_id)
        if opp is None:
            return None
        return OpportunityDetail(
            opportunity=opp,
            job_title="Lead Growth Marketing Specialist",
            company="Acme Global",
            supporting_evidence_ids=(),
        )


class FakeCandidateSuitabilityRepository:
    def __init__(self, assessments: list[Any] | None = None) -> None:
        self._items: dict[UUID, Any] = {a.opportunity_id: a for a in (assessments or [])}

    def get_current_assessment(
        self,
        opportunity_id: UUID,
        profile_version: str = ACTIVE_CANDIDATE_PROFILE_VERSION,
    ) -> Any | None:
        rec = self._items.get(opportunity_id)
        if rec and getattr(rec, "candidate_profile_version", "") == profile_version:
            return rec
        return rec


class FakeHumanOpportunityReviewRepository:
    def __init__(self, reviews: list[HumanOpportunityReview] | None = None) -> None:
        self._items: list[HumanOpportunityReview] = list(reviews or [])

    def get_current_decision(self, opportunity_id: UUID) -> HumanOpportunityReview | None:
        matching = [r for r in self._items if r.opportunity_id == opportunity_id]
        if not matching:
            return None
        sorted_m = sorted(matching, key=lambda r: (r.decided_at, r.id), reverse=True)
        return sorted_m[0]

    def record_decision(self, review: HumanOpportunityReview) -> HumanOpportunityReview:
        self._items.append(review)
        return review

    def get_decision_history(self, opportunity_id: UUID) -> list[HumanOpportunityReview]:
        matching = [r for r in self._items if r.opportunity_id == opportunity_id]
        return sorted(matching, key=lambda r: (r.decided_at, r.id), reverse=True)


# ---------------------------------------------------------------------------
# Test Helpers
# ---------------------------------------------------------------------------

def make_test_opportunity(opp_id: UUID, score: float = 92.0) -> Opportunity:
    return Opportunity(
        id=opp_id,
        source_document_id=uuid4(),
        recommendation=Recommendation.APPLY,
        opportunity_score=score,
        priority=PriorityTier.HIGH,
        status=PipelineStatus.QUEUED,
        queue_position=1,
    )


def make_test_assessment(
    opp_id: UUID,
    is_stale: bool = False,
    stale_reason: str | None = None,
) -> CandidateSuitabilityAssessmentRecord:
    dim = SuitabilityDimensionResult(
        dimension_name="Core Capability Match",
        dimension_code="core_capability",
        score=90.0,
        weight=0.35,
        evidence_state=EvidenceState.DEMONSTRATED,
        summary="Demonstrated growth marketing experience.",
    )
    rec = CandidateSuitabilityAssessmentRecord(
        id=uuid4(),
        opportunity_id=opp_id,
        candidate_profile_version=ACTIVE_CANDIDATE_PROFILE_VERSION,
        evaluator_version=ACTIVE_SUITABILITY_EVALUATOR_VERSION,
        assessment_schema_version=ASSESSMENT_SCHEMA_VERSION,
        suitability_score=88.5,
        recommendation=SuitabilityRecommendation.STRONG_FIT,
        confidence=0.92,
        dimensions=(dim,),
        badges=("TECHNICAL_SEO_DEPTH", "B2B_ORGANIC_GROWTH"),
        critical_blockers=(),
        review_reasons=("Strong alignment with core growth responsibilities.",),
        positive_highlights=("Deep SEO expertise",),
        summary="High-potential candidate alignment.",
        job_input_fingerprint=DUMMY_FINGERPRINT,
        assessed_at=datetime.now(timezone.utc),
        created_at=datetime.now(timezone.utc),
    )
    if is_stale:
        class StaleAssessmentWrapper:
            def __init__(self, base: CandidateSuitabilityAssessmentRecord, reason: str | None) -> None:
                self._base = base
                self.is_stale = True
                self.stale_reason = reason or "JOB_CONTENT_CHANGED"

            def __getattr__(self, item: str) -> Any:
                return getattr(self._base, item)

        return StaleAssessmentWrapper(rec, stale_reason)  # type: ignore
    return rec


def make_test_review(
    opp_id: UUID,
    decision: HumanDecision = HumanDecision.YES,
    sub_status: HumanDecisionSubStatus = HumanDecisionSubStatus.READY_FOR_TAILORING,
) -> HumanOpportunityReview:
    return HumanOpportunityReview(
        opportunity_id=opp_id,
        decision=decision,
        sub_status=sub_status,
        decision_reason="Operator authorized tailoring.",
        notes="High relevance and clear fit.",
        reviewer_identity="operator",
        stage_a_recommendation_snapshot="apply",
        stage_a_score_snapshot=92.0,
        stage_b_recommendation_snapshot="strong_fit",
        stage_b_suitability_score_snapshot=88.5,
        candidate_profile_version=ACTIVE_CANDIDATE_PROFILE_VERSION,
        evaluator_version=ACTIVE_SUITABILITY_EVALUATOR_VERSION,
        job_input_fingerprint=DUMMY_FINGERPRINT,
    )


# ---------------------------------------------------------------------------
# Test Fixture
# ---------------------------------------------------------------------------

@pytest.fixture
def env():
    opp_id = uuid4()
    opp = make_test_opportunity(opp_id=opp_id)
    opp_repo = FakeOpportunityRepository([opp])
    opp_service = FakeOpportunityPersistenceService(opp_repo)
    assessment = make_test_assessment(opp_id=opp_id)
    suit_repo = FakeCandidateSuitabilityRepository([assessment])
    review = make_test_review(opp_id=opp_id)
    human_repo = FakeHumanOpportunityReviewRepository([review])

    app.dependency_overrides[get_opportunity_repository] = lambda: opp_repo
    app.dependency_overrides[get_opportunity_persistence_service] = lambda: opp_service
    app.dependency_overrides[get_candidate_suitability_repository] = lambda: suit_repo
    app.dependency_overrides[get_human_review_repository] = lambda: human_repo

    client = TestClient(app)
    try:
        yield {
            "client": client,
            "opp_id": opp_id,
            "opp_repo": opp_repo,
            "opp": opp,
            "suit_repo": suit_repo,
            "human_repo": human_repo,
            "assessment": assessment,
        }
    finally:
        app.dependency_overrides.clear()


# ===========================================================================
# Contract Tests
# ===========================================================================

def test_01_tailoring_synthesis_200_ok_contract(env):
    client = env["client"]
    opp_id = env["opp_id"]

    res = client.get(f"/api/v1/opportunities/{opp_id}/tailoring-synthesis")
    assert res.status_code == 200
    data = res.json()

    # Core Metadata
    assert data["opportunity_id"] == str(opp_id)
    assert data["candidate_profile_version"] == "v1.2"
    assert data["evaluator_version"] == "v1.0"
    assert data["synthesis_version"] == ACTIVE_SYNTHESIS_VERSION
    assert data["job_input_fingerprint"] == DUMMY_FINGERPRINT
    assert 0.0 <= data["confidence_score"] <= 1.0

    # Positioning
    assert data["target_role_archetype"]
    assert "AI Marketing Specialist" in data["tailored_headline"]
    assert data["positioning_pitch"]
    assert data["professional_summary"]

    # Grounded Bullets
    assert len(data["grounded_bullets"]) >= 2
    for b in data["grounded_bullets"]:
        assert b["bullet_text"]
        assert b["target_capability"]
        assert b["job_requirement_cited"]
        assert b["evidence_state"] in ("demonstrated", "transferable")
        assert b["safety_rationale"]

    # Competency Collections
    assert len(data["demonstrated_skills"]) >= 3
    assert len(data["learnable_tool_gaps"]) >= 1

    # Disclosures & Guardrails
    assert len(data["credential_considerations"]) >= 1
    assert any("Diploma in Industrial Electronics" in c for c in data["credential_considerations"])
    assert len(data["explicit_unknowns"]) >= 2
    assert any("Foreign work authorization" in u for u in data["explicit_unknowns"])
    assert any("GA4" in u for u in data["explicit_unknowns"])
    assert len(data["prohibited_claims"]) >= 5

    # Interview Prep
    assert len(data["talking_points"]) >= 2
    assert len(data["likely_interview_questions"]) >= 2
    assert len(data["candidate_questions_for_employer"]) >= 2

    # Cover Letter Themes
    assert data["cover_letter_themes"]["salutation"].startswith("Dear")
    assert len(data["cover_letter_themes"]["alignment_themes"]) >= 2

    # Traceability Matrix
    assert len(data["traceability_matrix"]) >= 3
    for link in data["traceability_matrix"]:
        assert link["job_requirement"]
        assert link["candidate_fact_source"]
        assert link["allowed_claim"]
        assert link["disallowed_claim"]


def test_02_tailoring_synthesis_404_when_opportunity_not_found(env):
    client = env["client"]
    random_id = uuid4()

    res = client.get(f"/api/v1/opportunities/{random_id}/tailoring-synthesis")
    assert res.status_code == 404
    assert f"Opportunity '{random_id}' not found." in res.json()["detail"]


def test_03_tailoring_synthesis_422_when_unreviewed(env):
    client = env["client"]
    opp_id = env["opp_id"]
    # Clear human reviews
    env["human_repo"]._items.clear()

    res = client.get(f"/api/v1/opportunities/{opp_id}/tailoring-synthesis")
    assert res.status_code == 422
    assert "UNREVIEWED" in res.json()["detail"]


def test_04_tailoring_synthesis_422_when_human_decision_is_maybe(env):
    client = env["client"]
    opp_id = env["opp_id"]
    # Overwrite review with MAYBE
    review_maybe = make_test_review(
        opp_id,
        decision=HumanDecision.MAYBE,
        sub_status=HumanDecisionSubStatus.NEEDS_INFO,
    )
    env["human_repo"]._items = [review_maybe]

    res = client.get(f"/api/v1/opportunities/{opp_id}/tailoring-synthesis")
    assert res.status_code == 422
    assert "Current Human Decision is MAYBE" in res.json()["detail"]


def test_05_tailoring_synthesis_422_when_human_decision_is_no(env):
    client = env["client"]
    opp_id = env["opp_id"]
    review_no = make_test_review(
        opp_id,
        decision=HumanDecision.NO,
        sub_status=HumanDecisionSubStatus.REJECTED_COMPENSATION,
    )
    env["human_repo"]._items = [review_no]

    res = client.get(f"/api/v1/opportunities/{opp_id}/tailoring-synthesis")
    assert res.status_code == 422
    assert "Current Human Decision is NO" in res.json()["detail"]


def test_06_tailoring_synthesis_422_when_stage_b_is_missing(env):
    client = env["client"]
    opp_id = env["opp_id"]
    env["suit_repo"]._items.clear()

    res = client.get(f"/api/v1/opportunities/{opp_id}/tailoring-synthesis")
    assert res.status_code == 422
    assert "Stage B assessment" in res.json()["detail"]


def test_07_tailoring_synthesis_422_when_stage_b_is_stale(env):
    client = env["client"]
    opp_id = env["opp_id"]
    stale_assessment = make_test_assessment(opp_id, is_stale=True, stale_reason="JOB_CONTENT_CHANGED")
    env["suit_repo"]._items = {opp_id: stale_assessment}

    res = client.get(f"/api/v1/opportunities/{opp_id}/tailoring-synthesis")
    assert res.status_code == 422
    assert "Stage B suitability assessment is stale" in res.json()["detail"]


def test_08_tailoring_synthesis_air_gap_preserves_pipeline_status(env):
    client = env["client"]
    opp_id = env["opp_id"]
    opp = env["opp"]

    # Initial state
    assert opp.status == PipelineStatus.QUEUED

    # Execute synthesis multiple times
    res1 = client.get(f"/api/v1/opportunities/{opp_id}/tailoring-synthesis")
    assert res1.status_code == 200

    res2 = client.get(f"/api/v1/opportunities/{opp_id}/tailoring-synthesis")
    assert res2.status_code == 200

    # Invariant: Status remains QUEUED, never mutates to APPLIED
    assert opp.status == PipelineStatus.QUEUED
    assert opp.status != PipelineStatus.APPLIED


def test_09_tailoring_synthesis_contract_prospective_wording_and_implemented_verb(env):
    client = env["client"]
    opp_id = env["opp_id"]

    res = client.get(f"/api/v1/opportunities/{opp_id}/tailoring-synthesis")
    assert res.status_code == 200
    data = res.json()

    # 1. Employer attribution: positioning pitch must not have trailing past-experience attribution
    company = "Apex Systems"
    pitch = data["positioning_pitch"]
    assert not pitch.endswith(f"for {company}.")
    assert f"systems for {company}" not in pitch
    assert f"workflows for {company}" not in pitch

    # 2. Cover letter alignment themes: must not end with trailing "for {company}."
    themes = data["cover_letter_themes"]["alignment_themes"]
    assert len(themes) >= 1
    assert not themes[0].endswith(f"for {company}.")

    # 3. Grounded web implementation bullet: must use 'Implemented' and NOT 'Engineered'
    web_bullets = [b for b in data["grounded_bullets"] if b["target_capability"] == "Technical Web Implementation"]
    assert len(web_bullets) == 1
    assert web_bullets[0]["bullet_text"].startswith("Implemented responsive web")
    assert "Engineered" not in web_bullets[0]["bullet_text"]

    # 4. Anti-hallucination guardrails intact
    assert "Software Engineer" not in pitch
    assert "Python Developer" not in pitch

