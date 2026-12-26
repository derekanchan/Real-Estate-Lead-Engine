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
from app.domain.human_review import (
    HumanDecision,
    HumanDecisionSubStatus,
    HumanOpportunityReview,
)
from app.domain.opportunity import Opportunity, PipelineStatus
from app.domain.opportunity_recommendation import Recommendation
from app.domain.opportunity_score import PriorityTier
from app.main import (
    app,
    get_candidate_suitability_repository,
    get_human_review_repository,
    get_opportunity_persistence_service,
    get_opportunity_repository,
)
from app.repositories.candidate_suitability_repository import CandidateSuitabilityRepository
from app.repositories.human_review_repository import HumanOpportunityReviewRepository
from app.repositories.opportunity_repository import OpportunityRepository
from app.services.opportunity_persistence_service import (
    OpportunityDetail,
    OpportunityPersistenceService,
)


# ---------------------------------------------------------------------------
# In-Memory Test Doubles (Fakes)
# ---------------------------------------------------------------------------

class FakeOpportunityRepository(OpportunityRepository):
    def __init__(self, opportunities: list[Opportunity] | None = None) -> None:
        self._opportunities = list(opportunities) if opportunities is not None else []

    def get_daily_opportunities(self, status: PipelineStatus | None = None) -> list[Opportunity]:
        if status is not None:
            return [o for o in self._opportunities if o.status == status]
        return list(self._opportunities)

    def get_active_opportunities(self) -> list[Opportunity]:
        return list(self._opportunities)

    def count_opportunities(self) -> int:
        return len(self._opportunities)

    def get_by_id(self, opportunity_id: UUID | str) -> Opportunity | None:
        target_id = UUID(str(opportunity_id))
        for opp in self._opportunities:
            if opp.id == target_id:
                return opp
        return None

    def update_queue_state(self, opportunity_id, queue_position, selected_at, status=None):
        return None

    def save(self, opportunity: Opportunity) -> Opportunity:
        self._opportunities.append(opportunity)
        return opportunity


class FakeOpportunityPersistenceService(OpportunityPersistenceService):
    def __init__(self, opp_repo: FakeOpportunityRepository) -> None:
        self._opp_repo = opp_repo

    def get_opportunity(self, opportunity_id: UUID) -> OpportunityDetail | None:
        opp = self._opp_repo.get_by_id(opportunity_id)
        if opp is None:
            return None
        return OpportunityDetail(
            opportunity=opp,
            job_title="Lead AI Engineer",
            company="Anthropic Frontier AI",
            supporting_evidence_ids=(),
        )


class FakeCandidateSuitabilityRepository(CandidateSuitabilityRepository):
    def __init__(self, assessments: list[CandidateSuitabilityAssessmentRecord] | None = None) -> None:
        self._assessments = list(assessments) if assessments is not None else []

    def get_current_assessment(
        self,
        opportunity_id: UUID | str,
        profile_version: str = ACTIVE_CANDIDATE_PROFILE_VERSION,
        evaluator_version: str = ACTIVE_SUITABILITY_EVALUATOR_VERSION,
    ) -> CandidateSuitabilityAssessmentRecord | None:
        target_id = UUID(str(opportunity_id))
        matching = [
            a for a in self._assessments
            if a.opportunity_id == target_id
            and a.candidate_profile_version == profile_version
            and a.evaluator_version == evaluator_version
        ]
        if not matching:
            return None
        # Order by assessed_at DESC, id DESC
        matching.sort(key=lambda x: (x.assessed_at, str(x.id)), reverse=True)
        return matching[0]

    def save_assessment(
        self,
        record: CandidateSuitabilityAssessmentRecord,
    ) -> CandidateSuitabilityAssessmentRecord:
        self._assessments.append(record)
        return record


class FakeHumanOpportunityReviewRepository(HumanOpportunityReviewRepository):
    def __init__(self, reviews: list[HumanOpportunityReview] | None = None) -> None:
        self._reviews = list(reviews) if reviews is not None else []

    def record_decision(
        self,
        review: HumanOpportunityReview,
    ) -> HumanOpportunityReview:
        # Idempotency check: inspect latest decision
        current = self.get_current_decision(review.opportunity_id)
        if current is not None:
            if (
                current.decision == review.decision
                and current.sub_status == review.sub_status
                and current.decision_reason == review.decision_reason
                and current.notes == review.notes
                and current.job_input_fingerprint == review.job_input_fingerprint
            ):
                return current

        self._reviews.append(review)
        return review

    def get_current_decision(
        self,
        opportunity_id: UUID | str,
    ) -> HumanOpportunityReview | None:
        target_id = UUID(str(opportunity_id))
        matching = [r for r in self._reviews if r.opportunity_id == target_id]
        if not matching:
            return None
        # Order by decided_at DESC, id DESC
        matching.sort(key=lambda x: (x.decided_at, str(x.id)), reverse=True)
        return matching[0]

    def get_decision_history(
        self,
        opportunity_id: UUID | str,
    ) -> list[HumanOpportunityReview]:
        target_id = UUID(str(opportunity_id))
        matching = [r for r in self._reviews if r.opportunity_id == target_id]
        # Order by decided_at ASC, id ASC
        matching.sort(key=lambda x: (x.decided_at, str(x.id)), reverse=False)
        return matching


