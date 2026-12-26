from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from app.domain.application_scope import (
    ApplicationScope,
    LocationType,
    PriorityStrategy,
    WorkArrangement,
)
from app.domain.raw_document import SourceType
from app.domain.source_adapter import SourceAdapterConfig
from app.domain.source_registry import AdapterStatus
from app.infrastructure.connectors.base import ConnectorRequest, ConnectorResponse
from app.infrastructure.connectors.greenhouse import GreenhouseConnector
from app.infrastructure.connectors.http_transport import HttpTransport
from app.infrastructure.scheduling.scheduler import AcquisitionScheduler, LeaseManager
from app.services.controlled_opportunity_acquisition import (
    ControlledOpportunityAcquisitionService,
)
from app.services.opportunity_intake_coordinator import OpportunityIntakeCoordinator
from app.services.source_adapters.company_careers import CompanyCareersSourceAdapter
from app.services.source_health_service import SourceHealthService
from app.services.source_reconciliation_service import SourceReconciliationService
from app.services.source_registry import SourceRegistry


def _build_test_scope() -> ApplicationScope:
    return ApplicationScope(
        accepted_arrangements=frozenset({WorkArrangement.CONTRACT, WorkArrangement.PERMANENT}),
        accepted_locations=frozenset({LocationType.REMOTE}),
        daily_opportunity_target=5,
        priority_strategy=PriorityStrategy.BALANCED,
    )


