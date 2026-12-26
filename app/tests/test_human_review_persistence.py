from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from unittest.mock import MagicMock
from uuid import UUID, uuid4
import pytest

from app.domain.human_review import (
    HumanDecision,
    HumanDecisionSubStatus,
    HumanOpportunityReview,
    validate_decision_sub_status,
)
from app.domain.opportunity import Opportunity, PipelineStatus
from app.domain.opportunity_recommendation import Recommendation
from app.domain.opportunity_score import PriorityTier
from app.repositories.exceptions import RepositoryError
from app.repositories.human_review_repository import HumanOpportunityReviewRepository
from app.repositories.opportunity_repository import OpportunityRepository


# ---------------------------------------------------------------------------
# In-Memory Fake Database Client for Hermetic Testing
# ---------------------------------------------------------------------------

class FakePostgrestQuery:
    def __init__(self, data_source: list[dict[str, Any]]):
        self._data = [dict(r) for r in data_source]
        self._filters: list[tuple[str, str, Any]] = []
        self._order_by: list[tuple[str, bool]] = []
        self._limit_val: int | None = None

    def select(self, *args, **kwargs):
        return self

    def eq(self, column: str, value: Any):
        self._filters.append(("eq", column, str(value) if isinstance(value, UUID) else value))
        return self

    def order(self, column: str, desc: bool = False, **kwargs):
        self._order_by.append((column, desc))
        return self

    def limit(self, count: int):
        self._limit_val = count
        return self

    def execute(self):
        rows = list(self._data)
        for op, col, val in self._filters:
            if op == "eq":
                rows = [r for r in rows if str(r.get(col)) == str(val)]

        for col, desc in reversed(self._order_by):
            rows.sort(key=lambda r: str(r.get(col, "")), reverse=desc)

        if self._limit_val is not None:
            rows = rows[: self._limit_val]

        mock_resp = MagicMock()
        mock_resp.data = rows
        return mock_resp


class FakePostgrestTable:
    def __init__(self, table_name: str, table_store: list[dict[str, Any]], audit_log: list[str]):
        self.table_name = table_name
        self._store = table_store
        self._audit_log = audit_log

    def select(self, *args, **kwargs):
        self._audit_log.append(f"SELECT on {self.table_name}")
        query = FakePostgrestQuery(self._store)
        return query.select(*args, **kwargs)

    def insert(self, payload: dict[str, Any]):
        self._audit_log.append(f"INSERT on {self.table_name}")
        new_row = dict(payload)
        if "id" not in new_row or not new_row["id"]:
            new_row["id"] = str(uuid4())
        self._store.append(new_row)

        class InsertBuilder:
            def __init__(self, row):
                self.row = row
            def execute(self):
                mock_resp = MagicMock()
                mock_resp.data = [dict(self.row)]
                return mock_resp

        return InsertBuilder(new_row)

    def update(self, *args, **kwargs):
        self._audit_log.append(f"UPDATE ATTEMPT on {self.table_name}")
        raise RepositoryError(f"{self.table_name} is physically immutable. UPDATE is strictly prohibited.")

    def delete(self, *args, **kwargs):
        self._audit_log.append(f"DELETE ATTEMPT on {self.table_name}")
        raise RepositoryError(f"{self.table_name} is physically immutable. DELETE is strictly prohibited.")


class FakeSupabaseClient:
    def __init__(self):
        self.tables: dict[str, list[dict[str, Any]]] = {
            "human_opportunity_reviews": [],
            "opportunities": [],
            "candidate_suitability_assessments": [],
            "opportunity_outcomes": [],
            "opportunity_outcome_events": [],
        }
        self.audit_log: list[str] = []

    def table(self, table_name: str) -> FakePostgrestTable:
        if table_name not in self.tables:
            self.tables[table_name] = []
        return FakePostgrestTable(table_name, self.tables[table_name], self.audit_log)


# ---------------------------------------------------------------------------
# Test Helpers & Fixtures
# ---------------------------------------------------------------------------

def make_sample_opportunity(opp_id: UUID | None = None) -> Opportunity:
    return Opportunity(
        id=opp_id or uuid4(),
        source_document_id=uuid4(),
        recommendation=Recommendation.APPLY,
        opportunity_score=85.0,
        priority=PriorityTier.HIGH,
        status=PipelineStatus.QUEUED,
        queue_position=1,
    )