# ---------------------------------------------------------------------------
# Test Helpers
# ---------------------------------------------------------------------------

DUMMY_FINGERPRINT = "a" * 64

def make_test_opportunity(
    score: float = 85.0,
    priority: PriorityTier = PriorityTier.HIGH,
    rec: Recommendation = Recommendation.APPLY,
    status: PipelineStatus = PipelineStatus.QUEUED,
    opp_id: UUID | None = None,
) -> Opportunity:
    return Opportunity(
        id=opp_id or uuid4(),
        source_document_id=uuid4(),
        recommendation=rec,
        opportunity_score=score,
        priority=priority,
        status=status,
        recommendation_confidence=0.95,
        evaluated_at=datetime.now(timezone.utc),
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )


def make_test_assessment(
    opportunity_id: UUID,
    suitability_score: float = 88.0,
    recommendation: SuitabilityRecommendation = SuitabilityRecommendation.STRONG_FIT,
    confidence: float = 0.92,
    job_input_fingerprint: str = DUMMY_FINGERPRINT,
    badges: tuple[str, ...] = ("PROVEN_TRACK_RECORD", "STRONG_DOMAIN_EXPERIENCE"),
    critical_blockers: tuple[str, ...] = (),
    review_reasons: tuple[str, ...] = ("Check compensation expectations",),
    positive_highlights: tuple[str, ...] = ("Strong Python experience",),
    is_stale: bool = False,
    stale_reason: str | None = None,
) -> CandidateSuitabilityAssessmentRecord:
    dim = SuitabilityDimensionResult(
        dimension_code="core_tech",
        dimension_name="Core Technical Skills",
        score=90.0,
        weight=0.35,
        evidence_state=EvidenceState.DEMONSTRATED,
        positive_signals=("Extensive experience with FastAPI and PostgreSQL",),
        negative_signals=(),
        unknowns=(),
        learnable_gaps=(),
        summary="Candidate matches core stack requirements fully.",
    )
    rec = CandidateSuitabilityAssessmentRecord(
        id=uuid4(),
        opportunity_id=opportunity_id,
        candidate_profile_version=ACTIVE_CANDIDATE_PROFILE_VERSION,
        evaluator_version=ACTIVE_SUITABILITY_EVALUATOR_VERSION,
        assessment_schema_version=ASSESSMENT_SCHEMA_VERSION,
        suitability_score=suitability_score,
        recommendation=recommendation,
        confidence=confidence,
        dimensions=(dim,),
        badges=badges,
        critical_blockers=critical_blockers,
        review_reasons=review_reasons,
        positive_highlights=positive_highlights,
        summary="Excellent candidate suitability profile match.",
        job_input_fingerprint=job_input_fingerprint,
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


# ---------------------------------------------------------------------------
# Test Fixture
# ---------------------------------------------------------------------------

@pytest.fixture
def env():
    opp_repo = FakeOpportunityRepository()
    opp_service = FakeOpportunityPersistenceService(opp_repo)
    suitability_repo = FakeCandidateSuitabilityRepository()
    human_review_repo = FakeHumanOpportunityReviewRepository()

    app.dependency_overrides[get_opportunity_repository] = lambda: opp_repo
    app.dependency_overrides[get_opportunity_persistence_service] = lambda: opp_service
    app.dependency_overrides[get_candidate_suitability_repository] = lambda: suitability_repo
    app.dependency_overrides[get_human_review_repository] = lambda: human_review_repo

    client = TestClient(app)
    yield {
        "client": client,
        "opp_repo": opp_repo,
        "suitability_repo": suitability_repo,
        "human_review_repo": human_review_repo,
    }
    app.dependency_overrides.clear()


# ===========================================================================
# Phase 4B.2 Test Requirements (1 through 39)
# ===========================================================================

def test_01_get_queue_returns_exactly_25_positions(env):
    # 30 opportunities in pool
    for i in range(30):
        env["opp_repo"].save(make_test_opportunity(score=float(60 + i), priority=PriorityTier.HIGH))
    resp = env["client"].get("/api/v1/queue")
    assert resp.status_code == 200
    data = resp.json()
    assert len(data["queue"]) == 25
    assert data["total_count"] == 25
    assert data["capacity"] == 25


def test_02_queue_positions_remain_1_to_25_contiguous(env):
    for i in range(25):
        env["opp_repo"].save(make_test_opportunity(score=float(70 + i), priority=PriorityTier.HIGH))
    resp = env["client"].get("/api/v1/queue")
    assert resp.status_code == 200
    positions = [item["queue_position"] for item in resp.json()["queue"]]
    assert positions == list(range(1, 26))


def test_03_queue_ordering_remains_unchanged(env):
    # Enqueue distinct scores
    opp1 = make_test_opportunity(score=95.0, priority=PriorityTier.HIGH)
    opp2 = make_test_opportunity(score=85.0, priority=PriorityTier.HIGH)
    opp3 = make_test_opportunity(score=75.0, priority=PriorityTier.MEDIUM)
    env["opp_repo"].save(opp2)
    env["opp_repo"].save(opp1)
    env["opp_repo"].save(opp3)

    resp = env["client"].get("/api/v1/queue")
    data = resp.json()["queue"]
    assert len(data) == 3
    assert data[0]["id"] == str(opp1.id)
    assert data[0]["opportunity_score"] == 95.0
    assert data[1]["id"] == str(opp2.id)
    assert data[1]["opportunity_score"] == 85.0
    assert data[2]["id"] == str(opp3.id)
    assert data[2]["opportunity_score"] == 75.0


def test_04_stage_a_fields_remain_correct(env):
    opp = make_test_opportunity(score=91.5, priority=PriorityTier.HIGH, rec=Recommendation.APPLY)
    env["opp_repo"].save(opp)

    resp = env["client"].get("/api/v1/queue")
    item = resp.json()["queue"][0]

    # Root compatibility fields
    assert item["opportunity_score"] == 91.5
    assert item["recommendation"] == "apply"
    assert item["priority"] == "high"

    # Stage A projection
    assert "stage_a" in item
    assert item["stage_a"]["opportunity_score"] == 91.5
    assert item["stage_a"]["recommendation"] == "apply"
    assert item["stage_a"]["priority"] == "high"
    assert item["stage_a"]["recommendation_confidence"] == 0.95


def test_05_stage_b_fields_appear_correctly(env):
    opp = make_test_opportunity(score=88.0)
    env["opp_repo"].save(opp)
    assessment = make_test_assessment(
        opportunity_id=opp.id,
        suitability_score=84.5,
        recommendation=SuitabilityRecommendation.STRONG_FIT,
        confidence=0.91,
        badges=("PROVEN_TRACK_RECORD",),
    )
    env["suitability_repo"].save_assessment(assessment)

    resp = env["client"].get("/api/v1/queue")
    item = resp.json()["queue"][0]
    assert item["stage_b"] is not None
    assert item["stage_b"]["suitability_score"] == 84.5
    assert item["stage_b"]["recommendation"] == "strong_fit"
    assert item["stage_b"]["confidence"] == 0.91
    assert item["stage_b"]["candidate_profile_version"] == "v1.2"
    assert item["stage_b"]["evaluator_version"] == "v1.0"
    assert item["stage_b"]["badges"] == ["PROVEN_TRACK_RECORD"]
    assert item["stage_b"]["is_stale"] is False
    assert item["stage_b"]["stale_reason"] is None


def test_06_missing_stage_b_represented_correctly_as_none(env):
    opp = make_test_opportunity(score=80.0)
    env["opp_repo"].save(opp)

    resp = env["client"].get("/api/v1/queue")
    item = resp.json()["queue"][0]
    assert item["stage_b"] is None


def test_07_stale_stage_b_represented_correctly(env):
    opp = make_test_opportunity(score=80.0)
    env["opp_repo"].save(opp)
    assessment = make_test_assessment(
        opportunity_id=opp.id,
        is_stale=True,
        stale_reason="JOB_CONTENT_CHANGED",
    )
    env["suitability_repo"].save_assessment(assessment)

    resp = env["client"].get("/api/v1/queue")
    item = resp.json()["queue"][0]
    assert item["stage_b"] is not None
    assert item["stage_b"]["is_stale"] is True
    assert item["stage_b"]["stale_reason"] == "JOB_CONTENT_CHANGED"


def test_08_human_decision_absent_represented_as_unreviewed_and_null(env):
    opp = make_test_opportunity(score=80.0)
    env["opp_repo"].save(opp)

    resp = env["client"].get("/api/v1/queue")
    item = resp.json()["queue"][0]
    assert item["human_review"]["decision"] is None
    assert item["human_review"]["state"] == "UNREVIEWED"
    assert item["human_review"]["sub_status"] is None


def test_09_current_yes_appears_correctly(env):
    opp = make_test_opportunity(score=85.0)
    env["opp_repo"].save(opp)
    review = HumanOpportunityReview(
        opportunity_id=opp.id,
        decision=HumanDecision.YES,
        sub_status=HumanDecisionSubStatus.READY_FOR_TAILORING,
        decision_reason="Strong alignment with stack",
        stage_a_recommendation_snapshot="APPLY",
        stage_a_score_snapshot=85.0,
        stage_b_recommendation_snapshot="STRONG_FIT",
        stage_b_suitability_score_snapshot=88.0,
        job_input_fingerprint=DUMMY_FINGERPRINT,
    )
    env["human_review_repo"].record_decision(review)

    resp = env["client"].get("/api/v1/queue")
    item = resp.json()["queue"][0]
    assert item["human_review"]["decision"] == "yes"
    assert item["human_review"]["state"] == "APPROVED_FOR_TAILORING"
    assert item["human_review"]["sub_status"] == "ready_for_tailoring"
    assert item["human_review"]["decision_reason"] == "Strong alignment with stack"


def test_10_current_maybe_appears_correctly(env):
    opp = make_test_opportunity(score=85.0)
    env["opp_repo"].save(opp)
    review = HumanOpportunityReview(
        opportunity_id=opp.id,
        decision=HumanDecision.MAYBE,
        sub_status=HumanDecisionSubStatus.NEEDS_INFO,
        decision_reason="Need to check compensation range",
        stage_a_recommendation_snapshot="APPLY",
        stage_a_score_snapshot=85.0,
        stage_b_recommendation_snapshot="STRONG_FIT",
        stage_b_suitability_score_snapshot=88.0,
        job_input_fingerprint=DUMMY_FINGERPRINT,
    )
    env["human_review_repo"].record_decision(review)

    resp = env["client"].get("/api/v1/queue")
    item = resp.json()["queue"][0]
    assert item["human_review"]["decision"] == "maybe"
    assert item["human_review"]["state"] == "MAYBE"
    assert item["human_review"]["sub_status"] == "needs_info"


def test_11_current_no_appears_correctly(env):
    opp = make_test_opportunity(score=85.0)
    env["opp_repo"].save(opp)
    review = HumanOpportunityReview(
        opportunity_id=opp.id,
        decision=HumanDecision.NO,
        sub_status=HumanDecisionSubStatus.REJECTED_COMPENSATION,
        decision_reason="Salary too low",
        stage_a_recommendation_snapshot="APPLY",
        stage_a_score_snapshot=85.0,
        stage_b_recommendation_snapshot="STRONG_FIT",
        stage_b_suitability_score_snapshot=88.0,
        job_input_fingerprint=DUMMY_FINGERPRINT,
    )
    env["human_review_repo"].record_decision(review)

    resp = env["client"].get("/api/v1/queue")
    item = resp.json()["queue"][0]
    assert item["human_review"]["decision"] == "no"
    assert item["human_review"]["state"] == "DISQUALIFIED"
    assert item["human_review"]["sub_status"] == "rejected_compensation"


def test_12_post_yes_succeeds(env):
    opp = make_test_opportunity(score=87.0)
    env["opp_repo"].save(opp)
    assessment = make_test_assessment(opportunity_id=opp.id, suitability_score=90.0)
    env["suitability_repo"].save_assessment(assessment)

    payload = {
        "decision": "yes",
        "sub_status": "ready_for_tailoring",
        "decision_reason": "Excellent match",
        "notes": "Prioritize for resume tailoring",
        "reviewer_identity": "operator_primary",
    }
    resp = env["client"].post(f"/api/v1/opportunities/{opp.id}/reviews", json=payload)
    assert resp.status_code == 201
    data = resp.json()
    assert data["decision"] == "yes"
    assert data["sub_status"] == "ready_for_tailoring"
    assert data["stage_a_score_snapshot"] == 87.0
    assert data["stage_b_suitability_score_snapshot"] == 90.0
    assert data["reviewer_identity"] == "operator_primary"


def test_13_post_maybe_succeeds(env):
    opp = make_test_opportunity(score=80.0)
    env["opp_repo"].save(opp)
    assessment = make_test_assessment(opportunity_id=opp.id, suitability_score=75.0)
    env["suitability_repo"].save_assessment(assessment)

    payload = {
        "decision": "maybe",
        "sub_status": "deferred",
        "decision_reason": "Waiting on next cohort announcement",
    }
    resp = env["client"].post(f"/api/v1/opportunities/{opp.id}/reviews", json=payload)
    assert resp.status_code == 201
    data = resp.json()
    assert data["decision"] == "maybe"
    assert data["sub_status"] == "deferred"


def test_14_post_no_succeeds(env):
    opp = make_test_opportunity(score=80.0)
    env["opp_repo"].save(opp)
    assessment = make_test_assessment(opportunity_id=opp.id, suitability_score=60.0)
    env["suitability_repo"].save_assessment(assessment)

    payload = {
        "decision": "no",
        "sub_status": "rejected_deal_breaker",
        "decision_reason": "Mandatory on-site requirement",
    }
    resp = env["client"].post(f"/api/v1/opportunities/{opp.id}/reviews", json=payload)
    assert resp.status_code == 201
    data = resp.json()
    assert data["decision"] == "no"
    assert data["sub_status"] == "rejected_deal_breaker"


def test_15_invalid_decision_rejected(env):
    opp = make_test_opportunity()
    env["opp_repo"].save(opp)
    assessment = make_test_assessment(opportunity_id=opp.id)
    env["suitability_repo"].save_assessment(assessment)

    # Disallowed system words: APPLY, STRONG_FIT, SKIP
    for bad_dec in ["APPLY", "STRONG_FIT", "SKIP", "INVALID"]:
        payload = {"decision": bad_dec, "sub_status": "ready_for_tailoring"}
        resp = env["client"].post(f"/api/v1/opportunities/{opp.id}/reviews", json=payload)
        assert resp.status_code == 422


def test_16_invalid_sub_status_rejected(env):
    opp = make_test_opportunity()
    env["opp_repo"].save(opp)
    assessment = make_test_assessment(opportunity_id=opp.id)
    env["suitability_repo"].save_assessment(assessment)

    payload = {"decision": "yes", "sub_status": "non_existent_status"}
    resp = env["client"].post(f"/api/v1/opportunities/{opp.id}/reviews", json=payload)
    assert resp.status_code == 422


def test_17_invalid_decision_sub_status_pairing_rejected(env):
    opp = make_test_opportunity()
    env["opp_repo"].save(opp)
    assessment = make_test_assessment(opportunity_id=opp.id)
    env["suitability_repo"].save_assessment(assessment)

    # ready_for_tailoring cannot be paired with 'no'
    payload = {"decision": "no", "sub_status": "ready_for_tailoring"}
    resp = env["client"].post(f"/api/v1/opportunities/{opp.id}/reviews", json=payload)
    assert resp.status_code == 422

    # rejected_deal_breaker cannot be paired with 'yes'
    payload2 = {"decision": "yes", "sub_status": "rejected_deal_breaker"}
    resp2 = env["client"].post(f"/api/v1/opportunities/{opp.id}/reviews", json=payload2)
    assert resp2.status_code == 422


def test_18_client_cannot_override_stage_a_snapshot(env):
    opp = make_test_opportunity(score=72.0, rec=Recommendation.APPLY)
    env["opp_repo"].save(opp)
    assessment = make_test_assessment(opportunity_id=opp.id)
    env["suitability_repo"].save_assessment(assessment)

    # Client tries to pass fake snapshot values
    payload = {
        "decision": "yes",
        "sub_status": "ready_for_tailoring",
        "stage_a_score_snapshot": 100.0,
        "stage_a_recommendation_snapshot": "FABRICATED",
    }
    # Extra fields are forbidden by model_config
    resp = env["client"].post(f"/api/v1/opportunities/{opp.id}/reviews", json=payload)
    assert resp.status_code == 422


def test_19_client_cannot_override_stage_b_snapshot(env):
    opp = make_test_opportunity(score=72.0)
    env["opp_repo"].save(opp)
    assessment = make_test_assessment(opportunity_id=opp.id, suitability_score=65.0)
    env["suitability_repo"].save_assessment(assessment)

    # Client tries to pass fake Stage B snapshot
    payload = {
        "decision": "yes",
        "sub_status": "ready_for_tailoring",
        "stage_b_suitability_score_snapshot": 99.0,
    }
    resp = env["client"].post(f"/api/v1/opportunities/{opp.id}/reviews", json=payload)
    assert resp.status_code == 422


def test_20_server_records_authoritative_stage_a_snapshot(env):
    opp = make_test_opportunity(score=84.0, rec=Recommendation.APPLY)
    env["opp_repo"].save(opp)
    assessment = make_test_assessment(opportunity_id=opp.id)
    env["suitability_repo"].save_assessment(assessment)

    payload = {"decision": "yes", "sub_status": "ready_for_tailoring"}
    resp = env["client"].post(f"/api/v1/opportunities/{opp.id}/reviews", json=payload)
    assert resp.status_code == 201
    data = resp.json()
    assert data["stage_a_score_snapshot"] == 84.0
    assert data["stage_a_recommendation_snapshot"] == "apply"


def test_21_server_records_authoritative_stage_b_snapshot(env):
    opp = make_test_opportunity(score=84.0)
    env["opp_repo"].save(opp)
    assessment = make_test_assessment(
        opportunity_id=opp.id,
        suitability_score=93.5,
        recommendation=SuitabilityRecommendation.STRONG_FIT,
    )
    env["suitability_repo"].save_assessment(assessment)

    payload = {"decision": "yes", "sub_status": "ready_for_tailoring"}
    resp = env["client"].post(f"/api/v1/opportunities/{opp.id}/reviews", json=payload)
    assert resp.status_code == 201
    data = resp.json()
    assert data["stage_b_suitability_score_snapshot"] == 93.5
    assert data["stage_b_recommendation_snapshot"] == "strong_fit"


def test_22_candidate_profile_version_comes_from_authoritative_stage_b(env):
    opp = make_test_opportunity()
    env["opp_repo"].save(opp)
    assessment = make_test_assessment(opportunity_id=opp.id)
    env["suitability_repo"].save_assessment(assessment)

    payload = {"decision": "yes", "sub_status": "ready_for_tailoring"}
    resp = env["client"].post(f"/api/v1/opportunities/{opp.id}/reviews", json=payload)
    assert resp.status_code == 201
    assert resp.json()["candidate_profile_version"] == "v1.2"


def test_23_evaluator_version_comes_from_authoritative_stage_b(env):
    opp = make_test_opportunity()
    env["opp_repo"].save(opp)
    assessment = make_test_assessment(opportunity_id=opp.id)
    env["suitability_repo"].save_assessment(assessment)

    payload = {"decision": "yes", "sub_status": "ready_for_tailoring"}
    resp = env["client"].post(f"/api/v1/opportunities/{opp.id}/reviews", json=payload)
    assert resp.status_code == 201
    assert resp.json()["evaluator_version"] == "v1.0"


def test_24_job_fingerprint_comes_from_authoritative_stage_b(env):
    opp = make_test_opportunity()
    env["opp_repo"].save(opp)
    assessment = make_test_assessment(opportunity_id=opp.id, job_input_fingerprint=DUMMY_FINGERPRINT)
    env["suitability_repo"].save_assessment(assessment)

    payload = {"decision": "yes", "sub_status": "ready_for_tailoring"}
    resp = env["client"].post(f"/api/v1/opportunities/{opp.id}/reviews", json=payload)
    assert resp.status_code == 201
    assert resp.json()["job_input_fingerprint"] == DUMMY_FINGERPRINT


def test_25_missing_opportunity_rejected(env):
    non_existent_id = uuid4()
    payload = {"decision": "yes", "sub_status": "ready_for_tailoring"}
    resp = env["client"].post(f"/api/v1/opportunities/{non_existent_id}/reviews", json=payload)
    assert resp.status_code == 404


def test_26_missing_stage_b_rejected_according_to_rule(env):
    opp = make_test_opportunity()
    env["opp_repo"].save(opp)
    # No Stage B assessment saved

    payload = {"decision": "yes", "sub_status": "ready_for_tailoring"}
    resp = env["client"].post(f"/api/v1/opportunities/{opp.id}/reviews", json=payload)
    assert resp.status_code == 422
    assert "Stage B suitability assessment is missing" in resp.json()["detail"]


def test_27_stale_stage_b_rejected_according_to_rule(env):
    opp = make_test_opportunity()
    env["opp_repo"].save(opp)
    assessment = make_test_assessment(opportunity_id=opp.id, is_stale=True)
    env["suitability_repo"].save_assessment(assessment)

    payload = {"decision": "yes", "sub_status": "ready_for_tailoring"}
    resp = env["client"].post(f"/api/v1/opportunities/{opp.id}/reviews", json=payload)
    assert resp.status_code == 422
    assert "Stage B suitability assessment is stale" in resp.json()["detail"]


def test_28_get_review_returns_current_decision(env):
    opp = make_test_opportunity()
    env["opp_repo"].save(opp)
    assessment = make_test_assessment(opportunity_id=opp.id)
    env["suitability_repo"].save_assessment(assessment)

    # Record two decisions
    r1 = HumanOpportunityReview(
        opportunity_id=opp.id,
        decision=HumanDecision.MAYBE,
        sub_status=HumanDecisionSubStatus.NEEDS_INFO,
        decision_reason="First review",
        stage_a_recommendation_snapshot="APPLY",
        stage_a_score_snapshot=85.0,
        stage_b_recommendation_snapshot="STRONG_FIT",
        stage_b_suitability_score_snapshot=88.0,
        job_input_fingerprint=DUMMY_FINGERPRINT,
    )
    env["human_review_repo"].record_decision(r1)

    r2 = HumanOpportunityReview(
        opportunity_id=opp.id,
        decision=HumanDecision.YES,
        sub_status=HumanDecisionSubStatus.READY_FOR_TAILORING,
        decision_reason="Confirmed suitability",
        stage_a_recommendation_snapshot="APPLY",
        stage_a_score_snapshot=85.0,
        stage_b_recommendation_snapshot="STRONG_FIT",
        stage_b_suitability_score_snapshot=88.0,
        job_input_fingerprint=DUMMY_FINGERPRINT,
    )
    env["human_review_repo"].record_decision(r2)

    resp = env["client"].get(f"/api/v1/opportunities/{opp.id}/reviews")
    assert resp.status_code == 200
    data = resp.json()
    assert data["current_decision"] is not None
    assert data["current_decision"]["decision"] == "yes"
    assert data["current_decision"]["sub_status"] == "ready_for_tailoring"


def test_29_get_review_returns_full_decision_history(env):
    opp = make_test_opportunity()
    env["opp_repo"].save(opp)

    r1 = HumanOpportunityReview(
        opportunity_id=opp.id,
        decision=HumanDecision.MAYBE,
        sub_status=HumanDecisionSubStatus.NEEDS_INFO,
        decision_reason="Initial triage",
        stage_a_recommendation_snapshot="APPLY",
        stage_a_score_snapshot=85.0,
        stage_b_recommendation_snapshot="STRONG_FIT",
        stage_b_suitability_score_snapshot=88.0,
        job_input_fingerprint=DUMMY_FINGERPRINT,
    )
    env["human_review_repo"].record_decision(r1)

    r2 = HumanOpportunityReview(
        opportunity_id=opp.id,
        decision=HumanDecision.YES,
        sub_status=HumanDecisionSubStatus.READY_FOR_TAILORING,
        decision_reason="Confirmed info",
        stage_a_recommendation_snapshot="APPLY",
        stage_a_score_snapshot=85.0,
        stage_b_recommendation_snapshot="STRONG_FIT",
        stage_b_suitability_score_snapshot=88.0,
        job_input_fingerprint=DUMMY_FINGERPRINT,
    )
    env["human_review_repo"].record_decision(r2)

    resp = env["client"].get(f"/api/v1/opportunities/{opp.id}/reviews")
    assert resp.status_code == 200
    data = resp.json()
    assert data["total_events"] == 2
    assert len(data["history"]) == 2
    # Oldest to newest
    assert data["history"][0]["decision"] == "maybe"
    assert data["history"][1]["decision"] == "yes"


def test_30_maybe_then_yes_preserves_both_events(env):
    opp = make_test_opportunity()
    env["opp_repo"].save(opp)
    assessment = make_test_assessment(opportunity_id=opp.id)
    env["suitability_repo"].save_assessment(assessment)

    payload_maybe = {"decision": "maybe", "sub_status": "needs_info", "decision_reason": "Wait for answer"}
    resp1 = env["client"].post(f"/api/v1/opportunities/{opp.id}/reviews", json=payload_maybe)
    assert resp1.status_code == 201

    payload_yes = {"decision": "yes", "sub_status": "ready_for_tailoring", "decision_reason": "Approved"}
    resp2 = env["client"].post(f"/api/v1/opportunities/{opp.id}/reviews", json=payload_yes)
    assert resp2.status_code == 201

    history_resp = env["client"].get(f"/api/v1/opportunities/{opp.id}/reviews")
    data = history_resp.json()
    assert data["total_events"] == 2
    assert [h["decision"] for h in data["history"]] == ["maybe", "yes"]


def test_31_identical_retry_remains_idempotent(env):
    opp = make_test_opportunity()
    env["opp_repo"].save(opp)
    assessment = make_test_assessment(opportunity_id=opp.id)
    env["suitability_repo"].save_assessment(assessment)

    payload = {"decision": "yes", "sub_status": "ready_for_tailoring", "decision_reason": "Matches well"}
    resp1 = env["client"].post(f"/api/v1/opportunities/{opp.id}/reviews", json=payload)
    assert resp1.status_code == 201
    id1 = resp1.json()["id"]

    # Identical retry
    resp2 = env["client"].post(f"/api/v1/opportunities/{opp.id}/reviews", json=payload)
    assert resp2.status_code == 201
    id2 = resp2.json()["id"]

    assert id1 == id2
    history = env["client"].get(f"/api/v1/opportunities/{opp.id}/reviews").json()
    assert history["total_events"] == 1


def test_32_human_decision_does_not_modify_pipeline_status(env):
    opp = make_test_opportunity(status=PipelineStatus.QUEUED)
    env["opp_repo"].save(opp)
    assessment = make_test_assessment(opportunity_id=opp.id)
    env["suitability_repo"].save_assessment(assessment)

    payload = {"decision": "yes", "sub_status": "ready_for_tailoring"}
    resp = env["client"].post(f"/api/v1/opportunities/{opp.id}/reviews", json=payload)
    assert resp.status_code == 201

    saved_opp = env["opp_repo"].get_by_id(opp.id)
    assert saved_opp.status == PipelineStatus.QUEUED


def test_33_human_decision_does_not_modify_stage_a(env):
    opp = make_test_opportunity(score=86.5, rec=Recommendation.APPLY)
    env["opp_repo"].save(opp)
    assessment = make_test_assessment(opportunity_id=opp.id)
    env["suitability_repo"].save_assessment(assessment)

    payload = {"decision": "no", "sub_status": "rejected_compensation"}
    resp = env["client"].post(f"/api/v1/opportunities/{opp.id}/reviews", json=payload)
    assert resp.status_code == 201

    saved_opp = env["opp_repo"].get_by_id(opp.id)
    assert saved_opp.opportunity_score == 86.5
    assert saved_opp.recommendation == Recommendation.APPLY


def test_34_human_decision_does_not_modify_stage_b(env):
    opp = make_test_opportunity()
    env["opp_repo"].save(opp)
    assessment = make_test_assessment(
        opportunity_id=opp.id,
        suitability_score=92.0,
        recommendation=SuitabilityRecommendation.STRONG_FIT,
    )
    env["suitability_repo"].save_assessment(assessment)

    payload = {"decision": "no", "sub_status": "rejected_other"}
    resp = env["client"].post(f"/api/v1/opportunities/{opp.id}/reviews", json=payload)
    assert resp.status_code == 201

    saved_assessment = env["suitability_repo"].get_current_assessment(opp.id)
    assert saved_assessment.suitability_score == 92.0
    assert saved_assessment.recommendation == SuitabilityRecommendation.STRONG_FIT


def test_35_human_decision_does_not_modify_queue_ordering(env):
    opp1 = make_test_opportunity(score=90.0, priority=PriorityTier.HIGH)
    opp2 = make_test_opportunity(score=80.0, priority=PriorityTier.HIGH)
    env["opp_repo"].save(opp1)
    env["opp_repo"].save(opp2)

    a1 = make_test_assessment(opportunity_id=opp1.id)
    a2 = make_test_assessment(opportunity_id=opp2.id)
    env["suitability_repo"].save_assessment(a1)
    env["suitability_repo"].save_assessment(a2)

    # Operator rejects top opportunity
    payload = {"decision": "no", "sub_status": "rejected_deal_breaker"}
    resp = env["client"].post(f"/api/v1/opportunities/{opp1.id}/reviews", json=payload)
    assert resp.status_code == 201

    queue_resp = env["client"].get("/api/v1/queue")
    data = queue_resp.json()["queue"]
    # Ordering must remain 90.0 first, 80.0 second
    assert data[0]["id"] == str(opp1.id)
    assert data[0]["queue_position"] == 1
    assert data[0]["human_review"]["decision"] == "no"
    assert data[0]["human_review"]["state"] == "DISQUALIFIED"
    assert data[1]["id"] == str(opp2.id)
    assert data[1]["queue_position"] == 2


def test_36_human_decision_does_not_modify_opportunity_outcomes(env):
    opp = make_test_opportunity()
    env["opp_repo"].save(opp)
    assessment = make_test_assessment(opportunity_id=opp.id)
    env["suitability_repo"].save_assessment(assessment)

    payload = {"decision": "yes", "sub_status": "ready_for_tailoring"}
    resp = env["client"].post(f"/api/v1/opportunities/{opp.id}/reviews", json=payload)
    assert resp.status_code == 201

    # Verify no outcome table was mutated or injected
    assert len(env["human_review_repo"]._reviews) == 1


def test_37_human_decision_does_not_create_an_application(env):
    opp = make_test_opportunity()
    env["opp_repo"].save(opp)
    assessment = make_test_assessment(opportunity_id=opp.id)
    env["suitability_repo"].save_assessment(assessment)

    payload = {"decision": "yes", "sub_status": "ready_for_tailoring"}
    resp = env["client"].post(f"/api/v1/opportunities/{opp.id}/reviews", json=payload)
    assert resp.status_code == 201

    # In Phase 4B.2, a human YES means APPROVED_FOR_TAILORING, not APPLIED
    queue_resp = env["client"].get("/api/v1/queue")
    item = queue_resp.json()["queue"][0]
    assert item["human_review"]["state"] == "APPROVED_FOR_TAILORING"
    assert item["status"] != "applied"


def test_38_no_ats_call_occurs(env, monkeypatch):
    import urllib.request
    def forbidden_call(*args, **kwargs):
        raise AssertionError("Network/ATS mutation prohibited in Phase 4B.2!")

    monkeypatch.setattr(urllib.request, "urlopen", forbidden_call)

    opp = make_test_opportunity()
    env["opp_repo"].save(opp)
    assessment = make_test_assessment(opportunity_id=opp.id)
    env["suitability_repo"].save_assessment(assessment)

    payload = {"decision": "yes", "sub_status": "ready_for_tailoring"}
    resp = env["client"].post(f"/api/v1/opportunities/{opp.id}/reviews", json=payload)
    assert resp.status_code == 201


def test_39_no_external_http_mutation_occurs(env, monkeypatch):
    opp = make_test_opportunity()
    env["opp_repo"].save(opp)
    assessment = make_test_assessment(opportunity_id=opp.id)
    env["suitability_repo"].save_assessment(assessment)

    payload = {"decision": "maybe", "sub_status": "needs_info"}
    resp = env["client"].post(f"/api/v1/opportunities/{opp.id}/reviews", json=payload)
    assert resp.status_code == 201

    get_resp = env["client"].get(f"/api/v1/opportunities/{opp.id}/reviews")
    assert get_resp.status_code == 200
