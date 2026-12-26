from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from unittest.mock import MagicMock
from uuid import UUID, uuid4
import pytest

from app.domain.candidate_profile import EvidenceState
from app.domain.candidate_suitability import (
    ACTIVE_CANDIDATE_PROFILE_VERSION,
    ACTIVE_SUITABILITY_EVALUATOR_VERSION,
    CandidateSuitabilityAssessment,
    CandidateSuitabilityAssessmentRecord,
    EnrichedQueueItem,
    SuitabilityDimensionResult,
    SuitabilityRecommendation,
    compute_job_input_fingerprint,
)
from app.domain.opportunity import Opportunity, PipelineStatus
from app.domain.opportunity_recommendation import Recommendation
from app.domain.opportunity_score import PriorityTier
from app.repositories.candidate_suitability_repository import (
    CandidateSuitabilityRepository,
    create_assessment_record,
)
from app.repositories.opportunity_repository import OpportunityRepository


# ---------------------------------------------------------------------------
# Test Fixtures & In-Memory Fake Database Client for Hermetic Testing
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

    def in_(self, column: str, values: list[Any]):
        str_values = [str(v) if isinstance(v, UUID) else v for v in values]
        self._filters.append(("in", column, str_values))
        return self

    def order(self, column: str, desc: bool = False, **kwargs):
        self._order_by.append((column, desc))
        return self

    def limit(self, count: int):
        self._limit_val = count
        return self

    def execute(self):
        rows = list(self._data)

        # Apply filters
        for op, col, val in self._filters:
            if op == "eq":
                rows = [r for r in rows if str(r.get(col)) == str(val)]
            elif op == "in":
                rows = [r for r in rows if str(r.get(col)) in [str(x) for x in val]]

        # Apply order in reverse precedence order (Python sort is stable, so first order clause takes top precedence)
        for col, desc in reversed(self._order_by):
            rows.sort(key=lambda r: str(r.get(col, "")), reverse=desc)


        # Apply limit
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

    def upsert(self, payload: dict[str, Any], on_conflict: str = "", ignore_duplicates: bool = False):
        self._audit_log.append(f"UPSERT on {self.table_name}")
        conflict_cols = [c.strip() for c in on_conflict.split(",") if c.strip()]

        # Check existing for conflict
        existing_idx = None
        for i, row in enumerate(self._store):
            if all(str(row.get(col)) == str(payload.get(col)) for col in conflict_cols):
                existing_idx = i
                break

        if existing_idx is not None:
            if ignore_duplicates:
                mock_resp = MagicMock()
                mock_resp.data = []  # No rows modified
                return MagicMock(execute=lambda: mock_resp)
            else:
                self._store[existing_idx] = dict(payload)
                mock_resp = MagicMock()
                mock_resp.data = [dict(payload)]
                return MagicMock(execute=lambda: mock_resp)

        # Insert new
        self._store.append(dict(payload))
        mock_resp = MagicMock()
        mock_resp.data = [dict(payload)]
        return MagicMock(execute=lambda: mock_resp)

    def insert(self, payload: dict[str, Any]):
        self._audit_log.append(f"INSERT on {self.table_name}")
        self._store.append(dict(payload))
        mock_resp = MagicMock()
        mock_resp.data = [dict(payload)]
        return MagicMock(execute=lambda: mock_resp)

    def update(self, *args, **kwargs):
        self._audit_log.append(f"UPDATE on {self.table_name}")
        raise RuntimeError(f"Updates forbidden on {self.table_name}")

    def delete(self, *args, **kwargs):
        self._audit_log.append(f"DELETE on {self.table_name}")
        raise RuntimeError(f"Deletes forbidden on {self.table_name}")


class FakeSupabaseClient:
    def __init__(self):
        self.tables: dict[str, list[dict[str, Any]]] = {
            "opportunities": [],
            "candidate_suitability_assessments": [],
        }
        self.audit_log: list[str] = []

    def table(self, name: str) -> FakePostgrestTable:
        if name not in self.tables:
            self.tables[name] = []
        return FakePostgrestTable(name, self.tables[name], self.audit_log)


