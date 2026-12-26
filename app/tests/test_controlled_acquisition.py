from datetime import datetime, timezone
from uuid import uuid4

import pytest

from app.domain.application_scope import (
    ApplicationScope,
    LocationType,
    PriorityStrategy,
    WorkArrangement,
)
from app.domain.opportunity_intake import IntakeStatus
from app.domain.raw_document import SourceType
from app.domain.source_adapter import SourceAdapterConfig
from app.domain.source_registry import AdapterStatus, SourceAcquisitionCheckpoint
from app.services.controlled_opportunity_acquisition import (
    ControlledOpportunityAcquisitionService,
)
from app.services.opportunity_intake_coordinator import OpportunityIntakeCoordinator
from app.services.source_adapters.company_careers import CompanyCareersSourceAdapter
from app.services.source_adapters.structured_api import StructuredApiSourceAdapter
from app.services.source_registry import SourceRegistry


@pytest.fixture
def default_scope():
    return ApplicationScope(
        accepted_arrangements=frozenset({WorkArrangement.CONTRACT, WorkArrangement.PERMANENT}),
        accepted_locations=frozenset({LocationType.REMOTE}),
        daily_opportunity_target=5,
        priority_strategy=PriorityStrategy.BALANCED,
    )


@pytest.fixture
def acquisition_setup():
    registry = SourceRegistry()
    coordinator = OpportunityIntakeCoordinator()
    service = ControlledOpportunityAcquisitionService(
        registry=registry,
        coordinator=coordinator,
    )
    return registry, coordinator, service


def test_acquire_from_unknown_source_fails_safely(acquisition_setup, default_scope):
    _, _, service = acquisition_setup

    report = service.acquire_from_source("non_existent_source", default_scope)

    assert report.source_name == "non_existent_source"
    assert report.status == AdapterStatus.UNAVAILABLE
    assert len(report.errors) > 0
    assert not report.checkpoint_advanced


def test_acquire_from_disabled_source_skipped(acquisition_setup, default_scope):
    registry, _, service = acquisition_setup

    adapter = CompanyCareersSourceAdapter(
        config=SourceAdapterConfig(
            source_name="greenhouse_disabled",
            source_type=SourceType.COMPANY_WEBSITE,
            enabled=False,
        )
    )
    registry.register(adapter)

    report = service.acquire_from_source("greenhouse_disabled", default_scope)

    assert report.source_name == "greenhouse_disabled"
    assert report.status == AdapterStatus.DISABLED
    assert len(report.warnings) > 0
    assert not report.checkpoint_advanced


def test_single_source_acquisition_and_checkpoint_advancement(acquisition_setup, default_scope):
    registry, _, service = acquisition_setup

    records = [
        {
            "title": "Senior Distributed Systems Engineer",
            "company": "Stripe",
            "location": "Remote",
            "employment_type": "Permanent",
            "content": "Job Title: Senior Distributed Systems Engineer\nCompany: Stripe\nLocation: Remote\nEmployment Type: Permanent\nPython, Distributed Systems",
            "id": "st-101",
        }
    ]

    adapter = StructuredApiSourceAdapter(
        config=SourceAdapterConfig(
            source_name="stripe_api",
            source_type=SourceType.COMPANY_WEBSITE,
        ),
        api_provider=records,
    )
    registry.register(adapter)

    # 1st Run: No prior checkpoint -> since=None
    assert service.get_checkpoint("stripe_api") is None

    report1 = service.acquire_from_source("stripe_api", default_scope)

    assert report1.status == AdapterStatus.HEALTHY
    assert report1.attempted_count == 1
    assert report1.retrieved_count == 1
    assert report1.checkpoint_advanced
    assert report1.checkpoint is not None
    assert report1.checkpoint.last_successful_retrieval_at is not None

    cp1 = service.get_checkpoint("stripe_api")
    assert cp1 is not None
    assert cp1.last_successful_retrieval_at is not None


def test_failed_acquisition_does_not_advance_successful_checkpoint(acquisition_setup, default_scope):
    registry, _, service = acquisition_setup

    # Failing provider that raises an exception
    def failing_provider():
        raise RuntimeError("External network connection timeout.")

    adapter = CompanyCareersSourceAdapter(
        config=SourceAdapterConfig(
            source_name="failing_careers",
            source_type=SourceType.COMPANY_WEBSITE,
        ),
        records_provider=failing_provider,
    )
    registry.register(adapter)

    # Pre-seed existing checkpoint
    initial_time = datetime(2026, 8, 1, 12, 0, 0, tzinfo=timezone.utc)
    service._checkpoints["failing_careers"] = SourceAcquisitionCheckpoint(
        source_name="failing_careers",
        last_successful_retrieval_at=initial_time,
        last_attempted_retrieval_at=initial_time,
    )

    report = service.acquire_from_source("failing_careers", default_scope)

    assert report.status == AdapterStatus.UNAVAILABLE
    assert not report.checkpoint_advanced
    assert len(report.errors) > 0

    # Successful retrieval timestamp MUST NOT be advanced!
    updated_cp = service.get_checkpoint("failing_careers")
    assert updated_cp.last_successful_retrieval_at == initial_time
    assert updated_cp.last_attempted_retrieval_at > initial_time