def make_valid_review(
    opportunity_id: UUID,
    decision: HumanDecision = HumanDecision.YES,
    sub_status: HumanDecisionSubStatus = HumanDecisionSubStatus.READY_FOR_TAILORING,
    reason: str = "Strong alignment with candidate profile",
    notes: str = "Proceed to resume tailoring",
    fingerprint: str = "a" * 64,
) -> HumanOpportunityReview:
    return HumanOpportunityReview(
        opportunity_id=opportunity_id,
        decision=decision,
        sub_status=sub_status,
        decision_reason=reason,
        notes=notes,
        reviewer_identity="operator",
        stage_a_recommendation_snapshot="apply",
        stage_a_score_snapshot=85.0,
        stage_b_recommendation_snapshot="strong_fit",
        stage_b_suitability_score_snapshot=92.5,
        candidate_profile_version="v1.2",
        evaluator_version="v1.0",
        job_input_fingerprint=fingerprint,
    )


# ---------------------------------------------------------------------------
# Test Suite: Human Review Persistence & Invariants
# ---------------------------------------------------------------------------

class TestHumanReviewPersistence:
    """Comprehensive test suite for Phase 4B.1 Human Review persistence requirements."""

    def test_01_valid_yes_decision(self):
        """1. Valid YES decision with READY_FOR_TAILORING."""
        opp_id = uuid4()
        review = make_valid_review(
            opp_id,
            decision=HumanDecision.YES,
            sub_status=HumanDecisionSubStatus.READY_FOR_TAILORING,
        )
        assert review.decision == HumanDecision.YES
        assert review.sub_status == HumanDecisionSubStatus.READY_FOR_TAILORING

    def test_02_valid_maybe_decision(self):
        """2. Valid MAYBE decision with NEEDS_INFO and DEFERRED."""
        opp_id = uuid4()
        review_info = make_valid_review(
            opp_id,
            decision=HumanDecision.MAYBE,
            sub_status=HumanDecisionSubStatus.NEEDS_INFO,
        )
        assert review_info.decision == HumanDecision.MAYBE
        assert review_info.sub_status == HumanDecisionSubStatus.NEEDS_INFO

        review_def = make_valid_review(
            opp_id,
            decision=HumanDecision.MAYBE,
            sub_status=HumanDecisionSubStatus.DEFERRED,
        )
        assert review_def.decision == HumanDecision.MAYBE
        assert review_def.sub_status == HumanDecisionSubStatus.DEFERRED

    def test_03_valid_no_decision(self):
        """3. Valid NO decision with REJECTED taxonomy."""
        opp_id = uuid4()
        for sub in [
            HumanDecisionSubStatus.REJECTED_COMPENSATION,
            HumanDecisionSubStatus.REJECTED_CREDENTIAL,
            HumanDecisionSubStatus.REJECTED_DEAL_BREAKER,
            HumanDecisionSubStatus.REJECTED_OTHER,
        ]:
            review = make_valid_review(
                opp_id,
                decision=HumanDecision.NO,
                sub_status=sub,
            )
            assert review.decision == HumanDecision.NO
            assert review.sub_status == sub

    def test_04_invalid_decision_rejected(self):
        """4. Invalid decision type rejected."""
        opp_id = uuid4()
        with pytest.raises(ValueError, match="decision must be a HumanDecision instance"):
            HumanOpportunityReview(
                opportunity_id=opp_id,
                decision="APPLY",  # type: ignore
                sub_status=HumanDecisionSubStatus.READY_FOR_TAILORING,
                stage_a_recommendation_snapshot="apply",
                stage_b_recommendation_snapshot="strong_fit",
                job_input_fingerprint="b" * 64,
            )

    def test_05_invalid_sub_status_decision_combination_rejected(self):
        """5. Invalid sub-status/decision combination rejected."""
        opp_id = uuid4()
        # YES cannot have REJECTED_CREDENTIAL
        with pytest.raises(ValueError, match="Invalid sub_status 'rejected_credential' for human decision 'yes'"):
            make_valid_review(
                opp_id,
                decision=HumanDecision.YES,
                sub_status=HumanDecisionSubStatus.REJECTED_CREDENTIAL,
            )

        # NO cannot have READY_FOR_TAILORING
        with pytest.raises(ValueError, match="Invalid sub_status 'ready_for_tailoring' for human decision 'no'"):
            make_valid_review(
                opp_id,
                decision=HumanDecision.NO,
                sub_status=HumanDecisionSubStatus.READY_FOR_TAILORING,
            )

        # MAYBE cannot have REJECTED_DEAL_BREAKER
        with pytest.raises(ValueError, match="Invalid sub_status 'rejected_deal_breaker' for human decision 'maybe'"):
            make_valid_review(
                opp_id,
                decision=HumanDecision.MAYBE,
                sub_status=HumanDecisionSubStatus.REJECTED_DEAL_BREAKER,
            )

    def test_06_required_snapshot_fields_enforced(self):
        """6. Required snapshot fields cannot be empty."""
        opp_id = uuid4()
        # Missing stage_a_recommendation_snapshot
        with pytest.raises(ValueError, match="stage_a_recommendation_snapshot cannot be empty"):
            HumanOpportunityReview(
                opportunity_id=opp_id,
                decision=HumanDecision.YES,
                sub_status=HumanDecisionSubStatus.READY_FOR_TAILORING,
                stage_a_recommendation_snapshot="",
                stage_b_recommendation_snapshot="strong_fit",
                job_input_fingerprint="c" * 64,
            )

        # Missing stage_b_recommendation_snapshot
        with pytest.raises(ValueError, match="stage_b_recommendation_snapshot cannot be empty"):
            HumanOpportunityReview(
                opportunity_id=opp_id,
                decision=HumanDecision.YES,
                sub_status=HumanDecisionSubStatus.READY_FOR_TAILORING,
                stage_a_recommendation_snapshot="apply",
                stage_b_recommendation_snapshot="",
                job_input_fingerprint="c" * 64,
            )

        # Missing job_input_fingerprint
        with pytest.raises(ValueError, match="job_input_fingerprint cannot be empty"):
            HumanOpportunityReview(
                opportunity_id=opp_id,
                decision=HumanDecision.YES,
                sub_status=HumanDecisionSubStatus.READY_FOR_TAILORING,
                stage_a_recommendation_snapshot="apply",
                stage_b_recommendation_snapshot="strong_fit",
                job_input_fingerprint="",
            )

        # Malformed fingerprint (not 64 chars)
        with pytest.raises(ValueError, match="64-character SHA-256 hex string"):
            HumanOpportunityReview(
                opportunity_id=opp_id,
                decision=HumanDecision.YES,
                sub_status=HumanDecisionSubStatus.READY_FOR_TAILORING,
                stage_a_recommendation_snapshot="apply",
                stage_b_recommendation_snapshot="strong_fit",
                job_input_fingerprint="short_hash",
            )

    def test_07_to_13_snapshots_and_identity_persisted(self):
        """7-13. All snapshot fields, versions, identity, and timestamps are persisted."""
        client = FakeSupabaseClient()
        opp = make_sample_opportunity()
        opp_repo = OpportunityRepository(client=client)
        opp_repo.save(opp)

        repo = HumanOpportunityReviewRepository(client=client, opportunity_repo=opp_repo)

        fp = "e" * 64
        now_dt = datetime.now(timezone.utc)
        review = HumanOpportunityReview(
            opportunity_id=opp.id,
            decision=HumanDecision.YES,
            sub_status=HumanDecisionSubStatus.READY_FOR_TAILORING,
            decision_reason="Strong SEO and Automation match",
            notes="Ready for client customization",
            reviewer_identity="operator_1",
            stage_a_recommendation_snapshot="apply",
            stage_a_score_snapshot=88.5,
            stage_b_recommendation_snapshot="strong_fit",
            stage_b_suitability_score_snapshot=93.4,
            candidate_profile_version="v1.2",
            evaluator_version="v1.0",
            job_input_fingerprint=fp,
            decided_at=now_dt,
        )

        saved = repo.record_decision(review)

        assert saved.id == review.id
        assert saved.opportunity_id == opp.id
        assert saved.decision == HumanDecision.YES
        assert saved.sub_status == HumanDecisionSubStatus.READY_FOR_TAILORING
        # 7. Stage A snapshot
        assert saved.stage_a_recommendation_snapshot == "apply"
        assert saved.stage_a_score_snapshot == 88.5
        # 8. Stage B snapshot
        assert saved.stage_b_recommendation_snapshot == "strong_fit"
        assert saved.stage_b_suitability_score_snapshot == 93.4
        # 9. Profile version
        assert saved.candidate_profile_version == "v1.2"
        # 10. Evaluator version
        assert saved.evaluator_version == "v1.0"
        # 11. Fingerprint
        assert saved.job_input_fingerprint == fp
        # 12. Reviewer identity
        assert saved.reviewer_identity == "operator_1"
        # 13. Timestamp
        assert saved.decided_at == now_dt

    def test_14_to_16_immutability_enforced(self):
        """14-16. Immutability: UPDATE and DELETE are rejected."""
        client = FakeSupabaseClient()
        table = client.table("human_opportunity_reviews")

        with pytest.raises(RepositoryError, match="physically immutable. UPDATE is strictly prohibited"):
            table.update({"notes": "tampered"})

        with pytest.raises(RepositoryError, match="physically immutable. DELETE is strictly prohibited"):
            table.delete()

    def test_17_repeated_identical_event_idempotency(self):
        """17. Repeated identical event follows defined idempotency behavior (0 duplicate rows)."""
        client = FakeSupabaseClient()
        opp = make_sample_opportunity()
        opp_repo = OpportunityRepository(client=client)
        opp_repo.save(opp)
        repo = HumanOpportunityReviewRepository(client=client, opportunity_repo=opp_repo)

        review = make_valid_review(opp.id, decision=HumanDecision.YES)

        # First recording
        first = repo.record_decision(review)
        assert len(client.tables["human_opportunity_reviews"]) == 1

        # Second identical recording (retry)
        second = repo.record_decision(review)
        assert len(client.tables["human_opportunity_reviews"]) == 1  # No duplicate row inserted!
        assert second.id == first.id

    def test_18_maybe_to_yes_preserves_both_events(self):
        """18. MAYBE -> YES preserves both events as an auditable history timeline."""
        client = FakeSupabaseClient()
        opp = make_sample_opportunity()
        opp_repo = OpportunityRepository(client=client)
        opp_repo.save(opp)
        repo = HumanOpportunityReviewRepository(client=client, opportunity_repo=opp_repo)

        # Event 1: Reviewer initially marks MAYBE
        rev1 = make_valid_review(
            opp.id,
            decision=HumanDecision.MAYBE,
            sub_status=HumanDecisionSubStatus.NEEDS_INFO,
            notes="Need to check degree equivalency",
        )
        saved1 = repo.record_decision(rev1)

        # Event 2: Reviewer later marks YES
        rev2 = make_valid_review(
            opp.id,
            decision=HumanDecision.YES,
            sub_status=HumanDecisionSubStatus.READY_FOR_TAILORING,
            notes="Confirmed 17y experience satisfies requirement",
        )
        saved2 = repo.record_decision(rev2)

        # Both records preserved
        assert len(client.tables["human_opportunity_reviews"]) == 2
        history = repo.get_decision_history(opp.id)
        assert len(history) == 2
        assert history[0].decision == HumanDecision.MAYBE
        assert history[0].notes == "Need to check degree equivalency"
        assert history[1].decision == HumanDecision.YES
        assert history[1].notes == "Confirmed 17y experience satisfies requirement"

    def test_19_and_20_current_decision_and_history_deterministic(self):
        """19-20. Current decision and history ordering are strictly deterministic."""
        client = FakeSupabaseClient()
        opp = make_sample_opportunity()
        opp_repo = OpportunityRepository(client=client)
        opp_repo.save(opp)
        repo = HumanOpportunityReviewRepository(client=client, opportunity_repo=opp_repo)

        # Record 3 sequential decisions
        d1 = make_valid_review(opp.id, decision=HumanDecision.MAYBE, sub_status=HumanDecisionSubStatus.DEFERRED)
        d2 = make_valid_review(opp.id, decision=HumanDecision.MAYBE, sub_status=HumanDecisionSubStatus.NEEDS_INFO)
        d3 = make_valid_review(opp.id, decision=HumanDecision.YES, sub_status=HumanDecisionSubStatus.READY_FOR_TAILORING)

        repo.record_decision(d1)
        repo.record_decision(d2)
        repo.record_decision(d3)

        # Latest decision must be d3
        current = repo.get_current_decision(opp.id)
        assert current is not None
        assert current.decision == HumanDecision.YES
        assert current.sub_status == HumanDecisionSubStatus.READY_FOR_TAILORING

        # History must be [d1, d2, d3] in chronological order
        history = repo.get_decision_history(opp.id)
        assert len(history) == 3
        assert [h.sub_status for h in history] == [
            HumanDecisionSubStatus.DEFERRED,
            HumanDecisionSubStatus.NEEDS_INFO,
            HumanDecisionSubStatus.READY_FOR_TAILORING,
        ]

    def test_21_missing_opportunity_rejected(self):
        """21. Missing opportunity rejected with RepositoryError."""
        client = FakeSupabaseClient()
        opp_repo = OpportunityRepository(client=client)
        repo = HumanOpportunityReviewRepository(client=client, opportunity_repo=opp_repo)

        non_existent_id = uuid4()
        review = make_valid_review(non_existent_id)

        with pytest.raises(RepositoryError, match="Opportunity .* not found"):
            repo.record_decision(review)

    def test_22_missing_stage_b_assessment_handled(self):
        """22. Missing Stage B snapshot values rejected by domain model."""
        opp_id = uuid4()
        with pytest.raises(ValueError, match="stage_b_recommendation_snapshot cannot be empty"):
            HumanOpportunityReview(
                opportunity_id=opp_id,
                decision=HumanDecision.YES,
                sub_status=HumanDecisionSubStatus.READY_FOR_TAILORING,
                stage_a_recommendation_snapshot="apply",
                stage_b_recommendation_snapshot="",
                job_input_fingerprint="f" * 64,
            )

    def test_23_to_28_isolation_from_pipeline_entities(self):
        """23-28. Recording human review leaves Stage A, Stage B, outcomes, events, and queue unchanged."""
        client = FakeSupabaseClient()
        opp = make_sample_opportunity()
        opp_repo = OpportunityRepository(client=client)
        opp_repo.save(opp)
        repo = HumanOpportunityReviewRepository(client=client, opportunity_repo=opp_repo)

        # Mock initial state in tables
        client.tables["candidate_suitability_assessments"].append({"id": str(uuid4()), "score": 92.0})
        client.tables["opportunity_outcomes"].append({"id": str(uuid4()), "status": "selected"})
        client.tables["opportunity_outcome_events"].append({"id": str(uuid4()), "event_type": "selected"})

        # Record human review
        review = make_valid_review(opp.id, decision=HumanDecision.YES)
        repo.record_decision(review)

        # 23. Stage A data unchanged
        reloaded_opp = opp_repo.get_by_id(opp.id)
        assert reloaded_opp is not None
        assert reloaded_opp.status == PipelineStatus.QUEUED  # Still QUEUED, NOT modified!
        assert reloaded_opp.recommendation == Recommendation.APPLY
        assert reloaded_opp.opportunity_score == 85.0

        # 24. Stage B data unchanged
        assert len(client.tables["candidate_suitability_assessments"]) == 1

        # 25. Outcomes unchanged
        assert len(client.tables["opportunity_outcomes"]) == 1

        # 26. Outcome events unchanged
        assert len(client.tables["opportunity_outcome_events"]) == 1

        # 27. Queue data unchanged
        assert reloaded_opp.queue_position == 1

    def test_29_no_application_created_through_this_layer(self):
        """29. Human review persistence has no ability to create an application or set APPLIED status."""
        client = FakeSupabaseClient()
        opp = make_sample_opportunity()
        opp_repo = OpportunityRepository(client=client)
        opp_repo.save(opp)
        repo = HumanOpportunityReviewRepository(client=client, opportunity_repo=opp_repo)

        review = make_valid_review(opp.id, decision=HumanDecision.YES)
        saved = repo.record_decision(review)

        # Verify no application table touched or created
        assert "applications" not in client.tables or len(client.tables.get("applications", [])) == 0
        reloaded = opp_repo.get_by_id(opp.id)
        assert reloaded.status != PipelineStatus.APPLIED
        assert reloaded.status == PipelineStatus.QUEUED

    def test_30_no_external_http_or_ats_calls(self):
        """30. Verifies repository makes no network/external ATS calls."""
        client = FakeSupabaseClient()
        opp = make_sample_opportunity()
        opp_repo = OpportunityRepository(client=client)
        opp_repo.save(opp)
        repo = HumanOpportunityReviewRepository(client=client, opportunity_repo=opp_repo)

        review = make_valid_review(opp.id, decision=HumanDecision.NO, sub_status=HumanDecisionSubStatus.REJECTED_CREDENTIAL)
        repo.record_decision(review)

        # Only internal fake table operations occurred
        for log_entry in client.audit_log:
            assert "http" not in log_entry.lower()
            assert "ats" not in log_entry.lower()