def test_end_to_end_fault_tolerance_and_automatic_recovery_lifecycle() -> None:
    """
    Validates complete autonomous self-healing acquisition lifecycle:
    Normal Acquisition -> Outage & Failure -> Degradation to UNAVAILABLE ->
    Scheduler Skipping -> Reconciliation Failure -> Remote Recovery ->
    Reconciliation Auto-Recovery to HEALTHY -> Acquisition Resumption & Checkpoint Advancement.
    """
    remote_status = 200
    job_id = 1001

    def dynamic_router(req: ConnectorRequest) -> ConnectorResponse:
        now_iso = datetime.now(timezone.utc).isoformat()
        if remote_status == 200:
            data = {
                "jobs": [
                    {
                        "id": job_id,
                        "title": "Principal Distributed Systems Engineer",
                        "company": "ResilientAI",
                        "location": {"name": "Remote"},
                        "departments": [{"name": "Infrastructure"}],
                        "absolute_url": f"https://boards.greenhouse.io/resilient/jobs/{job_id}",
                        "content": "Principal Distributed Systems Engineer. Permanent remote role building fault-tolerant storage engines.",
                        "updated_at": now_iso,
                    }
                ]
            }
            return ConnectorResponse(status_code=200, body=json.dumps(data), raw_data=data)
        elif remote_status == 503:
            return ConnectorResponse(status_code=503, body="Service Unavailable: Upstream Outage")
        return ConnectorResponse(status_code=500, body="Internal Server Error")

    transport = HttpTransport(request_handler=dynamic_router, allow_local_urls=True)
    connector = GreenhouseConnector(board_token="resilient", transport=transport)
    adapter = CompanyCareersSourceAdapter(
        config=SourceAdapterConfig(
            source_name="resilient_greenhouse",
            source_type=SourceType.COMPANY_WEBSITE,
        ),
        connector=connector,
    )

    registry = SourceRegistry()
    registry.register(adapter)
    assert registry.get_registration("resilient_greenhouse").status == AdapterStatus.ENABLED

    lease_manager = LeaseManager(default_ttl_seconds=300.0)
    intake_coordinator = OpportunityIntakeCoordinator()
    acquisition_service = ControlledOpportunityAcquisitionService(
        registry=registry,
        coordinator=intake_coordinator,
    )
    scheduler = AcquisitionScheduler(
        acquisition_service=acquisition_service,
        registry=registry,
        lease_manager=lease_manager,
    )
    health_service = SourceHealthService(
        registry=registry,
        degraded_failure_threshold=1,
        unavailable_failure_threshold=2,
    )
    reconciliation_service = SourceReconciliationService(
        registry=registry,
        health_service=health_service,
    )
    scope = _build_test_scope()

    # =========================================================================
    # CYCLE 1: Normal Initial Acquisition (HEALTHY)
    # =========================================================================
    res1 = scheduler.run_scheduled_cycle(scope=scope)
    assert res1.total_executed == 1
    assert res1.total_skipped == 0
    report1 = res1.summary.reports[0]
    assert report1.status == AdapterStatus.HEALTHY
    assert report1.retrieved_count == 1
    assert report1.checkpoint_advanced is True
    first_checkpoint = acquisition_service.get_checkpoint("resilient_greenhouse")
    assert first_checkpoint is not None
    assert first_checkpoint.records_retrieved_last_run == 1
    assert not lease_manager.is_locked("resilient_greenhouse")

    # =========================================================================
    # CYCLE 2: Outage Starts — Repeated Failures Degrade to UNAVAILABLE
    # =========================================================================
    remote_status = 503

    # Health check 1 -> DEGRADED
    h1 = health_service.check_source_health("resilient_greenhouse")
    assert h1.is_success is False
    assert h1.status == AdapterStatus.DEGRADED

    # Health check 2 -> UNAVAILABLE
    h2 = health_service.check_source_health("resilient_greenhouse")
    assert h2.is_success is False
    assert h2.status == AdapterStatus.UNAVAILABLE
    assert registry.get_registration("resilient_greenhouse").status == AdapterStatus.UNAVAILABLE

    # =========================================================================
    # CYCLE 3: Routine Scheduler Bypasses UNAVAILABLE Source
    # =========================================================================
    res_skipped = scheduler.run_scheduled_cycle(scope=scope, skip_unhealthy=True)
    assert res_skipped.total_executed == 0
    assert res_skipped.total_skipped == 1
    assert "UNAVAILABLE" in res_skipped.skipped_sources[0][1]
    # Verify no lease lock was held and checkpoint was preserved untouched
    assert not lease_manager.is_locked("resilient_greenhouse")
    assert acquisition_service.get_checkpoint("resilient_greenhouse") == first_checkpoint

    # =========================================================================
    # CYCLE 4: Reconciliation Probes While Outage Continues
    # =========================================================================
    rec_during_outage = reconciliation_service.reconcile_source("resilient_greenhouse")
    assert rec_during_outage.is_recovered is False
    assert rec_during_outage.new_status == AdapterStatus.UNAVAILABLE
    assert registry.get_registration("resilient_greenhouse").status == AdapterStatus.UNAVAILABLE

    # =========================================================================
    # CYCLE 5: Remote Endpoint Restores -> Reconciliation Auto-Recovers to HEALTHY
    # =========================================================================
    remote_status = 200
    rec_recovered = reconciliation_service.reconcile_source("resilient_greenhouse")
    assert rec_recovered.is_recovered is True
    assert rec_recovered.new_status == AdapterStatus.HEALTHY
    assert registry.get_registration("resilient_greenhouse").status == AdapterStatus.HEALTHY

    # =========================================================================
    # CYCLE 6: Routine Scheduler Resumes Acquisition & Checkpoint Advances
    # =========================================================================
    job_id = 1002  # New opportunity after recovery
    res_resumed = scheduler.run_scheduled_cycle(scope=scope, skip_unhealthy=True)
    assert res_resumed.total_executed == 1
    assert res_resumed.total_skipped == 0
    report_resumed = res_resumed.summary.reports[0]
    assert report_resumed.status == AdapterStatus.HEALTHY
    assert report_resumed.retrieved_count == 1
    assert report_resumed.checkpoint_advanced is True

    final_checkpoint = acquisition_service.get_checkpoint("resilient_greenhouse")
    assert final_checkpoint is not None
    assert final_checkpoint.last_successful_retrieval_at is not None
    assert not lease_manager.is_locked("resilient_greenhouse")
