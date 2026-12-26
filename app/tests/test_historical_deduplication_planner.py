from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID, uuid4
import pytest

from app.domain.raw_document import DocumentType, RawDocument, SourceType
from app.services.historical_deduplication_planner import (
    HistoricalDeduplicationPlanner,
    DeduplicationAuditReport,
    ProposedDeletionCandidate,
)


def _make_doc(
    url: str | None,
    source: SourceType = SourceType.COMPANY_WEBSITE,
    collected_at: datetime | None = None,
    doc_id: UUID | None = None,
) -> RawDocument:
    return RawDocument(
        id=doc_id or uuid4(),
        source=source,
        document_type=DocumentType.JOB_POSTING,
        raw_content="Job Content",
        source_url=url,
        collected_at=collected_at or datetime.now(timezone.utc),
    )


# 1. One unique document remains canonical
def test_single_unique_document_remains_canonical() -> None:
    planner = HistoricalDeduplicationPlanner()
    doc = _make_doc("https://example.com/job/1")
    report = planner.plan_deduplication([doc])
    assert report.total_raw_documents == 1
    assert report.distinct_logical_identities == 1
    assert report.duplicate_groups_count == 0
    assert report.excess_duplicate_rows_count == 0
    assert report.canonical_records_count == 1
    assert report.canonical_records_in_deletion_set == 0


# 2. Multiple duplicate snapshots select the earliest collected_at
def test_multiple_duplicates_select_earliest_collected_at() -> None:
    planner = HistoricalDeduplicationPlanner()
    t1 = datetime(2026, 8, 27, 10, 0, tzinfo=timezone.utc)
    t2 = datetime(2026, 8, 28, 10, 0, tzinfo=timezone.utc)
    t3 = datetime(2026, 8, 29, 10, 0, tzinfo=timezone.utc)

    doc_early = _make_doc("https://example.com/job/1", collected_at=t1)
    doc_mid = _make_doc("https://example.com/job/1", collected_at=t2)
    doc_late = _make_doc("https://example.com/job/1", collected_at=t3)

    report = planner.plan_deduplication([doc_late, doc_early, doc_mid])
    group = report.groups[0]
    assert group.canonical_document_id == doc_early.id
    assert group.canonical_collected_at == t1
    assert len(group.duplicate_document_ids) == 2


# 3. collected_at ties use str(id) as deterministic tie-breaker
def test_collected_at_ties_use_uuid_tiebreaker() -> None:
    planner = HistoricalDeduplicationPlanner()
    t = datetime(2026, 8, 27, 10, 0, tzinfo=timezone.utc)
    id_a = UUID("00000000-0000-0000-0000-000000000001")
    id_b = UUID("00000000-0000-0000-0000-000000000002")

    doc_a = _make_doc("https://example.com/job/tie", collected_at=t, doc_id=id_a)
    doc_b = _make_doc("https://example.com/job/tie", collected_at=t, doc_id=id_b)

    report = planner.plan_deduplication([doc_b, doc_a])
    group = report.groups[0]
    assert group.canonical_document_id == id_a
    assert group.duplicate_document_ids == (id_b,)


# 4. Canonical record is never proposed for deletion
def test_canonical_record_never_in_proposed_deletion_set() -> None:
    planner = HistoricalDeduplicationPlanner()
    doc1 = _make_doc("https://example.com/job/4")
    doc2 = _make_doc("https://example.com/job/4")
    report = planner.plan_deduplication([doc1, doc2])
    assert report.canonical_records_in_deletion_set == 0
    candidate_ids = {c.raw_document_id for c in report.proposed_deletion_candidates}
    assert report.groups[0].canonical_document_id not in candidate_ids


# 5. Tracking parameters normalize to same logical URL
def test_tracking_parameters_normalize_to_same_url() -> None:
    planner = HistoricalDeduplicationPlanner()
    doc1 = _make_doc("https://example.com/job/5?utm_source=linkedin")
    doc2 = _make_doc("https://example.com/job/5?ref=homepage")
    report = planner.plan_deduplication([doc1, doc2])
    assert report.distinct_logical_identities == 1
    assert report.duplicate_groups_count == 1
    assert report.excess_duplicate_rows_count == 1