def test_multi_source_acquisition_with_failure_isolation(acquisition_setup, default_scope):
    registry, _, service = acquisition_setup

    # Source 1: Valid
    adapter_openai = StructuredApiSourceAdapter(
        config=SourceAdapterConfig(
            source_name="openai_api",
            source_type=SourceType.COMPANY_WEBSITE,
        ),
        api_provider=[
            {
                "title": "AI Research Engineer",
                "company": "OpenAI",
                "content": "Job Title: AI Research Engineer\nCompany: OpenAI\nLocation: Remote\nEmployment Type: Permanent\nPython, PyTorch",
                "id": "oa-1",
            }
        ],
    )

    # Source 2: Failing
    def broken_provider():
        raise ConnectionRefusedError("Career portal service unavailable.")

    adapter_broken = CompanyCareersSourceAdapter(
        config=SourceAdapterConfig(
            source_name="broken_source",
            source_type=SourceType.COMPANY_WEBSITE,
        ),
        records_provider=broken_provider,
    )

    # Source 3: Valid
    adapter_stripe = StructuredApiSourceAdapter(
        config=SourceAdapterConfig(
            source_name="stripe_api",
            source_type=SourceType.COMPANY_WEBSITE,
        ),
        api_provider=[
            {
                "title": "Backend SRE",
                "company": "Stripe",
                "content": "Job Title: Backend SRE\nCompany: Stripe\nLocation: Remote\nEmployment Type: Permanent\nPython, Linux",
                "id": "st-2",
            }
        ],
    )

    registry.register(adapter_openai)
    registry.register(adapter_broken)
    registry.register(adapter_stripe)

    summary = service.acquire_all_enabled(default_scope)

    assert summary.total_sources_attempted == 3
    assert summary.successful_sources == 2
    assert summary.failed_sources == 1
    assert summary.total_records_retrieved == 2

    # Verify individual statuses
    rep_map = {r.source_name: r for r in summary.reports}
    assert rep_map["openai_api"].status == AdapterStatus.HEALTHY
    assert rep_map["broken_source"].status == AdapterStatus.UNAVAILABLE
    assert rep_map["stripe_api"].status == AdapterStatus.HEALTHY


def test_degraded_health_recorded_for_partial_batch(acquisition_setup, default_scope):
    registry, _, service = acquisition_setup

    # Batch with 1 valid and 1 invalid item -> DEGRADED
    records = [
        {
            "title": "Data Engineer",
            "company": "Snowflake",
            "content": "Job Title: Data Engineer\nCompany: Snowflake\nLocation: Remote\nEmployment Type: Permanent\nPython, SQL",
            "id": "sf-1",
        },
        "",  # Invalid raw item
    ]

    adapter = StructuredApiSourceAdapter(
        config=SourceAdapterConfig(
            source_name="snowflake_api",
            source_type=SourceType.COMPANY_WEBSITE,
        ),
        api_provider=records,
    )
    registry.register(adapter)

    report = service.acquire_from_source("snowflake_api", default_scope)

    assert report.status == AdapterStatus.DEGRADED
    assert report.checkpoint_advanced
    assert report.attempted_count == 2
    assert report.retrieved_count == 1
    assert len(report.errors) > 0


def test_checkpoint_isolation_between_sources(acquisition_setup, default_scope):
    _, _, service = acquisition_setup

    time_a = datetime(2026, 8, 1, 10, 0, 0, tzinfo=timezone.utc)
    time_b = datetime(2026, 8, 2, 10, 0, 0, tzinfo=timezone.utc)

    service._checkpoints["source_a"] = SourceAcquisitionCheckpoint(
        source_name="source_a",
        last_successful_retrieval_at=time_a,
        cursor="cursor_a_123",
    )
    service._checkpoints["source_b"] = SourceAcquisitionCheckpoint(
        source_name="source_b",
        last_successful_retrieval_at=time_b,
        cursor="cursor_b_456",
    )

    cp_a = service.get_checkpoint("source_a")
    cp_b = service.get_checkpoint("source_b")

    assert cp_a.last_successful_retrieval_at == time_a
    assert cp_a.cursor == "cursor_a_123"
    assert cp_b.last_successful_retrieval_at == time_b
    assert cp_b.cursor == "cursor_b_456"


def test_acquisition_service_contains_no_decision_logic(acquisition_setup):
    _, _, service = acquisition_setup
    forbidden_methods = [
        "score",
        "recommend",
        "evaluate_scope",
        "deduplicate",
        "normalize_url",
        "compute_fingerprint",
        "calculate_historical_rate",
        "prioritize",
        "select_daily_queue",
    ]
    for method in forbidden_methods:
        assert not hasattr(service, method), f"AcquisitionService contains forbidden intelligence method: {method}"