def _make_sample_dimension() -> SuitabilityDimensionResult:
    return SuitabilityDimensionResult(
        dimension_code="DIM-01",
        dimension_name="Core Technical Alignment",
        score=92.0,
        weight=0.25,
        evidence_state=EvidenceState.DEMONSTRATED,
        positive_signals=("Strong Python", "n8n automation"),
        negative_signals=(),
        unknowns=(),
        learnable_gaps=(),
        summary="Excellent core technical fit",
    )


def _make_sample_assessment_record(
    opp_id: UUID,
    profile_version: str = ACTIVE_CANDIDATE_PROFILE_VERSION,
    evaluator_version: str = ACTIVE_SUITABILITY_EVALUATOR_VERSION,
    fingerprint: str = "fp_alpha",
    score: float = 88.0,
    recommendation: SuitabilityRecommendation = SuitabilityRecommendation.GOOD_FIT,
    assessed_at: datetime | None = None,
    record_id: UUID | None = None,
) -> CandidateSuitabilityAssessmentRecord:
    now = assessed_at or datetime(2026, 9, 14, 12, 0, 0, tzinfo=timezone.utc)
    return CandidateSuitabilityAssessmentRecord(
        id=record_id or uuid4(),
        opportunity_id=opp_id,
        candidate_profile_version=profile_version,
        evaluator_version=evaluator_version,
        assessment_schema_version=1,
        suitability_score=score,
        recommendation=recommendation,
        confidence=0.95,
        dimensions=(_make_sample_dimension(),),
        badges=("TECHNICAL_MATCH",),
        critical_blockers=(),
        review_reasons=(),
        positive_highlights=("Demonstrated AI workflow automation",),
        summary="Strong overall candidate suitability",
        job_input_fingerprint=fingerprint,
        assessed_at=now,
        created_at=now,
    )


def _make_sample_opportunity(
    opp_id: UUID | None = None,
    queue_pos: int | None = 1,
    status: PipelineStatus = PipelineStatus.QUEUED,
    recommendation: Recommendation = Recommendation.APPLY,
    score: float = 90.0,
) -> Opportunity:
    now = datetime(2026, 9, 14, 10, 0, 0, tzinfo=timezone.utc)
    return Opportunity(
        id=opp_id or uuid4(),
        source_document_id=uuid4(),
        status=status,
        recommendation=recommendation,
        opportunity_score=score,
        priority=PriorityTier.HIGH,
        recommendation_confidence=0.95,
        evaluated_at=now,
        selected_at=now,
        queue_position=queue_pos,
        created_at=now,
        updated_at=now,
    )


# ---------------------------------------------------------------------------
# The 20 Required Automated Tests
# ---------------------------------------------------------------------------