# 6. Trailing slash normalization works
def test_trailing_slash_normalization() -> None:
    planner = HistoricalDeduplicationPlanner()
    doc1 = _make_doc("https://example.com/job/6/")
    doc2 = _make_doc("https://example.com/job/6")
    report = planner.plan_deduplication([doc1, doc2])
    assert report.distinct_logical_identities == 1
    assert report.duplicate_groups_count == 1


# 7. NULL source_url is never silently grouped as valid URL
def test_null_source_url_handling() -> None:
    planner = HistoricalDeduplicationPlanner()
    doc_null1 = _make_doc(None)
    doc_null2 = _make_doc(None)
    report = planner.plan_deduplication([doc_null1, doc_null2])
    assert report.null_source_url_count == 2
    assert report.distinct_logical_identities == 0
    assert report.duplicate_groups_count == 0


# 8. Empty source_url is never silently treated as valid URL
def test_empty_source_url_handling() -> None:
    planner = HistoricalDeduplicationPlanner()
    doc_empty1 = _make_doc("   ")
    doc_empty2 = _make_doc("")
    report = planner.plan_deduplication([doc_empty1, doc_empty2])
    assert report.empty_source_url_count == 2
    assert report.distinct_logical_identities == 0
    assert report.duplicate_groups_count == 0


# 9. Evidence dependencies calculated correctly
def test_evidence_dependencies_calculated_correctly() -> None:
    planner = HistoricalDeduplicationPlanner()
    doc1 = _make_doc("https://example.com/job/9")
    doc2 = _make_doc("https://example.com/job/9")
    ev1 = {"id": str(uuid4()), "source_document_id": str(doc1.id)}
    ev2 = {"id": str(uuid4()), "source_document_id": str(doc2.id)}
    ev3 = {"id": str(uuid4()), "source_document_id": str(doc2.id)}

    report = planner.plan_deduplication(
        raw_documents=[doc1, doc2],
        evidence_records=[ev1, ev2, ev3],
    )
    assert report.canonical_evidence_protected == 1
    assert report.evidence_rows_affected == 2
    assert report.projected_state.projected_evidence == 1


# 10. Opportunity dependencies calculated correctly
def test_opportunity_dependencies_calculated_correctly() -> None:
    planner = HistoricalDeduplicationPlanner()
    doc1 = _make_doc("https://example.com/job/10")
    doc2 = _make_doc("https://example.com/job/10")
    opp1 = {"id": str(uuid4()), "source_document_id": str(doc1.id)}
    opp2 = {"id": str(uuid4()), "source_document_id": str(doc2.id)}

    report = planner.plan_deduplication(
        raw_documents=[doc1, doc2],
        opportunity_records=[opp1, opp2],
    )
    assert report.canonical_opportunity_protected == 1
    assert report.opportunity_rows_affected == 1
    assert report.projected_state.projected_opportunities == 1


# 11 & 12. Two planner runs produce identical canonical selections and deletion sets
def test_two_planner_runs_produce_identical_results() -> None:
    planner = HistoricalDeduplicationPlanner()
    docs = [
        _make_doc("https://example.com/job/a"),
        _make_doc("https://example.com/job/a"),
        _make_doc("https://example.com/job/b"),
        _make_doc("https://example.com/job/b"),
    ]
    report1 = planner.plan_deduplication(docs)
    report2 = planner.plan_deduplication(docs)

    assert [g.canonical_document_id for g in report1.groups] == [g.canonical_document_id for g in report2.groups]
    assert [c.raw_document_id for c in report1.proposed_deletion_candidates] == [c.raw_document_id for c in report2.proposed_deletion_candidates]


# 13 & 14. Planner performs zero mutations (is_dry_run == True)
def test_planner_is_strictly_dry_run() -> None:
    planner = HistoricalDeduplicationPlanner()
    report = planner.plan_deduplication([_make_doc("https://example.com/job/dry")])
    assert report.is_dry_run is True
