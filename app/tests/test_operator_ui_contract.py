from __future__ import annotations

from datetime import datetime, timezone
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
# Test Doubles (Fakes)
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
        return self.get_opportunity_by_id(opportunity_id)

    def get_opportunity_by_id(self, opportunity_id: UUID) -> OpportunityDetail | None:
        opp = self._opp_repo.get_by_id(opportunity_id)
        if opp is None:
            return None
        return OpportunityDetail(
            opportunity=opp,
            job_title="Director of Growth Marketing",
            company="Acme Corporation",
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
        self._reviews: list[HumanOpportunityReview] = list(reviews) if reviews is not None else []

    def record_decision(self, review: HumanOpportunityReview) -> HumanOpportunityReview:
        self._reviews.append(review)
        return review

    def get_current_decision(self, opportunity_id: UUID | str) -> HumanOpportunityReview | None:
        target_id = UUID(str(opportunity_id))
        matching = [r for r in self._reviews if r.opportunity_id == target_id]
        if not matching:
            return None
        matching.sort(key=lambda x: (x.decided_at, str(x.id)), reverse=True)
        return matching[0]

    def get_decision_history(self, opportunity_id: UUID | str) -> list[HumanOpportunityReview]:
        target_id = UUID(str(opportunity_id))
        matching = [r for r in self._reviews if r.opportunity_id == target_id]
        matching.sort(key=lambda x: (x.decided_at, str(x.id)), reverse=True)
        return list(matching)


# ---------------------------------------------------------------------------
# Test Helpers
# ---------------------------------------------------------------------------

def make_test_opportunity(
    opp_id: UUID | None = None,
    position: int = 1,
    score: float = 85.0,
    rec: Recommendation = Recommendation.APPLY,
    priority: PriorityTier = PriorityTier.HIGH,
    status: PipelineStatus = PipelineStatus.QUEUED,
) -> Opportunity:
    return Opportunity(
        id=opp_id or uuid4(),
        source_document_id=uuid4(),
        status=status,
        recommendation=rec,
        opportunity_score=score,
        priority=priority,
        recommendation_confidence=1.0,
        evaluated_at=datetime.now(timezone.utc),
        selected_at=datetime.now(timezone.utc),
        queue_position=position,
    )


DUMMY_FINGERPRINT: str = "a" * 64


def make_test_assessment(
    opp_id: UUID,
    score: float = 88.0,
    rec: SuitabilityRecommendation = SuitabilityRecommendation.STRONG_FIT,
    is_stale: bool = False,
    stale_reason: str | None = None,
    critical_blockers: tuple[str, ...] = (),
) -> CandidateSuitabilityAssessmentRecord:
    dims = (
        SuitabilityDimensionResult(
            dimension_name="Core Capability Match",
            dimension_code="core_capability",
            score=90.0,
            weight=0.35,
            evidence_state=EvidenceState.DEMONSTRATED,
            summary="Demonstrated growth marketing experience.",
        ),
        SuitabilityDimensionResult(
            dimension_name="Technical Depth",
            dimension_code="technical_depth",
            score=85.0,
            weight=0.25,
            evidence_state=EvidenceState.DEMONSTRATED,
            summary="Strong Python automation and SEO tooling.",
        ),
    )
    rec = CandidateSuitabilityAssessmentRecord(
        id=uuid4(),
        opportunity_id=opp_id,
        candidate_profile_version=ACTIVE_CANDIDATE_PROFILE_VERSION,
        evaluator_version=ACTIVE_SUITABILITY_EVALUATOR_VERSION,
        assessment_schema_version=ASSESSMENT_SCHEMA_VERSION,
        suitability_score=score,
        recommendation=rec,
        confidence=0.90,
        dimensions=dims,
        badges=("TECHNICAL_SEO_DEPTH", "B2B_ORGANIC_GROWTH"),
        critical_blockers=critical_blockers,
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


# ---------------------------------------------------------------------------
# Test Fixture
# ---------------------------------------------------------------------------

@pytest.fixture
def ui_test_env():
    opp_id = uuid4()
    opp = make_test_opportunity(opp_id=opp_id, position=1, score=92.0)
    opp_repo = FakeOpportunityRepository([opp])
    opp_service = FakeOpportunityPersistenceService(opp_repo)

    assessment = make_test_assessment(opp_id=opp_id, score=88.5, rec=SuitabilityRecommendation.STRONG_FIT)
    suit_repo = FakeCandidateSuitabilityRepository([assessment])
    human_repo = FakeHumanOpportunityReviewRepository([])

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
            "opp_service": opp_service,
            "suit_repo": suit_repo,
            "human_repo": human_repo,
            "assessment": assessment,
        }
    finally:
        app.dependency_overrides.clear()


# ===========================================================================
# Contract Tests
# ===========================================================================

def test_01_queue_contract_returns_25_items_with_stage_a_b_and_human_review():
    opps = [
        make_test_opportunity(position=i, score=95.0 - (i * 1.0))
        for i in range(1, 26)
    ]
    assessments = [
        make_test_assessment(opp_id=o.id, score=85.0 + (i % 10))
        for i, o in enumerate(opps)
    ]
    opp_repo = FakeOpportunityRepository(opps)
    opp_service = FakeOpportunityPersistenceService(opp_repo)
    suit_repo = FakeCandidateSuitabilityRepository(assessments)
    human_repo = FakeHumanOpportunityReviewRepository([])

    app.dependency_overrides[get_opportunity_repository] = lambda: opp_repo
    app.dependency_overrides[get_opportunity_persistence_service] = lambda: opp_service
    app.dependency_overrides[get_candidate_suitability_repository] = lambda: suit_repo
    app.dependency_overrides[get_human_review_repository] = lambda: human_repo

    client = TestClient(app)
    res = client.get("/api/v1/queue")
    assert res.status_code == 200
    data = res.json()

    assert data["total_count"] == 25
    assert len(data["queue"]) == 25

    positions = [item["queue_position"] for item in data["queue"]]
    assert positions == list(range(1, 26))

    for item in data["queue"]:
        # Stage A projection
        assert "stage_a" in item
        assert item["stage_a"]["recommendation"] in ["apply", "review", "skip"]
        assert isinstance(item["stage_a"]["opportunity_score"], (int, float))
        assert item["stage_a"]["priority"] in ["high", "medium", "low", "disqualified"]

        # Stage B projection
        assert "stage_b" in item
        assert item["stage_b"] is not None
        assert item["stage_b"]["recommendation"] in ["strong_fit", "good_fit", "review", "low_fit", "disqualified"]
        assert isinstance(item["stage_b"]["suitability_score"], (int, float))
        assert len(item["stage_b"]["dimensions"]) >= 1

        # Human Review projection
        assert "human_review" in item
        assert item["human_review"]["state"] == "UNREVIEWED"
        assert item["human_review"]["decision"] is None

    app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# B. Human Review GET Tests
# ---------------------------------------------------------------------------

def test_02_get_reviews_unreviewed_state(ui_test_env):
    client = ui_test_env["client"]
    opp_id = ui_test_env["opp_id"]

    res = client.get(f"/api/v1/opportunities/{opp_id}/reviews")
    assert res.status_code == 200
    data = res.json()

    assert data["opportunity_id"] == str(opp_id)
    assert data["current_decision"] is None
    assert data["history"] == []
    assert data["total_events"] == 0


def test_03_get_reviews_not_found(ui_test_env):
    client = ui_test_env["client"]
    missing_id = uuid4()
    res = client.get(f"/api/v1/opportunities/{missing_id}/reviews")
    assert res.status_code == 404
    assert "not found" in res.json()["detail"].lower()


# ---------------------------------------------------------------------------
# C. Human Review POST Tests
# ---------------------------------------------------------------------------

def test_04_post_human_decision_yes_with_ready_for_tailoring(ui_test_env):
    client = ui_test_env["client"]
    opp_id = ui_test_env["opp_id"]

    payload = {
        "decision": "yes",
        "sub_status": "ready_for_tailoring",
        "decision_reason": "High relevance and clear technical fit.",
        "notes": "Target resume on SEO architecture and automation.",
        "reviewer_identity": "operator-1",
    }
    res = client.post(f"/api/v1/opportunities/{opp_id}/reviews", json=payload)
    assert res.status_code == 201
    item = res.json()

    assert item["decision"] == "yes"
    assert item["sub_status"] == "ready_for_tailoring"
    assert item["decision_reason"] == payload["decision_reason"]
    assert item["notes"] == payload["notes"]
    assert item["reviewer_identity"] == "operator-1"

    # Verify server-derived snapshots
    assert item["stage_a_recommendation_snapshot"] == "apply"
    assert item["stage_a_score_snapshot"] == 92.0
    assert item["stage_b_recommendation_snapshot"] == "strong_fit"
    assert item["stage_b_suitability_score_snapshot"] == 88.5
    assert item["candidate_profile_version"] == ACTIVE_CANDIDATE_PROFILE_VERSION
    assert item["evaluator_version"] == ACTIVE_SUITABILITY_EVALUATOR_VERSION


def test_05_post_human_decision_maybe_and_no(ui_test_env):
    client = ui_test_env["client"]
    opp_id = ui_test_env["opp_id"]

    # Post MAYBE with needs_info
    payload_maybe = {
        "decision": "maybe",
        "sub_status": "needs_info",
        "decision_reason": "Clarify international remote B2B contractor arrangement.",
        "notes": "Awaiting response from hiring lead.",
        "reviewer_identity": "operator",
    }
    res_maybe = client.post(f"/api/v1/opportunities/{opp_id}/reviews", json=payload_maybe)
    assert res_maybe.status_code == 201
    assert res_maybe.json()["decision"] == "maybe"
    assert res_maybe.json()["sub_status"] == "needs_info"

    # Upgrade to YES with ready_for_tailoring
    payload_yes = {
        "decision": "yes",
        "sub_status": "ready_for_tailoring",
        "decision_reason": "Remote B2B contractor status confirmed.",
        "notes": "Proceeding to tailoring.",
        "reviewer_identity": "operator",
    }
    res_yes = client.post(f"/api/v1/opportunities/{opp_id}/reviews", json=payload_yes)
    assert res_yes.status_code == 201
    assert res_yes.json()["decision"] == "yes"

    # Check history sequence: MAYBE -> YES
    res_hist = client.get(f"/api/v1/opportunities/{opp_id}/reviews")
    assert res_hist.status_code == 200
    hist_data = res_hist.json()
    assert hist_data["total_events"] == 2
    assert hist_data["current_decision"]["decision"] == "yes"
    assert hist_data["history"][0]["decision"] == "yes"
    assert hist_data["history"][1]["decision"] == "maybe"


def test_06_post_human_decision_invalid_substatus_rejected(ui_test_env):
    client = ui_test_env["client"]
    opp_id = ui_test_env["opp_id"]

    # Incompatible decision + sub_status: YES with rejected_deal_breaker
    payload = {
        "decision": "yes",
        "sub_status": "rejected_deal_breaker",
        "decision_reason": "Testing incompatible pair",
        "notes": "",
        "reviewer_identity": "operator",
    }
    res = client.post(f"/api/v1/opportunities/{opp_id}/reviews", json=payload)
    assert res.status_code == 422
    assert "invalid sub_status" in res.json()["detail"].lower()


def test_07_post_human_decision_extra_fields_forbidden(ui_test_env):
    client = ui_test_env["client"]
    opp_id = ui_test_env["opp_id"]

    # Client attempt to inject client-supplied score snapshot
    payload = {
        "decision": "yes",
        "sub_status": "ready_for_tailoring",
        "stage_a_score_snapshot": 99.9,
        "reviewer_identity": "operator",
    }
    res = client.post(f"/api/v1/opportunities/{opp_id}/reviews", json=payload)
    assert res.status_code == 422
    assert "extra" in res.json()["detail"][0]["msg"].lower() or "extra_forbidden" in str(res.json()).lower()


# ---------------------------------------------------------------------------
# D. Safety & Air-Gap Tests
# ---------------------------------------------------------------------------

def test_08_human_yes_does_not_mutate_pipeline_status_or_submit(ui_test_env):
    client = ui_test_env["client"]
    opp_id = ui_test_env["opp_id"]
    opp_repo = ui_test_env["opp_repo"]

    # Record YES
    payload = {
        "decision": "yes",
        "sub_status": "ready_for_tailoring",
        "decision_reason": "Air-gap verification test",
        "notes": "Should remain QUEUED",
        "reviewer_identity": "operator",
    }
    res = client.post(f"/api/v1/opportunities/{opp_id}/reviews", json=payload)
    assert res.status_code == 201

    # Invariant: Opportunity remains in QUEUED status
    opp = opp_repo.get_by_id(opp_id)
    assert opp.status == PipelineStatus.QUEUED
    assert opp.status != PipelineStatus.APPLIED
    assert opp.status != PipelineStatus.REVIEWED


def test_09_human_no_distinct_from_stage_b_disqualified(ui_test_env):
    client = ui_test_env["client"]
    opp_id = ui_test_env["opp_id"]
    suit_repo = ui_test_env["suit_repo"]

    # Record human NO
    payload = {
        "decision": "no",
        "sub_status": "rejected_compensation",
        "decision_reason": "Compensation out of range",
        "notes": "Salary cap below target",
        "reviewer_identity": "operator",
    }
    res = client.post(f"/api/v1/opportunities/{opp_id}/reviews", json=payload)
    assert res.status_code == 201

    # Stage B suitability assessment recommendation remains STRONG_FIT
    b_record = suit_repo.get_current_assessment(opp_id)
    assert b_record.recommendation == SuitabilityRecommendation.STRONG_FIT
    assert b_record.recommendation != SuitabilityRecommendation.DISQUALIFIED


# ---------------------------------------------------------------------------
# E. Stale / Missing Stage B Tests
# ---------------------------------------------------------------------------

def test_10_stale_stage_b_assessment_rejected_with_422(ui_test_env):
    client = ui_test_env["client"]
    opp_id = ui_test_env["opp_id"]
    suit_repo = ui_test_env["suit_repo"]

    # Replace with stale assessment
    stale_assessment = make_test_assessment(opp_id=opp_id, is_stale=True, stale_reason="JOB_CONTENT_CHANGED")
    suit_repo._assessments = [stale_assessment]

    payload = {
        "decision": "yes",
        "sub_status": "ready_for_tailoring",
        "decision_reason": "Test stale rejection",
        "notes": "",
        "reviewer_identity": "operator",
    }
    res = client.post(f"/api/v1/opportunities/{opp_id}/reviews", json=payload)
    assert res.status_code == 422
    assert "stale" in res.json()["detail"].lower()


def test_11_missing_stage_b_assessment_rejected_with_422(ui_test_env):
    client = ui_test_env["client"]
    opp_id = ui_test_env["opp_id"]
    suit_repo = ui_test_env["suit_repo"]

    # Clear all Stage B assessments
    suit_repo._assessments = []

    payload = {
        "decision": "yes",
        "sub_status": "ready_for_tailoring",
        "decision_reason": "Test missing rejection",
        "notes": "",
        "reviewer_identity": "operator",
    }
    res = client.post(f"/api/v1/opportunities/{opp_id}/reviews", json=payload)
    assert res.status_code == 422
    assert "missing" in res.json()["detail"].lower()