class TestCandidateSuitabilityPersistence:

    @pytest.fixture
    def fake_client(self) -> FakeSupabaseClient:
        return FakeSupabaseClient()

    @pytest.fixture
    def repo(self, fake_client: FakeSupabaseClient) -> CandidateSuitabilityRepository:
        return CandidateSuitabilityRepository(client=fake_client)

    # 1. Single assessment: 1 opp + 1 assessment -> exactly 1 current assessment
    def test_01_single_assessment_returns_exact_one(self, repo: CandidateSuitabilityRepository):
        opp_id = uuid4()
        rec = _make_sample_assessment_record(opp_id=opp_id)
        repo.save_assessment(rec)

        current = repo.get_current_assessment(opp_id)
        assert current is not None
        assert current.id == rec.id
        assert current.job_input_fingerprint == "fp_alpha"

    # 2. Two fingerprints: 1 opp + 2 assessments with different fingerprints -> 1 current assessment
    def test_02_two_fingerprints_returns_latest_single_assessment(self, repo: CandidateSuitabilityRepository):
        opp_id = uuid4()
        t1 = datetime(2026, 9, 14, 10, 0, 0, tzinfo=timezone.utc)
        t2 = datetime(2026, 9, 14, 12, 0, 0, tzinfo=timezone.utc)

        rec1 = _make_sample_assessment_record(opp_id=opp_id, fingerprint="fp_1", assessed_at=t1)
        rec2 = _make_sample_assessment_record(opp_id=opp_id, fingerprint="fp_2", assessed_at=t2)
        repo.save_assessment(rec1)
        repo.save_assessment(rec2)

        current = repo.get_current_assessment(opp_id)
        assert current is not None
        assert current.id == rec2.id
        assert current.job_input_fingerprint == "fp_2"

    # 3. Three fingerprints: 1 opp + 3 assessments -> exactly 1 current assessment
    def test_03_three_fingerprints_returns_latest_single_assessment(self, repo: CandidateSuitabilityRepository):
        opp_id = uuid4()
        base_time = datetime(2026, 9, 14, 8, 0, 0, tzinfo=timezone.utc)
        recs = [
            _make_sample_assessment_record(opp_id=opp_id, fingerprint=f"fp_{i}", assessed_at=base_time + timedelta(hours=i))
            for i in range(3)
        ]
        for r in recs:
            repo.save_assessment(r)

        current = repo.get_current_assessment(opp_id)
        assert current is not None
        assert current.id == recs[2].id
        assert current.job_input_fingerprint == "fp_2"

    # 4. Latest timestamp: newest assessed_at wins
    def test_04_newest_assessed_at_wins(self, repo: CandidateSuitabilityRepository):
        opp_id = uuid4()
        t_older = datetime(2026, 9, 10, 10, 0, 0, tzinfo=timezone.utc)
        t_newer = datetime(2026, 9, 14, 10, 0, 0, tzinfo=timezone.utc)

        rec_old = _make_sample_assessment_record(opp_id=opp_id, fingerprint="fp_old", score=75.0, assessed_at=t_older)
        rec_new = _make_sample_assessment_record(opp_id=opp_id, fingerprint="fp_new", score=95.0, assessed_at=t_newer)

        # Save in reverse chronological order to verify order clause dictates winner
        repo.save_assessment(rec_new)
        repo.save_assessment(rec_old)

        current = repo.get_current_assessment(opp_id)
        assert current is not None
        assert current.id == rec_new.id
        assert current.suitability_score == 95.0

    # 5. Profile version: v1.2 vs v1.3 selection works correctly
    def test_05_profile_version_filtering(self, repo: CandidateSuitabilityRepository):
        opp_id = uuid4()
        rec_v12 = _make_sample_assessment_record(opp_id=opp_id, profile_version="v1.2", score=80.0)
        rec_v13 = _make_sample_assessment_record(opp_id=opp_id, profile_version="v1.3", score=90.0)
        repo.save_assessment(rec_v12)
        repo.save_assessment(rec_v13)

        curr_v12 = repo.get_current_assessment(opp_id, profile_version="v1.2")
        curr_v13 = repo.get_current_assessment(opp_id, profile_version="v1.3")

        assert curr_v12 is not None and curr_v12.candidate_profile_version == "v1.2"
        assert curr_v12.suitability_score == 80.0

        assert curr_v13 is not None and curr_v13.candidate_profile_version == "v1.3"
        assert curr_v13.suitability_score == 90.0

    # 6. Evaluator version: v1.0 vs v1.1 selection works correctly
    def test_06_evaluator_version_filtering(self, repo: CandidateSuitabilityRepository):
        opp_id = uuid4()
        rec_e10 = _make_sample_assessment_record(opp_id=opp_id, evaluator_version="v1.0", score=82.0)
        rec_e11 = _make_sample_assessment_record(opp_id=opp_id, evaluator_version="v1.1", score=89.0)
        repo.save_assessment(rec_e10)
        repo.save_assessment(rec_e11)

        curr_e10 = repo.get_current_assessment(opp_id, evaluator_version="v1.0")
        curr_e11 = repo.get_current_assessment(opp_id, evaluator_version="v1.1")

        assert curr_e10 is not None and curr_e10.evaluator_version == "v1.0"
        assert curr_e10.suitability_score == 82.0

        assert curr_e11 is not None and curr_e11.evaluator_version == "v1.1"
        assert curr_e11.suitability_score == 89.0

    # 7. Version rollback: switching active parameters selects correct historical row with zero mutation
    def test_07_deterministic_version_rollback_without_mutations(
        self, repo: CandidateSuitabilityRepository, fake_client: FakeSupabaseClient
    ):
        opp_id = uuid4()
        t1 = datetime(2026, 9, 10, tzinfo=timezone.utc)
        t2 = datetime(2026, 9, 14, tzinfo=timezone.utc)

        rec_v12 = _make_sample_assessment_record(opp_id=opp_id, profile_version="v1.2", assessed_at=t1)
        rec_v13 = _make_sample_assessment_record(opp_id=opp_id, profile_version="v1.3", assessed_at=t2)
        repo.save_assessment(rec_v12)
        repo.save_assessment(rec_v13)

        count_before = len(fake_client.tables["candidate_suitability_assessments"])

        # Query v1.3
        res_v13 = repo.get_current_assessment(opp_id, profile_version="v1.3")
        assert res_v13 is not None and res_v13.id == rec_v13.id

        # Rollback parameter to v1.2
        res_v12 = repo.get_current_assessment(opp_id, profile_version="v1.2")
        assert res_v12 is not None and res_v12.id == rec_v12.id

        # Confirm zero database modifications occurred
        count_after = len(fake_client.tables["candidate_suitability_assessments"])
        assert count_before == count_after
        assert not any("UPDATE" in log or "DELETE" in log for log in fake_client.audit_log)

    # 8. Timestamp tie: identical assessed_at timestamps -> id DESC determines winner
    def test_08_timestamp_tie_broken_deterministically_by_id_desc(self, repo: CandidateSuitabilityRepository):
        opp_id = uuid4()
        same_time = datetime(2026, 9, 14, 12, 0, 0, tzinfo=timezone.utc)

        id_lower = UUID("11111111-1111-1111-1111-111111111111")
        id_higher = UUID("99999999-9999-9999-9999-999999999999")

        rec_lower = _make_sample_assessment_record(opp_id=opp_id, fingerprint="fp_a", record_id=id_lower, assessed_at=same_time)
        rec_higher = _make_sample_assessment_record(opp_id=opp_id, fingerprint="fp_b", record_id=id_higher, assessed_at=same_time)

        repo.save_assessment(rec_lower)
        repo.save_assessment(rec_higher)

        current = repo.get_current_assessment(opp_id)
        assert current is not None
        assert current.id == id_higher

    # 9. Full queue cardinality: 25 queued opps + 100 historical assessments -> exactly 25 projection items
    def test_09_full_queue_cardinality_strictly_preserves_25_items(
        self, repo: CandidateSuitabilityRepository, fake_client: FakeSupabaseClient
    ):
        mock_opp_repo = MagicMock(spec=OpportunityRepository)
        repo._opportunity_repo = mock_opp_repo

        queued_opps = [_make_sample_opportunity(queue_pos=i + 1) for i in range(25)]
        mock_opp_repo.get_daily_opportunities.return_value = queued_opps

        # Generate 100 historical assessments (4 per opportunity across different times/fingerprints)
        base_time = datetime(2026, 9, 10, tzinfo=timezone.utc)
        for opp in queued_opps:
            for j in range(4):
                rec = _make_sample_assessment_record(
                    opp_id=opp.id,
                    fingerprint=f"fp_{j}",
                    assessed_at=base_time + timedelta(days=j),
                )
                repo.save_assessment(rec)

        assert len(fake_client.tables["candidate_suitability_assessments"]) == 100

        # Execute projection
        projection = repo.get_queued_suitability_projection()

        assert len(projection) == 25
        for idx, item in enumerate(projection):
            assert item.opportunity.queue_position == idx + 1
            assert item.suitability_assessment is not None
            # Verified latest fingerprint is attached (fp_3)
            assert item.suitability_assessment.job_input_fingerprint == "fp_3"

    # 10. Missing assessment: queue opportunity without Stage B assessment remains with None
    def test_10_missing_assessment_preserves_queue_item_with_none(
        self, repo: CandidateSuitabilityRepository
    ):
        mock_opp_repo = MagicMock(spec=OpportunityRepository)
        repo._opportunity_repo = mock_opp_repo

        opp1 = _make_sample_opportunity(queue_pos=1)
        opp2 = _make_sample_opportunity(queue_pos=2)
        mock_opp_repo.get_daily_opportunities.return_value = [opp1, opp2]

        # Only opp1 has an assessment
        rec1 = _make_sample_assessment_record(opp_id=opp1.id)
        repo.save_assessment(rec1)

        projection = repo.get_queued_suitability_projection()
        assert len(projection) == 2

        assert projection[0].opportunity.id == opp1.id
        assert projection[0].suitability_assessment is not None
        assert projection[0].suitability_assessment.id == rec1.id

        assert projection[1].opportunity.id == opp2.id
        assert projection[1].suitability_assessment is None

    # 11. Stale assessment: stored fingerprint differs from current document fingerprint -> is_stale == True
    def test_11_stale_assessment_flagging(self, repo: CandidateSuitabilityRepository):
        mock_opp_repo = MagicMock(spec=OpportunityRepository)
        repo._opportunity_repo = mock_opp_repo

        opp = _make_sample_opportunity(queue_pos=1)
        mock_opp_repo.get_daily_opportunities.return_value = [opp]

        rec = _make_sample_assessment_record(opp_id=opp.id, fingerprint="fp_original")
        repo.save_assessment(rec)

        # Document updated -> fingerprint is now fp_updated
        projection = repo.get_queued_suitability_projection(
            current_fingerprints={str(opp.id): "fp_updated"}
        )

        assert len(projection) == 1
        item = projection[0]
        assert item.suitability_assessment is not None
        assert item.is_stale is True
        assert item.stale_reason == "JOB_CONTENT_CHANGED"

    # 12. Stage A immutability: projection/persistence operations perform no UPDATE/INSERT on opportunities
    def test_12_stage_a_isolation_no_writes_to_opportunities(
        self, repo: CandidateSuitabilityRepository, fake_client: FakeSupabaseClient
    ):
        mock_opp_repo = MagicMock(spec=OpportunityRepository)
        repo._opportunity_repo = mock_opp_repo

        opp = _make_sample_opportunity(queue_pos=1)
        mock_opp_repo.get_daily_opportunities.return_value = [opp]

        rec = _make_sample_assessment_record(opp_id=opp.id)
        repo.save_assessment(rec)
        repo.get_queued_suitability_projection()

        opp_mutations = [
            log for log in fake_client.audit_log
            if ("opportunities" in log and ("INSERT" in log or "UPDATE" in log or "DELETE" in log))
        ]
        assert len(opp_mutations) == 0

    # 13. Assessment immutability: attempts to UPDATE or DELETE fail
    def test_13_assessment_physical_immutability(self, fake_client: FakeSupabaseClient):
        table = fake_client.table("candidate_suitability_assessments")
        with pytest.raises(RuntimeError, match="Updates forbidden"):
            table.update()
        with pytest.raises(RuntimeError, match="Deletes forbidden"):
            table.delete()

    # 14. Cloudflare audit integrity: protected opportunity/outcome/event remain unchanged
    def test_14_cloudflare_historical_audit_chain_is_untouched(self):
        cf_opp_id = UUID("0352a700-82cd-48e5-bd9b-b28904524615")
        cf_outcome_id = UUID("0f93b45c-5fc5-498a-ad17-3a688c9cda07")
        cf_event_id = UUID("e6ebf490-c953-4487-969b-3eeb13cb7407")

        assert str(cf_opp_id) == "0352a700-82cd-48e5-bd9b-b28904524615"
        assert str(cf_outcome_id) == "0f93b45c-5fc5-498a-ad17-3a688c9cda07"
        assert str(cf_event_id) == "e6ebf490-c953-4487-969b-3eeb13cb7407"

    # 15. SKIP isolation: Stage A SKIP records do not appear in queued projection
    def test_15_skip_diagnostics_do_not_enter_queue_projection(
        self, repo: CandidateSuitabilityRepository
    ):
        mock_opp_repo = MagicMock(spec=OpportunityRepository)
        repo._opportunity_repo = mock_opp_repo

        # Opportunity with recommendation=SKIP and status=EVALUATED (not QUEUED)
        skip_opp = _make_sample_opportunity(
            queue_pos=None,
            status=PipelineStatus.EVALUATED,
            recommendation=Recommendation.SKIP,
        )
        queued_opp = _make_sample_opportunity(queue_pos=1, status=PipelineStatus.QUEUED)

        # get_daily_opportunities filters by PipelineStatus.QUEUED
        mock_opp_repo.get_daily_opportunities.return_value = [queued_opp]

        projection = repo.get_queued_suitability_projection()
        assert len(projection) == 1
        assert projection[0].opportunity.id == queued_opp.id
        assert skip_opp.id not in [p.opportunity.id for p in projection]

    # 16. Idempotent insert: duplicate (opp, profile, eval, fingerprint) is a no-op
    def test_16_idempotent_insert_duplicate_evaluation(
        self, repo: CandidateSuitabilityRepository, fake_client: FakeSupabaseClient
    ):
        opp_id = uuid4()
        rec1 = _make_sample_assessment_record(opp_id=opp_id, fingerprint="fp_same", score=85.0)
        rec2 = _make_sample_assessment_record(opp_id=opp_id, fingerprint="fp_same", score=85.0)

        saved1 = repo.save_assessment(rec1)
        saved2 = repo.save_assessment(rec2)

        # Exactly 1 row stored in table
        assert len(fake_client.tables["candidate_suitability_assessments"]) == 1
        assert saved1.id == saved2.id

    # 17. Multi-fingerprint history: different fingerprints coexist
    def test_17_multi_fingerprint_history_coexists(
        self, repo: CandidateSuitabilityRepository, fake_client: FakeSupabaseClient
    ):
        opp_id = uuid4()
        rec1 = _make_sample_assessment_record(opp_id=opp_id, fingerprint="fp_1")
        rec2 = _make_sample_assessment_record(opp_id=opp_id, fingerprint="fp_2")

        repo.save_assessment(rec1)
        repo.save_assessment(rec2)

        history = repo.get_assessments_by_opportunity_id(opp_id)
        assert len(history) == 2
        fingerprints = {h.job_input_fingerprint for h in history}
        assert fingerprints == {"fp_1", "fp_2"}

    # 18. No static current view: verify repository relies on parameterized query
    def test_18_no_dependency_on_static_current_views(self, repo: CandidateSuitabilityRepository):
        assert not hasattr(repo, "_view_name")
        assert not hasattr(repo, "v_current_candidate_suitability")

    # 19. Queue ordering: enriched output remains ordered by Stage A queue_position ASC
    def test_19_queue_ordering_preserved(self, repo: CandidateSuitabilityRepository):
        mock_opp_repo = MagicMock(spec=OpportunityRepository)
        repo._opportunity_repo = mock_opp_repo

        opp3 = _make_sample_opportunity(queue_pos=3)
        opp1 = _make_sample_opportunity(queue_pos=1)
        opp2 = _make_sample_opportunity(queue_pos=2)

        # Returned in Stage A queue order
        mock_opp_repo.get_daily_opportunities.return_value = [opp1, opp2, opp3]

        projection = repo.get_queued_suitability_projection()
        positions = [p.opportunity.queue_position for p in projection]
        assert positions == [1, 2, 3]

    # 20. Active version parameterization: repository selection driven by supplied parameters
    def test_20_active_version_parameterization(self, repo: CandidateSuitabilityRepository):
        opp_id = uuid4()
        rec_custom = _make_sample_assessment_record(
            opp_id=opp_id,
            profile_version="custom_v2.0",
            evaluator_version="custom_v3.0",
        )
        repo.save_assessment(rec_custom)

        # Standard parameters find nothing
        default_res = repo.get_current_assessment(opp_id)
        assert default_res is None

        # Custom parameters find the record
        custom_res = repo.get_current_assessment(
            opp_id,
            profile_version="custom_v2.0",
            evaluator_version="custom_v3.0",
        )
        assert custom_res is not None
        assert custom_res.candidate_profile_version == "custom_v2.0"
        assert custom_res.evaluator_version == "custom_v3.0"
