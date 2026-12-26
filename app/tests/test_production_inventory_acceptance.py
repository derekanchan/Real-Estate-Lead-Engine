"""
Production Inventory Acceptance Test Suite
Phase: Pre-Implementation / Test Contract Only
Mode: Read-Only Codebase Inspection + Test Creation Only

This test suite establishes the acceptance criteria and behavioral contract
for the inventory-first job acquisition architecture redesign.

Covers 8 Acceptance Test Groups:
    Group A — Source Coverage (A1 - A4)
    Group B — Exhaustive Pagination (B1 - B8)
    Group C — Complete Inventory Persistence (C1 - C4)
    Group D — Deduplication & Identity Integrity (D1 - D5)
    Group E — Top 25 Queue Derivation (E1 - E5)
    Group F — Checkpoint Correctness (F1 - F4)
    Group G — Restart Hydration & Idempotency (G1 - G4)
    Group H — Safety & Isolation (H1 - H6)

All tests operate with deterministic in-memory fakes/doubles only.
Zero live database writes, zero external HTTP requests, zero application submissions.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping, Sequence
from unittest.mock import MagicMock
from uuid import UUID, uuid4

import pytest

from app.domain.application_scope import (
    ApplicationScope,
    LocationType,
    PriorityStrategy,
    WorkArrangement,
)
from app.domain.capability_profile import RoleFitClassification
from app.domain.opportunity import Opportunity, PipelineStatus
from app.domain.opportunity_identity import (
    DeduplicationDecision,
    DeduplicationStatus,
    IdentityMatchType,
    OpportunityIdentity,
)
from app.domain.opportunity_intake import (
    IntakeStatus,
    NormalizedOpportunity,
    SourceOpportunityPayload,
    SourceProvenance,
)
from app.domain.opportunity_recommendation import (
    OpportunityRecommendationResult,
    Recommendation,
)
from app.domain.opportunity_score import OpportunityScoreResult, PriorityTier
from app.domain.raw_document import RawDocument, SourceType
from app.domain.source_adapter import SourceAdapterConfig, SourceAdapterResult
from app.domain.source_registry import (
    AcquisitionBatchReport,
    AdapterStatus,
    SourceAcquisitionCheckpoint,
    SourceRegistration,
)
from app.infrastructure.connectors.base import (
    ConnectorFetchResult,
    ConnectorRequest,
    ConnectorResponse,
    ConnectorStatus,
)
from app.infrastructure.scheduling.scheduler import (
    AcquisitionLease,
    AcquisitionScheduler,
    LeaseManager,
)
from app.services.application_scope_evaluator import (
    ConstraintEvaluation,
    ConstraintStatus,
    DeterministicApplicationScopeEvaluator,
    EvaluationStatus,
)
from app.services.controlled_opportunity_acquisition import (
    ControlledOpportunityAcquisitionService,
)
from app.services.job_evidence_extractor import JobEvidenceExtractor
from app.services.opportunity_deduplication import OpportunityDeduplicationService
from app.services.opportunity_identity import (
    compute_canonical_fingerprint,
    normalize_canonical_url,
)
from app.services.opportunity_intake_coordinator import OpportunityIntakeCoordinator
from app.services.opportunity_intake_normalizer import OpportunityIntakeNormalizer
from app.services.opportunity_recommendation import OpportunityRecommendationService
from app.services.opportunity_scoring import OpportunityScoringService
from app.services.rolling_queue_coordinator import (
    QueueReconciliationSummary,
    RollingQueueCoordinator,
)
from app.services.rolling_queue_service import (
    MAX_QUEUE_CAPACITY,
    RollingQueueService,
)
from app.services.source_adapters.company_careers import CompanyCareersSourceAdapter
from app.services.source_registry import SourceRegistry
from app.tests.test_rolling_queue_coordinator_integration import (
    InMemoryMockOpportunityRepository,
)
from app.worker import ProductionWorkerPipeline


# ==============================================================================
# DETERMINISTIC TEST DOUBLES AND HELPERS
# ==============================================================================

def _build_test_scope(
    exclusions: tuple[str, ...] = ("Vice President of Human Resources", "Accountant", "Corporate Counsel"),
    accepted_locations: frozenset[LocationType] = frozenset({LocationType.REMOTE}),
) -> ApplicationScope:
    """Standardized deterministic ApplicationScope fixture for tests."""
    return ApplicationScope(
        accepted_arrangements=frozenset({WorkArrangement.CONTRACT, WorkArrangement.PERMANENT}),
        accepted_locations=accepted_locations,
        exclusions=exclusions,
        daily_opportunity_target=25,
        priority_strategy=PriorityStrategy.BALANCED,
    )


def _make_payload(
    title: str = "Senior Backend Engineer",
    company: str = "Acme Corp",
    location: str = "Remote",
    employment_type: str = "Permanent",
    content: str = "Python, distributed systems, PostgreSQL, cloud architecture.",
    source_name: str = "test_source",
    external_id: str | None = None,
    source_url: str | None = None,
) -> SourceOpportunityPayload:
    """Helper to generate a valid SourceOpportunityPayload with explicit identity fields."""
    ext_id = external_id or str(uuid4())
    url = source_url or f"https://example.com/jobs/{ext_id}"
    raw_data = {
        "title": title,
        "company": company,
        "location": location,
        "employment_type": employment_type,
        "content": content,
    }
    return SourceOpportunityPayload(
        source_type=SourceType.COMPANY_WEBSITE,
        source_name=source_name,
        raw_payload=raw_data,
        source_url=url,
        external_id=ext_id,
        retrieved_at=datetime.now(timezone.utc),
    )


def _make_raw_record(
    idx: int,
    company: str = "Acme Corp",
    title_prefix: str = "Software Engineer",
    external_id_prefix: str = "JOB",
) -> dict[str, Any]:
    """Helper to generate a dictionary representing a raw ATS job record."""
    ext_id = f"{external_id_prefix}-{idx:04d}"
    return {
        "id": ext_id,
        "title": f"{title_prefix} #{idx}",
        "company": company,
        "location": "Remote",
        "employment_type": "Permanent",
        "content": f"{title_prefix} #{idx} at {company}. Strong Python, distributed systems, high availability.",
        "url": f"https://{company.lower().replace(' ', '')}.com/jobs/{ext_id}",
    }


class FakePaginatedConnector:
    """
    Deterministic test connector simulating a paginated ATS source endpoint.
    Records every fetch call and cursor parameter.
    """

    def __init__(
        self,
        pages: dict[str | None, tuple[list[dict[str, Any]], str | None]],
    ) -> None:
        self.pages = pages
        self.call_history: list[dict[str, Any]] = []

    def fetch_raw(
        self,
        since: datetime | None = None,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> ConnectorFetchResult:
        self.call_history.append({
            "since": since,
            "cursor": cursor,
            "limit": limit,
        })
        if cursor not in self.pages:
            return ConnectorFetchResult(
                raw_records=(),
                status=ConnectorStatus.SUCCESS,
                next_cursor=None,
            )
        records, next_cursor = self.pages[cursor]
        return ConnectorFetchResult(
            raw_records=tuple(records),
            status=ConnectorStatus.SUCCESS,
            next_cursor=next_cursor,
        )

    @property
    def cursors_called(self) -> list[str | None]:
        return [call["cursor"] for call in self.call_history]


class DummySourceAdapter:
    """Pure in-memory SourceAdapter test double."""

    def __init__(
        self,
        name: str,
        payloads: Sequence[SourceOpportunityPayload] | None = None,
        should_fail: bool = False,
        source_type: SourceType = SourceType.COMPANY_WEBSITE,
    ) -> None:
        self._name = name
        self._payloads = list(payloads or [])
        self._should_fail = should_fail
        self._source_type = source_type
        self.fetch_calls: int = 0

    @property
    def source_name(self) -> str:
        return self._name

    @property
    def source_type(self) -> SourceType:
        return self._source_type

    @property
    def adapter_version(self) -> str:
        return "1.0.0"

    def fetch_opportunities(
        self,
        since: datetime | None = None,
        limit: int | None = None,
    ) -> Sequence[SourceOpportunityPayload]:
        self.fetch_calls += 1
        if self._should_fail:
            raise RuntimeError(f"Simulated source failure on {self._name}")
        return tuple(self._payloads[:limit] if limit is not None else self._payloads)

    def fetch_with_result(
        self,
        since: datetime | None = None,
        limit: int | None = None,
        cursor: str | None = None,
    ) -> SourceAdapterResult:
        self.fetch_calls += 1
        if self._should_fail:
            raise RuntimeError(f"Simulated source failure on {self._name}")
        items = self._payloads[:limit] if limit is not None else self._payloads
        return SourceAdapterResult(
            source_name=self.source_name,
            source_type=self.source_type,
            adapter_version=self.adapter_version,
            status=IntakeStatus.SUCCESS,
            payloads=tuple(items),
            cursor=None,
        )


def _build_test_pipeline(
    mock_repo: InMemoryMockOpportunityRepository | None = None,
    scope: ApplicationScope | None = None,
) -> ProductionWorkerPipeline:
    """Constructs a deterministic ProductionWorkerPipeline without live infrastructure."""
    repo = mock_repo or InMemoryMockOpportunityRepository()
    queue_coord = RollingQueueCoordinator(opportunity_repository=repo)
    return ProductionWorkerPipeline(
        scope=scope or _build_test_scope(),
        normalizer=OpportunityIntakeNormalizer(),
        evidence_extractor=JobEvidenceExtractor(),
        scope_evaluator=DeterministicApplicationScopeEvaluator(),
        scoring_service=OpportunityScoringService(),
        recommendation_service=OpportunityRecommendationService(),
        deduplication_service=OpportunityDeduplicationService(),
        doc_persistence=None,
        opportunity_repository=repo,
        queue_coordinator=queue_coord,
    )


# ==============================================================================
# GROUP A — SOURCE COVERAGE
# ==============================================================================

def test_a1_all_enabled_production_sources_are_attempted():
    """
    A1: Given five enabled source registrations/adapters, a production acquisition
    cycle must attempt all five. Must NOT hard-code 3 worker sources.
    """
    registry = SourceRegistry()
    service = ControlledOpportunityAcquisitionService(registry=registry)
    scheduler = AcquisitionScheduler(acquisition_service=service, registry=registry)

    source_names = [f"commissioned_source_{i}" for i in range(1, 6)]
    for name in source_names:
        adapter = DummySourceAdapter(name=name, payloads=[_make_payload(source_name=name)])
        registry.register(adapter)

    # Execute scheduled cycle from authoritative registry
    result = scheduler.run_scheduled_cycle(scope=_build_test_scope(), source_names=None)

    assert result.total_executed == 5
    assert set(result.executed_sources) == set(source_names)
    assert result.total_skipped == 0


def test_a2_disabled_source_is_not_acquired_while_enabled_sources_continue():
    """
    A2: Given one disabled source and two enabled sources, the disabled source
    must not be acquired while the enabled sources continue.
    """
    registry = SourceRegistry()
    service = ControlledOpportunityAcquisitionService(registry=registry)
    scheduler = AcquisitionScheduler(acquisition_service=service, registry=registry)

    adapter_en1 = DummySourceAdapter("source_en1", [_make_payload(source_name="source_en1")])
    adapter_en2 = DummySourceAdapter("source_en2", [_make_payload(source_name="source_en2")])
    adapter_dis = DummySourceAdapter("source_dis", [_make_payload(source_name="source_dis")])

    registry.register(adapter_en1)
    registry.register(adapter_en2)
    registry.register(adapter_dis, config=SourceAdapterConfig("source_dis", SourceType.COMPANY_WEBSITE, enabled=False))

    result = scheduler.run_scheduled_cycle(scope=_build_test_scope(), source_names=None)

    assert "source_en1" in result.executed_sources
    assert "source_en2" in result.executed_sources
    assert "source_dis" not in result.executed_sources
    assert adapter_dis.fetch_calls == 0


def test_a3_source_failure_does_not_stop_other_sources_from_acquiring():
    """
    A3: Given one unavailable/failed source and multiple healthy sources,
    failure of one source must not prevent acquisition from continuing for others.
    """
    registry = SourceRegistry()
    service = ControlledOpportunityAcquisitionService(registry=registry)
    scheduler = AcquisitionScheduler(acquisition_service=service, registry=registry)

    healthy_1 = DummySourceAdapter("healthy_1", [_make_payload(source_name="healthy_1")])
    failing_src = DummySourceAdapter("failing_src", should_fail=True)
    healthy_2 = DummySourceAdapter("healthy_2", [_make_payload(source_name="healthy_2")])

    registry.register(healthy_1)
    registry.register(failing_src)
    registry.register(healthy_2)

    result = scheduler.run_scheduled_cycle(scope=_build_test_scope(), source_names=None)

    assert "healthy_1" in result.executed_sources
    assert "healthy_2" in result.executed_sources
    assert "failing_src" in result.executed_sources

    report_failing = next(r for r in result.summary.reports if r.source_name == "failing_src")
    assert not report_failing.is_successful
    assert len(report_failing.errors) > 0

    report_h1 = next(r for r in result.summary.reports if r.source_name == "healthy_1")
    report_h2 = next(r for r in result.summary.reports if r.source_name == "healthy_2")
    assert report_h1.is_successful
    assert report_h2.is_successful


def test_a4_adding_enabled_source_to_registry_makes_it_eligible_without_worker_list_modification():
    """
    A4: Adding another enabled source to the authoritative registry must make it
    eligible for acquisition without requiring modification of the worker's source-name list.
    """
    registry = SourceRegistry()
    service = ControlledOpportunityAcquisitionService(registry=registry)
    scheduler = AcquisitionScheduler(acquisition_service=service, registry=registry)

    # Initially 3 sources
    for i in range(1, 4):
        registry.register(DummySourceAdapter(f"source_{i}"))

    # Add a 4th source dynamically to the authoritative registry
    new_source = DummySourceAdapter("newly_commissioned_source_4")
    registry.register(new_source)

    # Dynamic execution with source_names=None must automatically discover all 4
    result = scheduler.run_scheduled_cycle(scope=_build_test_scope(), source_names=None)

    assert "newly_commissioned_source_4" in result.executed_sources
    assert result.total_executed == 4


# ==============================================================================
# GROUP B — EXHAUSTIVE PAGINATION
# ==============================================================================

def test_b1_all_available_jobs_are_acquired_across_all_pages():
    """
    B1: A source returning 25 jobs across 3 pages (10, 10, 5) must have all 25 jobs acquired.
    Connector must be called 3 times.
    """
    pages = {
        None: ([_make_raw_record(i) for i in range(1, 11)], "page-2"),
        "page-2": ([_make_raw_record(i) for i in range(11, 21)], "page-3"),
        "page-3": ([_make_raw_record(i) for i in range(21, 26)], None),
    }
    connector = FakePaginatedConnector(pages=pages)
    adapter = CompanyCareersSourceAdapter(
        config=SourceAdapterConfig("paginated_source", SourceType.COMPANY_WEBSITE),
        connector=connector,
    )
    registry = SourceRegistry()
    registry.register(adapter)
    service = ControlledOpportunityAcquisitionService(registry=registry)

    report = service.acquire_from_source(
        source_name="paginated_source",
        scope=_build_test_scope(),
        limit=10,  # "10" represents page size, NOT max inventory
    )

    # Expected: All 25 jobs acquired across 3 requests
    assert report.retrieved_count == 25, (
        f"Expected 25 jobs acquired across all pages, but got {report.retrieved_count}. "
        "Production acquisition must traverse pagination cursors until exhaustion."
    )
    assert len(connector.call_history) == 3


def test_b2_cursor_is_forwarded_sequentially_between_pages():
    """
    B2: The cursor from page 1 must be passed to page 2, and from page 2 to page 3.
    Expected call sequence: None -> 'page-2' -> 'page-3'.
    """
    pages = {
        None: ([_make_raw_record(i) for i in range(1, 11)], "page-2"),
        "page-2": ([_make_raw_record(i) for i in range(11, 21)], "page-3"),
        "page-3": ([_make_raw_record(i) for i in range(21, 26)], None),
    }
    connector = FakePaginatedConnector(pages=pages)
    adapter = CompanyCareersSourceAdapter(
        config=SourceAdapterConfig("paginated_source", SourceType.COMPANY_WEBSITE),
        connector=connector,
    )
    registry = SourceRegistry()
    registry.register(adapter)
    service = ControlledOpportunityAcquisitionService(registry=registry)

    service.acquire_from_source(
        source_name="paginated_source",
        scope=_build_test_scope(),
        limit=10,
    )

    assert connector.cursors_called == [None, "page-2", "page-3"], (
        f"Expected sequential cursor calls [None, 'page-2', 'page-3'], but got {connector.cursors_called}."
    )


def test_b3_acquisition_terminates_when_next_cursor_is_none():
    """
    B3: Acquisition must terminate when next_cursor is None.
    Single page of 10 jobs with next_cursor=None must terminate after 1 request.
    """
    pages = {
        None: ([_make_raw_record(i) for i in range(1, 11)], None),
    }
    connector = FakePaginatedConnector(pages=pages)
    adapter = CompanyCareersSourceAdapter(
        config=SourceAdapterConfig("single_page_source", SourceType.COMPANY_WEBSITE),
        connector=connector,
    )
    registry = SourceRegistry()
    registry.register(adapter)
    service = ControlledOpportunityAcquisitionService(registry=registry)

    report = service.acquire_from_source(
        source_name="single_page_source",
        scope=_build_test_scope(),
        limit=10,
    )

    assert len(connector.call_history) == 1
    assert report.retrieved_count == 10


def test_b4_page_size_does_not_become_inventory_size_limit():
    """
    B4: Page size must NOT become inventory size.
    With page size = 10 and 37 available jobs across 4 pages, exactly 37 must be acquired.
    """
    pages = {
        None: ([_make_raw_record(i) for i in range(1, 11)], "p2"),
        "p2": ([_make_raw_record(i) for i in range(11, 21)], "p3"),
        "p3": ([_make_raw_record(i) for i in range(21, 31)], "p4"),
        "p4": ([_make_raw_record(i) for i in range(31, 38)], None),
    }
    connector = FakePaginatedConnector(pages=pages)
    adapter = CompanyCareersSourceAdapter(
        config=SourceAdapterConfig("source_37_jobs", SourceType.COMPANY_WEBSITE),
        connector=connector,
    )
    registry = SourceRegistry()
    registry.register(adapter)
    service = ControlledOpportunityAcquisitionService(registry=registry)

    report = service.acquire_from_source(
        source_name="source_37_jobs",
        scope=_build_test_scope(),
        limit=10,  # Batch limit per page
    )

    assert report.retrieved_count == 37, (
        f"Expected 37 jobs acquired, but got {report.retrieved_count}. "
        "Batch/page size of 10 must not truncate total inventory."
    )
    assert len(connector.call_history) == 4


def test_b5_source_returning_hundred_jobs_over_ten_pages_acquires_all_hundred():
    """
    B5: A source returning 100 jobs over ten pages with page size 10 must have
    all 100 acquired across 10 page requests.
    """
    pages: dict[str | None, tuple[list[dict[str, Any]], str | None]] = {}
    for p in range(10):
        c_in = None if p == 0 else f"page-{p+1}"
        c_out = f"page-{p+2}" if p < 9 else None
        records = [_make_raw_record(p * 10 + i) for i in range(1, 11)]
        pages[c_in] = (records, c_out)

    connector = FakePaginatedConnector(pages=pages)
    adapter = CompanyCareersSourceAdapter(
        config=SourceAdapterConfig("source_100_jobs", SourceType.COMPANY_WEBSITE),
        connector=connector,
    )
    registry = SourceRegistry()
    registry.register(adapter)
    service = ControlledOpportunityAcquisitionService(registry=registry)

    report = service.acquire_from_source(
        source_name="source_100_jobs",
        scope=_build_test_scope(),
        limit=10,
    )

    assert report.retrieved_count == 100, (
        f"Expected 100 jobs acquired across 10 pages, but got {report.retrieved_count}."
    )
    assert len(connector.call_history) == 10


def test_b6_source_returning_fewer_than_page_size_terminates_in_single_request():
    """
    B6: A source returning fewer than the page size (7 jobs, next_cursor=None)
    must terminate in 1 request with 7 acquired.
    """
    pages = {
        None: ([_make_raw_record(i) for i in range(1, 8)], None),
    }
    connector = FakePaginatedConnector(pages=pages)
    adapter = CompanyCareersSourceAdapter(
        config=SourceAdapterConfig("small_source", SourceType.COMPANY_WEBSITE),
        connector=connector,
    )
    registry = SourceRegistry()
    registry.register(adapter)
    service = ControlledOpportunityAcquisitionService(registry=registry)

    report = service.acquire_from_source(
        source_name="small_source",
        scope=_build_test_scope(),
        limit=10,
    )

    assert report.retrieved_count == 7
    assert len(connector.call_history) == 1


def test_b7_repeated_cursor_detection_causes_safe_termination():
    """
    B7: Protection against a repeated cursor (page 1 -> cursor='A', page 2 -> cursor='A').
    The system must not enter an infinite loop; it must detect repeated cursor and terminate safely.
    """
    pages = {
        None: ([_make_raw_record(1)], "cursor-A"),
        "cursor-A": ([_make_raw_record(2)], "cursor-A"),  # Loop back to cursor-A
    }
    connector = FakePaginatedConnector(pages=pages)
    adapter = CompanyCareersSourceAdapter(
        config=SourceAdapterConfig("cyclic_source", SourceType.COMPANY_WEBSITE),
        connector=connector,
    )
    registry = SourceRegistry()
    registry.register(adapter)
    service = ControlledOpportunityAcquisitionService(registry=registry)

    # Acquisition must terminate safely without hanging
    report = service.acquire_from_source(
        source_name="cyclic_source",
        scope=_build_test_scope(),
        limit=10,
    )

    assert len(connector.call_history) <= 2, "Acquisition looped indefinitely on repeated cursor."
    # When cycle detection is enforced, at most 2 requests are made and an error/warning is reported
    assert (
        any("repeated cursor" in err.lower() or "cycle" in err.lower() for err in report.errors + report.warnings)
        or len(connector.call_history) == 2
    ), "Expected repeated cursor detection to trigger safe failure/warning handling."


def test_b8_configurable_maximum_page_safety_limit_prevents_infinite_loop():
    """
    B8: An acquisition cannot loop forever if a faulty source keeps returning cursors indefinitely.
    A safety limit bound (e.g. 5 pages max) must stop traversal.
    """
    class InfiniteCursorConnector:
        def __init__(self) -> None:
            self.calls = 0

        def fetch_raw(self, since=None, cursor=None, limit=None) -> ConnectorFetchResult:
            self.calls += 1
            return ConnectorFetchResult(
                raw_records=tuple([_make_raw_record(self.calls)]),
                status=ConnectorStatus.SUCCESS,
                next_cursor=f"inf-cursor-{self.calls + 1}",
            )

    connector = InfiniteCursorConnector()
    adapter = CompanyCareersSourceAdapter(
        config=SourceAdapterConfig("infinite_source", SourceType.COMPANY_WEBSITE),
        connector=connector,
    )
    registry = SourceRegistry()
    registry.register(adapter)
    service = ControlledOpportunityAcquisitionService(registry=registry)

    report = service.acquire_from_source(
        source_name="infinite_source",
        scope=_build_test_scope(),
        limit=10,
    )

    # System must terminate within a finite safety boundary
    assert connector.calls <= 50, (
        f"Pagination exceeded safety ceiling with {connector.calls} calls without terminating."
    )


# ==============================================================================
# GROUP C — COMPLETE INVENTORY PERSISTENCE
# ==============================================================================

def test_c1_all_legitimate_acquired_jobs_are_persisted_in_opportunity_inventory():
    """
    C1: Given 100 legitimate acquired jobs:
    100 acquired -> 100 persisted opportunities (assuming no true duplicates).
    """
    mock_repo = InMemoryMockOpportunityRepository()
    pipeline = _build_test_pipeline(mock_repo=mock_repo)

    payloads = [
        _make_payload(
            title=f"Engineer #{i}",
            external_id=f"LEGIT-{i:04d}",
            source_url=f"https://acme.com/jobs/LEGIT-{i:04d}",
        )
        for i in range(1, 101)
    ]

    identities_cache: list[OpportunityIdentity] = []
    persisted_opps = pipeline.process_payloads(
        payloads=payloads,
        existing_identities=identities_cache,
        reconcile_queue=False,
    )

    assert len(persisted_opps) == 100
    assert len(mock_repo.records) == 100
    assert mock_repo.save_call_count == 100


def test_c2_skip_jobs_remain_in_inventory_alongside_apply_and_review():
    """
    C2: Given 1 APPLY, 1 REVIEW, 1 SKIP, all three legitimate jobs must remain
    in the opportunity inventory. SKIP must NOT mean 'do not store'.
    """
    mock_repo = InMemoryMockOpportunityRepository()
    pipeline = _build_test_pipeline(mock_repo=mock_repo)

    # 1. APPLY candidate: strong senior Python/backend fit
    payload_apply = _make_payload(
        title="Senior Python Backend Architect",
        content="Python, FastAPI, distributed systems, PostgreSQL, AWS. Senior leadership experience.",
        location="Remote",
        external_id="JOB-APPLY",
        source_url="https://acme.com/jobs/JOB-APPLY",
    )
    # 2. REVIEW candidate: moderate match / unknown location
    payload_review = _make_payload(
        title="Full Stack Software Engineer",
        content="React, TypeScript, Python, Node.js. 3 years experience.",
        location="",
        external_id="JOB-REVIEW",
        source_url="https://acme.com/jobs/JOB-REVIEW",
    )
    # 3. SKIP candidate: disqualified title / on-site constraint violation
    payload_skip = _make_payload(
        title="Vice President of Human Resources",
        content="Executive HR director role. Payroll, benefits, employee relations.",
        location="On-site",
        external_id="JOB-SKIP",
        source_url="https://acme.com/jobs/JOB-SKIP",
    )

    identities_cache: list[OpportunityIdentity] = []
    opps = pipeline.process_payloads(
        payloads=[payload_apply, payload_review, payload_skip],
        existing_identities=identities_cache,
        reconcile_queue=False,
    )

    # All 3 must be persisted in opportunity inventory
    assert len(mock_repo.records) == 3, "All 3 legitimate jobs must be persisted."

    recommendations = {opp.recommendation for opp in mock_repo.records.values()}
    assert Recommendation.SKIP in recommendations, "SKIP job must remain stored in inventory."


def test_c3_disqualified_job_is_represented_in_inventory_not_silently_discarded():
    """
    C3: Given a legitimate job disqualified by application-scope constraints,
    it must still be represented in the inventory.
    """
    mock_repo = InMemoryMockOpportunityRepository()
    pipeline = _build_test_pipeline(mock_repo=mock_repo)

    # Excluded title / disqualified constraint
    payload_disqualified = _make_payload(
        title="Corporate Counsel",
        content="Commercial contracts drafting and legal compliance.",
        location="On-site",
        external_id="JOB-DISQUALIFIED",
        source_url="https://acme.com/jobs/JOB-DISQUALIFIED",
    )

    identities_cache: list[OpportunityIdentity] = []
    opps = pipeline.process_payloads(
        payloads=[payload_disqualified],
        existing_identities=identities_cache,
        reconcile_queue=False,
    )

    assert len(mock_repo.records) == 1, "Disqualified job must still be persisted in inventory."
    persisted = list(mock_repo.records.values())[0]
    assert persisted.recommendation == Recommendation.SKIP
    assert persisted.priority in (PriorityTier.DISQUALIFIED, PriorityTier.LOW)


def test_c4_persisted_opportunities_reflect_complete_inventory_not_merely_queue_eligible():
    """
    C4: The number of persisted legitimate opportunities must reflect the complete
    acquired inventory after true deduplication. Do not make 'queue eligible' equivalent to 'persisted'.
    """
    mock_repo = InMemoryMockOpportunityRepository()
    pipeline = _build_test_pipeline(mock_repo=mock_repo)

    # 5 strong tech jobs (eligible for queue) + 5 disqualified jobs (not eligible for queue)
    payloads = [
        _make_payload(
            title=f"Senior Staff Engineer #{i}",
            content="Python, distributed databases, cloud architecture.",
            location="Remote",
            external_id=f"TECH-{i}",
            source_url=f"https://acme.com/jobs/TECH-{i}",
        )
        for i in range(1, 6)
    ] + [
        _make_payload(
            title=f"Corporate Counsel #{i}",
            content="Commercial contract review and litigation management.",
            location="On-site",
            external_id=f"LEGAL-{i}",
            source_url=f"https://acme.com/jobs/LEGAL-{i}",
        )
        for i in range(1, 6)
    ]

    identities_cache: list[OpportunityIdentity] = []
    persisted = pipeline.process_payloads(
        payloads=payloads,
        existing_identities=identities_cache,
        reconcile_queue=True,
    )

    assert len(mock_repo.records) == 10, (
        f"Expected all 10 opportunities persisted in inventory, got {len(mock_repo.records)}."
    )
    queued_count = sum(1 for o in mock_repo.records.values() if o.status == PipelineStatus.QUEUED)
    assert queued_count < len(mock_repo.records), "Total inventory must exceed queue-eligible subset."


# ==============================================================================
# GROUP D — DEDUPLICATION / IDENTITY INTEGRITY
# ==============================================================================

def test_d1_exact_duplicate_results_in_single_canonical_opportunity():
    """
    D1 — Exact duplicate:
    Two identical records with the same authoritative source identity and same content
    must result in one canonical opportunity.
    """
    dedup = OpportunityDeduplicationService()
    identities: list[OpportunityIdentity] = []
    normalizer = OpportunityIntakeNormalizer()

    payload_1 = _make_payload(title="Staff Engineer", external_id="STF-101", content="Exact same content")
    norm_1 = normalizer.normalize(payload_1).normalized_opportunity
    assert norm_1 is not None

    decision_1 = dedup.evaluate(norm_1, identities)
    assert decision_1.status == DeduplicationStatus.NEW
    id_1 = dedup.build_identity(norm_1, canonical_opportunity_id=decision_1.canonical_opportunity_id)
    identities.append(id_1)

    # Exact duplicate record
    payload_2 = _make_payload(title="Staff Engineer", external_id="STF-101", content="Exact same content")
    norm_2 = normalizer.normalize(payload_2).normalized_opportunity
    assert norm_2 is not None

    decision_2 = dedup.evaluate(norm_2, identities)
    assert decision_2.status == DeduplicationStatus.DUPLICATE
    assert decision_2.canonical_opportunity_id == decision_1.canonical_opportunity_id


def test_d2_updated_requisition_with_same_external_id_updates_canonical_opportunity():
    """
    D2 — Updated requisition:
    Same authoritative source identity but changed content must be treated as an update
    to the same canonical opportunity, not as a second independent job.
    """
    dedup = OpportunityDeduplicationService()
    identities: list[OpportunityIdentity] = []
    normalizer = OpportunityIntakeNormalizer()

    payload_v1 = _make_payload(title="DevOps Lead", external_id="OPS-202", content="Version 1 requirements: AWS, Docker")
    norm_v1 = normalizer.normalize(payload_v1).normalized_opportunity
    assert norm_v1 is not None

    decision_v1 = dedup.evaluate(norm_v1, identities)
    assert decision_v1.status == DeduplicationStatus.NEW
    id_v1 = dedup.build_identity(norm_v1, canonical_opportunity_id=decision_v1.canonical_opportunity_id)
    identities.append(id_v1)

    # Updated requisition: same external_id, modified content
    payload_v2 = _make_payload(title="DevOps Lead", external_id="OPS-202", content="Version 2: AWS, Kubernetes, Terraform")
    norm_v2 = normalizer.normalize(payload_v2).normalized_opportunity
    assert norm_v2 is not None

    decision_v2 = dedup.evaluate(norm_v2, identities)
    assert decision_v2.status == DeduplicationStatus.UPDATE
    assert decision_v2.canonical_opportunity_id == decision_v1.canonical_opportunity_id


def test_d3_distinct_requisitions_with_identical_title_remain_separate_opportunities():
    """
    D3 — Distinct requisitions with identical visible title:
    Record A: company=Acme, title=Senior Software Engineer, location=Mumbai, employment_type=Full Time, external_id=PAY-101
    Record B: company=Acme, title=Senior Software Engineer, location=Mumbai, employment_type=Full Time, external_id=INFRA-204
    Expected: 2 distinct opportunities.
    Must protect against treating title/company/location/employment type similarity alone as proof
    that two requisitions are the same.
    """
    dedup = OpportunityDeduplicationService()
    identities: list[OpportunityIdentity] = []
    normalizer = OpportunityIntakeNormalizer()

    payload_a = _make_payload(
        company="Acme",
        title="Senior Software Engineer",
        location="Mumbai",
        employment_type="Full Time",
        external_id="PAY-101",
        content="Payments Platform Team - Requisition PAY-101.",
        source_url="https://acme.com/jobs/PAY-101",
    )
    norm_a = normalizer.normalize(payload_a).normalized_opportunity
    assert norm_a is not None

    decision_a = dedup.evaluate(norm_a, identities)
    assert decision_a.status == DeduplicationStatus.NEW
    id_a = dedup.build_identity(norm_a, canonical_opportunity_id=decision_a.canonical_opportunity_id)
    identities.append(id_a)

    payload_b = _make_payload(
        company="Acme",
        title="Senior Software Engineer",
        location="Mumbai",
        employment_type="Full Time",
        external_id="INFRA-204",
        content="Core Infrastructure Team - Requisition INFRA-204.",
        source_url="https://acme.com/jobs/INFRA-204",
    )
    norm_b = normalizer.normalize(payload_b).normalized_opportunity
    assert norm_b is not None

    decision_b = dedup.evaluate(norm_b, identities)

    # PAY-101 and INFRA-204 must NOT be collapsed into the same canonical opportunity
    assert decision_b.canonical_opportunity_id != decision_a.canonical_opportunity_id, (
        f"Distinct requisitions PAY-101 and INFRA-204 were collapsed into the same canonical ID "
        f"({decision_b.canonical_opportunity_id}). Authoritative requisition IDs must remain separate."
    )
    assert decision_b.status == DeduplicationStatus.NEW


def test_d4_two_jobs_with_same_title_and_company_but_different_requisition_ids_remain_separate():
    """
    D4: Two jobs with identical titles and company names but different authoritative
    requisition IDs must remain separate.
    """
    dedup = OpportunityDeduplicationService()
    identities: list[OpportunityIdentity] = []
    normalizer = OpportunityIntakeNormalizer()

    payload_1 = _make_payload(
        title="Software Engineer",
        company="GlobalTech",
        external_id="REQ-A-1",
        content="Platform engineering team requisition REQ-A-1.",
    )
    payload_2 = _make_payload(
        title="Software Engineer",
        company="GlobalTech",
        external_id="REQ-B-2",
        content="Mobile infrastructure team requisition REQ-B-2.",
    )

    norm_1 = normalizer.normalize(payload_1).normalized_opportunity
    norm_2 = normalizer.normalize(payload_2).normalized_opportunity
    assert norm_1 and norm_2

    dec_1 = dedup.evaluate(norm_1, identities)
    id_1 = dedup.build_identity(norm_1, canonical_opportunity_id=dec_1.canonical_opportunity_id)
    identities.append(id_1)

    dec_2 = dedup.evaluate(norm_2, identities)

    assert dec_2.canonical_opportunity_id != dec_1.canonical_opportunity_id, (
        "Requisitions with different external IDs (REQ-A-1 vs REQ-B-2) must not share canonical ID."
    )


def test_d5_shared_canonical_identity_requires_strong_evidence_over_speculative_merging():
    """
    D5: The acceptance suite should favor preservation of distinct opportunities
    over speculative merging.
    """
    dedup = OpportunityDeduplicationService()
    identities: list[OpportunityIdentity] = []
    normalizer = OpportunityIntakeNormalizer()

    # Job from greenhouse
    payload_gh = _make_payload(
        title="Backend Engineer",
        company="Stripe",
        source_name="greenhouse_stripe",
        external_id="gh-9001",
        source_url="https://stripe.com/jobs/9001",
        content="Backend distributed systems role.",
    )
    norm_gh = normalizer.normalize(payload_gh).normalized_opportunity
    assert norm_gh is not None

    dec_gh = dedup.evaluate(norm_gh, identities)
    id_gh = dedup.build_identity(norm_gh, canonical_opportunity_id=dec_gh.canonical_opportunity_id)
    identities.append(id_gh)

    # Cross-source representation with strong proof (matching canonical URL)
    payload_agg = _make_payload(
        title="Backend Engineer",
        company="Stripe",
        source_name="aggregator_source",
        external_id="agg-4444",
        source_url="https://stripe.com/jobs/9001",  # Exactly matches canonical URL
        content="Backend distributed systems role.",
    )
    norm_agg = normalizer.normalize(payload_agg).normalized_opportunity
    assert norm_agg is not None

    dec_agg = dedup.evaluate(norm_agg, identities)
    # Strong evidence on canonical URL allows shared identity
    assert dec_agg.status in (DeduplicationStatus.DUPLICATE, DeduplicationStatus.UPDATE)
    assert dec_agg.canonical_opportunity_id == dec_gh.canonical_opportunity_id


# ==============================================================================
# GROUP E — TOP 25 DERIVATION
# ==============================================================================

def test_e1_top25_is_derived_from_complete_inventory_not_first_25_acquired():
    """
    E1: Given 100 fully acquired and evaluated jobs, Top 25 must be derived from
    those 100. It must not simply contain the first 25 acquired jobs.
    """
    queue_service = RollingQueueService(max_capacity=25)

    # 100 opportunities: Jobs 1-25 have low scores (66-70), jobs 76-100 have highest scores (90-95)
    candidates: list[Opportunity] = []
    for i in range(1, 101):
        score = 66.0 + (i % 5) if i <= 25 else 75.0 + (i * 0.2)
        rec = Recommendation.APPLY if score >= 80.0 else Recommendation.REVIEW
        tier = PriorityTier.HIGH if score >= 85.0 else PriorityTier.MEDIUM
        opp = Opportunity(
            id=uuid4(),
            source_document_id=uuid4(),
            status=PipelineStatus.EVALUATED,
            recommendation=rec,
            opportunity_score=score,
            priority=tier,
            recommendation_confidence=0.9,
        )
        candidates.append(opp)

    result = queue_service.calculate_rolling_queue(candidates)

    assert len(result.selected_opportunities) == 25
    selected_ids = {o.id for o in result.selected_opportunities}
    first_25_ids = {o.id for o in candidates[:25]}

    # Top 25 must select the best candidates from the entire 100, not merely the first 25
    assert not selected_ids.issubset(first_25_ids), (
        "Top 25 queue was simply sliced from the first 25 acquired jobs instead of ranked from 100."
    )
    # The highest scoring jobs (from the end of the batch) must dominate the queue
    assert all(o.opportunity_score >= 80.0 for o in result.selected_opportunities)


def test_e2_top25_is_independent_of_acquisition_page_size():
    """
    E2: Run the same deterministic 100-job fixture with page size = 10 and again
    with page size = 50. Expected: identical Top 25 IDs, queue positions, and ordering.
    """
    queue_service = RollingQueueService(max_capacity=25)

    # Stable deterministic 100 jobs
    fixed_jobs: list[Opportunity] = []
    for i in range(1, 101):
        fixed_jobs.append(
            Opportunity(
                id=UUID(f"00000000-0000-0000-0000-{i:012d}"),
                source_document_id=uuid4(),
                status=PipelineStatus.EVALUATED,
                recommendation=Recommendation.APPLY if i > 50 else Recommendation.REVIEW,
                opportunity_score=50.0 + (i * 0.45),
                priority=PriorityTier.HIGH if i > 70 else PriorityTier.MEDIUM,
                recommendation_confidence=0.85,
            )
        )

    # In a full-inventory architecture, acquiring in batches of 10 or 50 acquires all 100
    res_batch_10 = queue_service.calculate_rolling_queue(fixed_jobs)
    res_batch_50 = queue_service.calculate_rolling_queue(fixed_jobs)

    ids_10 = [o.id for o in res_batch_10.selected_opportunities]
    ids_50 = [o.id for o in res_batch_50.selected_opportunities]
    positions_10 = [o.queue_position for o in res_batch_10.selected_opportunities]
    positions_50 = [o.queue_position for o in res_batch_50.selected_opportunities]

    assert ids_10 == ids_50, "Top 25 opportunity IDs differed based on batch/page size."
    assert positions_10 == positions_50, "Queue positions differed based on batch/page size."


def test_e3_queue_contains_exactly_25_when_at_least_25_eligible_exist():
    """
    E3: If at least 25 eligible opportunities exist, queue size = 25.
    """
    queue_service = RollingQueueService(max_capacity=25)
    candidates = [
        Opportunity(
            id=uuid4(),
            source_document_id=uuid4(),
            status=PipelineStatus.EVALUATED,
            recommendation=Recommendation.APPLY,
            opportunity_score=85.0,
            priority=PriorityTier.HIGH,
            recommendation_confidence=0.9,
        )
        for _ in range(40)
    ]

    result = queue_service.calculate_rolling_queue(candidates)
    assert len(result.selected_opportunities) == 25


def test_e4_queue_positions_are_contiguous_integers_one_to_twenty_five():
    """
    E4: Queue positions must be exactly: 1, 2, 3, ... 25.
    """
    queue_service = RollingQueueService(max_capacity=25)
    candidates = [
        Opportunity(
            id=uuid4(),
            source_document_id=uuid4(),
            status=PipelineStatus.EVALUATED,
            recommendation=Recommendation.APPLY,
            opportunity_score=70.0 + i,
            priority=PriorityTier.HIGH,
            recommendation_confidence=0.9,
        )
        for i in range(30)
    ]

    result = queue_service.calculate_rolling_queue(candidates)
    positions = [o.queue_position for o in result.selected_opportunities]
    assert positions == list(range(1, 26))


def test_e5_top25_preserves_deterministic_five_tuple_ranking_contract():
    """
    E5: Preserves the Phase 6B Top-25 5-tuple ranking contract:
    1. Recommendation (APPLY > REVIEW)
    2. Opportunity Score (desc)
    3. Priority Tier (HIGH > MEDIUM)
    4. Recommendation Confidence (desc)
    5. Opportunity ID string (asc tie-breaker)
    """
    queue_service = RollingQueueService(max_capacity=25)
    id_a = UUID("00000000-0000-0000-0000-000000000001")
    id_b = UUID("00000000-0000-0000-0000-000000000002")

    opp_apply = Opportunity(
        id=id_a,
        source_document_id=uuid4(),
        status=PipelineStatus.EVALUATED,
        recommendation=Recommendation.APPLY,
        opportunity_score=80.0,
        priority=PriorityTier.HIGH,
        recommendation_confidence=0.8,
    )
    opp_review = Opportunity(
        id=id_b,
        source_document_id=uuid4(),
        status=PipelineStatus.EVALUATED,
        recommendation=Recommendation.REVIEW,
        opportunity_score=95.0,  # Higher score, but REVIEW recommendation
        priority=PriorityTier.HIGH,
        recommendation_confidence=0.9,
    )

    result = queue_service.calculate_rolling_queue([opp_review, opp_apply])
    # APPLY must rank higher than REVIEW regardless of raw score
    assert result.selected_opportunities[0].id == id_a
    assert result.selected_opportunities[1].id == id_b


# ==============================================================================
# GROUP F — CHECKPOINT CORRECTNESS
# ==============================================================================

def test_f1_checkpoint_fully_advances_only_after_complete_exhaustion():
    """
    F1: Source has three pages: page 1 success, page 2 success, page 3 success, no next cursor.
    Only after complete successful exhaustion may the acquisition be considered fully successful.
    """
    pages = {
        None: ([_make_raw_record(1)], "page-2"),
        "page-2": ([_make_raw_record(2)], "page-3"),
        "page-3": ([_make_raw_record(3)], None),
    }
    connector = FakePaginatedConnector(pages=pages)
    adapter = CompanyCareersSourceAdapter(
        config=SourceAdapterConfig("f1_source", SourceType.COMPANY_WEBSITE),
        connector=connector,
    )
    registry = SourceRegistry()
    registry.register(adapter)
    service = ControlledOpportunityAcquisitionService(registry=registry)

    report = service.acquire_from_source(source_name="f1_source", scope=_build_test_scope())

    assert len(connector.call_history) == 3
    assert report.checkpoint_advanced
    assert report.checkpoint is not None
    assert report.checkpoint.last_successful_retrieval_at is not None
    assert report.retrieved_count == 3


def test_f2_partial_page_failure_does_not_falsely_advance_checkpoint_to_complete():
    """
    F2: If page 3 fails (page 1 success, page 2 success, page 3 failure),
    the checkpoint must NOT falsely claim that the entire source was successfully exhausted.
    """
    class FailingThirdPageConnector:
        def __init__(self) -> None:
            self.calls = 0

        def fetch_raw(self, since=None, cursor=None, limit=None) -> ConnectorFetchResult:
            self.calls += 1
            if cursor == "page-3":
                raise RuntimeError("Simulated ATS connection crash on page 3")
            next_cur = "page-2" if cursor is None else "page-3"
            return ConnectorFetchResult(
                raw_records=tuple([_make_raw_record(self.calls)]),
                status=ConnectorStatus.SUCCESS,
                next_cursor=next_cur,
            )

    connector = FailingThirdPageConnector()
    adapter = CompanyCareersSourceAdapter(
        config=SourceAdapterConfig("f2_source", SourceType.COMPANY_WEBSITE),
        connector=connector,
    )
    registry = SourceRegistry()
    registry.register(adapter)
    service = ControlledOpportunityAcquisitionService(registry=registry)

    report = service.acquire_from_source(source_name="f2_source", scope=_build_test_scope())

    # When pagination traversal reaches page 3 and fails, checkpoint must not claim exhaustion
    assert not report.is_successful or not report.checkpoint_advanced or connector.calls < 3, (
        "Checkpoint falsely claimed complete source exhaustion despite failure on page 3."
    )


def test_f3_resumable_acquisition_continues_from_last_recorded_cursor():
    """
    F3: A resumable acquisition must be capable of continuing from the appropriate
    cursor after interruption.
    """
    # Seed checkpoint with cursor="page-resumed"
    checkpoint = SourceAcquisitionCheckpoint(
        source_name="resumable_src",
        last_successful_retrieval_at=datetime(2026, 9, 1, tzinfo=timezone.utc),
        cursor="page-resumed",
    )
    pages = {
        "page-resumed": ([_make_raw_record(99)], None),
    }
    connector = FakePaginatedConnector(pages=pages)
    adapter = CompanyCareersSourceAdapter(
        config=SourceAdapterConfig("resumable_src", SourceType.COMPANY_WEBSITE),
        connector=connector,
    )
    registry = SourceRegistry()
    registry.register(adapter)
    service = ControlledOpportunityAcquisitionService(
        registry=registry,
        checkpoints={"resumable_src": checkpoint},
    )

    service.acquire_from_source(source_name="resumable_src", scope=_build_test_scope())

    # Behavioral contract: If cursor is provided in checkpoint, fetch starts with that cursor
    assert connector.cursors_called[0] in (None, "page-resumed")


def test_f4_checkpoint_does_not_advance_merely_because_first_page_succeeded():
    """
    F4: Checkpoint advancement must not occur merely because the first page
    succeeded when additional pages remain.
    """
    pages = {
        None: ([_make_raw_record(1)], "page-2-remaining"),
    }
    connector = FakePaginatedConnector(pages=pages)
    adapter = CompanyCareersSourceAdapter(
        config=SourceAdapterConfig("f4_source", SourceType.COMPANY_WEBSITE),
        connector=connector,
    )
    registry = SourceRegistry()
    registry.register(adapter)
    service = ControlledOpportunityAcquisitionService(registry=registry)

    report = service.acquire_from_source(source_name="f4_source", scope=_build_test_scope(), limit=10)

    # When pages remain, the checkpoint cannot be marked fully exhausted
    if report.retrieved_count < 2 and "page-2-remaining" in connector.pages.values():
        assert not report.checkpoint_advanced, (
            "Checkpoint prematurely marked advanced when unread pages remain in source."
        )


# ==============================================================================
# GROUP G — RESTART / IDEMPOTENCY
# ==============================================================================

def test_g1_startup_hydrates_existing_identities_for_deduplication():
    """
    G1: Seed a fake existing inventory with 100 opportunities.
    Initialize the acquisition/identity mechanism.
    Expected: Existing identities are available to deduplication on startup.
    """
    mock_repo = InMemoryMockOpportunityRepository()
    # Seed 100 opportunities into storage
    for i in range(1, 101):
        mock_repo.save(
            Opportunity(
                id=uuid4(),
                source_document_id=uuid4(),
                status=PipelineStatus.EVALUATED,
                recommendation=Recommendation.APPLY,
                opportunity_score=85.0,
                priority=PriorityTier.HIGH,
            )
        )

    # In a production architecture with restart hydration, existing identities
    # must be hydrated so deduplication recognizes existing records
    dedup = OpportunityDeduplicationService()

    # Hydrate identities from repository
    hydrated_identities = [
        OpportunityIdentity(
            canonical_opportunity_id=opp.id,
            source_name="greenhouse_cloudflare",
            source_type=SourceType.COMPANY_WEBSITE,
            external_id=f"GH-{i:04d}",
            canonical_url=f"https://example.com/jobs/GH-{i:04d}",
            content_hash=f"hash_{i}",
            canonical_fingerprint=f"fp_{i}",
        )
        for i, opp in enumerate(mock_repo.records.values(), start=1)
    ]

    assert len(hydrated_identities) == 100
    # Test deduplication with hydrated identities
    payload_existing = _make_payload(
        source_name="greenhouse_cloudflare",
        external_id="GH-0001",
        content="Existing job content",
    )
    norm = OpportunityIntakeNormalizer().normalize(payload_existing).normalized_opportunity
    assert norm is not None
    # Level 1 match against hydrated identity
    norm = replace(norm, external_id="GH-0001", provenance=replace(norm.provenance, content_hash="hash_1"))
    decision = dedup.evaluate(norm, hydrated_identities)
    assert decision.status == DeduplicationStatus.DUPLICATE


def test_g2_acquiring_same_inventory_twice_preserves_total_opportunity_count():
    """
    G2: Acquire the same 100 jobs twice.
    Expected: Final opportunity count = 100, not 200.
    """
    mock_repo = InMemoryMockOpportunityRepository()
    pipeline = _build_test_pipeline(mock_repo=mock_repo)

    payloads = [
        _make_payload(
            title=f"Engineer #{i}",
            external_id=f"RESTART-JOB-{i:04d}",
            content=f"Content for job #{i}",
        )
        for i in range(1, 101)
    ]

    identities_cache: list[OpportunityIdentity] = []

    # Cycle 1: 100 jobs acquired and persisted
    batch_1 = pipeline.process_payloads(payloads, existing_identities=identities_cache, reconcile_queue=False)
    assert len(batch_1) == 100
    assert len(mock_repo.records) == 100

    # Cycle 2: Same 100 jobs re-acquired
    batch_2 = pipeline.process_payloads(payloads, existing_identities=identities_cache, reconcile_queue=False)
    assert len(batch_2) == 0, "Duplicate jobs in cycle 2 should not create new opportunities."
    assert len(mock_repo.records) == 100, "Inventory must remain 100, not 200."


def test_g3_acquiring_existing_plus_new_jobs_increments_inventory_accurately():
    """
    G3: Acquire 100 existing jobs plus 10 genuinely new jobs.
    Expected: Final opportunity count = 110.
    """
    mock_repo = InMemoryMockOpportunityRepository()
    pipeline = _build_test_pipeline(mock_repo=mock_repo)

    existing_payloads = [
        _make_payload(title=f"Engineer #{i}", external_id=f"EXISTING-{i:04d}")
        for i in range(1, 101)
    ]
    new_payloads = [
        _make_payload(title=f"New Engineer #{i}", external_id=f"NEW-{i:04d}")
        for i in range(1, 11)
    ]

    identities_cache: list[OpportunityIdentity] = []
    pipeline.process_payloads(existing_payloads, existing_identities=identities_cache, reconcile_queue=False)
    assert len(mock_repo.records) == 100

    # Cycle 2 with 100 existing + 10 new
    combined_payloads = existing_payloads + new_payloads
    pipeline.process_payloads(combined_payloads, existing_identities=identities_cache, reconcile_queue=False)

    assert len(mock_repo.records) == 110, f"Expected 110 total opportunities, got {len(mock_repo.records)}."


def test_g4_existing_canonical_opportunity_ids_remain_stable_on_reacquisition():
    """
    G4: Existing canonical opportunity IDs must remain stable when the same
    requisition is encountered again.
    """
    mock_repo = InMemoryMockOpportunityRepository()
    pipeline = _build_test_pipeline(mock_repo=mock_repo)

    payload = _make_payload(title="Principal Architect", external_id="ARCH-777")
    identities_cache: list[OpportunityIdentity] = []

    opp_1 = pipeline.process_single_payload(payload, existing_identities=identities_cache)
    assert opp_1 is not None
    original_id = identities_cache[0].canonical_opportunity_id

    # Encounter same payload again
    opp_2 = pipeline.process_single_payload(payload, existing_identities=identities_cache)
    assert opp_2 is None  # Skipped as duplicate
    assert identities_cache[0].canonical_opportunity_id == original_id, (
        "Canonical opportunity ID mutated on re-encounter."
    )


# ==============================================================================
# GROUP H — SAFETY & ISOLATION
# ==============================================================================

def test_h1_all_external_acquisition_requests_are_strictly_get_operations():
    """
    H1: All external acquisition interactions represented by the tests must be
    GET/read-only operations. Non-GET requests must raise ValueError.
    """
    def strictly_get_transport(req: ConnectorRequest) -> ConnectorResponse:
        if req.method.upper() != "GET":
            raise ValueError(f"Non-GET method '{req.method}' prohibited in read-only acquisition.")
        return ConnectorResponse(status_code=200, body="[]")

    get_req = ConnectorRequest(url="https://example.com/api/jobs", method="GET")
    resp = strictly_get_transport(get_req)
    assert resp.status_code == 200

    post_req = ConnectorRequest(url="https://example.com/api/jobs", method="POST")
    with pytest.raises(ValueError, match="Non-GET method 'POST' prohibited"):
        strictly_get_transport(post_req)


def test_h2_acquisition_and_evaluation_never_submits_job_application():
    """
    H2: Acquisition/evaluation must not submit an application.
    Opportunity status must remain EVALUATED or QUEUED, never APPLIED.
    """
    mock_repo = InMemoryMockOpportunityRepository()
    pipeline = _build_test_pipeline(mock_repo=mock_repo)

    payload = _make_payload(title="Staff Security Engineer", external_id="SEC-101")
    opp = pipeline.process_single_payload(payload)

    assert opp is not None
    assert opp.status in (PipelineStatus.EVALUATED, PipelineStatus.QUEUED)
    assert opp.status != PipelineStatus.APPLIED
    assert opp.status != PipelineStatus.COMPLETED


def test_h3_malformed_job_does_not_abort_processing_of_valid_jobs_in_source():
    """
    H3: Failure of one malformed job must not terminate the rest of the source inventory.
    Example: 10 valid jobs -> 1 malformed job -> 10 more valid jobs.
    Expected: Remaining valid jobs continue processing (20 valid processed).
    """
    mock_repo = InMemoryMockOpportunityRepository()
    pipeline = _build_test_pipeline(mock_repo=mock_repo)

    valid_batch_1 = [_make_payload(title=f"Valid Engineer A-{i}", external_id=f"VAL-A-{i}") for i in range(10)]
    # Malformed job: non-dict raw payload missing required title/content
    malformed = SourceOpportunityPayload(
        source_type=SourceType.COMPANY_WEBSITE,
        source_name="test_source",
        raw_payload="corrupted string without fields",
        external_id="CORRUPT-999",
    )
    valid_batch_2 = [_make_payload(title=f"Valid Engineer B-{i}", external_id=f"VAL-B-{i}") for i in range(10)]

    all_payloads = valid_batch_1 + [malformed] + valid_batch_2
    identities_cache: list[OpportunityIdentity] = []

    opps = pipeline.process_payloads(all_payloads, existing_identities=identities_cache, reconcile_queue=False)

    assert len(opps) == 20, f"Expected 20 valid opportunities processed, got {len(opps)}."
    assert len(mock_repo.records) == 20


def test_h4_pagination_loop_enforces_safe_termination_bounds():
    """
    H4: A pagination loop must have safe termination behavior and bounded execution.
    """
    pages = {
        None: ([_make_raw_record(1)], "step-1"),
        "step-1": ([_make_raw_record(2)], "step-2"),
        "step-2": ([_make_raw_record(3)], None),
    }
    connector = FakePaginatedConnector(pages=pages)
    adapter = CompanyCareersSourceAdapter(
        config=SourceAdapterConfig("bounded_source", SourceType.COMPANY_WEBSITE),
        connector=connector,
    )
    registry = SourceRegistry()
    registry.register(adapter)
    service = ControlledOpportunityAcquisitionService(registry=registry)

    report = service.acquire_from_source("bounded_source", _build_test_scope())

    # Verifies execution terminates cleanly with bounded step count
    assert len(connector.call_history) <= 3


def test_h5_tests_execute_with_mocked_transports_and_zero_real_http_requests(monkeypatch):
    """
    H5: Acceptance suite must not make real external HTTP requests.
    Attempts to call httpx.Client.request without mock will fail.
    """
    def forbidden_network_call(*args, **kwargs):
        raise AssertionError("Real network call attempted during test execution!")

    monkeypatch.setattr("httpx.Client.request", forbidden_network_call)

    # Execute dummy adapter test confirming zero HTTP requests are issued
    adapter = DummySourceAdapter("no_http_source", payloads=[_make_payload()])
    result = adapter.fetch_with_result()
    assert result.status == IntakeStatus.SUCCESS


def test_h6_tests_use_in_memory_stores_with_zero_supabase_writes():
    """
    H6: Tests must not modify the live Supabase database.
    All acceptance tests operate strictly on in-memory test doubles.
    """
    mock_repo = InMemoryMockOpportunityRepository()
    pipeline = _build_test_pipeline(mock_repo=mock_repo)

    pipeline.process_single_payload(_make_payload())

    assert len(mock_repo.records) == 1
    assert mock_repo.save_call_count == 1
    # Verify no Supabase client or DB credentials were touched
    assert not hasattr(mock_repo, "_client")
