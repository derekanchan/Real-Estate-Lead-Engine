from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from app.domain.application_scope import (
    ApplicationScope,
    CompensationConstraint,
    LocationType,
    PriorityStrategy,
    WorkArrangement,
)
from app.domain.opportunity_recommendation import Recommendation
from app.domain.opportunity_score import PriorityTier
from app.domain.raw_document import SourceType
from app.domain.source_registry import AdapterStatus
from app.infrastructure.connectors.base import ConnectorRequest, ConnectorResponse
from app.infrastructure.connectors.http_transport import HttpTransport
from app.infrastructure.scheduling.scheduler import AcquisitionScheduler, LeaseManager
from app.services.adaptive_opportunity_prioritizer import AdaptiveOpportunityPrioritizer
from app.services.application_scope_evaluator import (
    DeterministicApplicationScopeEvaluator,
    EvaluationStatus,
)
from app.services.controlled_opportunity_acquisition import (
    ControlledOpportunityAcquisitionService,
)
from app.services.job_evidence_extractor import JobEvidenceExtractor
from app.services.opportunity_intake_coordinator import OpportunityIntakeCoordinator
from app.services.opportunity_pipeline import (
    EvaluatedOpportunity,
    OpportunityPipelineService,
)
from app.services.opportunity_recommendation import OpportunityRecommendationService
from app.services.opportunity_scoring import OpportunityScoringService
from app.services.source_provisioning import (
    SourceAdapterFactory,
    SourceProvisioningConfig,
    SourceProvisioningService,
)
from app.services.source_registry import SourceRegistry


def _build_test_scope() -> ApplicationScope:
    return ApplicationScope(
        accepted_arrangements=frozenset({WorkArrangement.CONTRACT, WorkArrangement.PERMANENT}),
        accepted_locations=frozenset({LocationType.REMOTE, LocationType.HYBRID}),
        daily_opportunity_target=5,
        priority_strategy=PriorityStrategy.BALANCED,
    )


def test_complete_multi_source_autonomous_acquisition_lifecycle() -> None:
    """
    Comprehensive deterministic end-to-end integration test validating the entire
    autonomous acquisition pipeline across 5 heterogeneous connector sources:
    Declarative Provisioning -> SourceRegistry -> AcquisitionScheduler -> LeaseManager ->
    Controlled Acquisition -> Concrete Connector -> HttpTransport -> Normalizer ->
    Deduplication -> Evidence Extraction -> Scope Evaluation -> Scoring ->
    Adaptive Prioritization -> Daily Opportunity Queue.
    """

    # 1. Setup multi-source mock transport handler
    def mock_router(req: ConnectorRequest) -> ConnectorResponse:
        url = req.url
        now_iso = datetime.now(timezone.utc).isoformat()

        if "boards-api.greenhouse.io" in url:
            data = {
                "jobs": [
                    {
                        "id": 1001,
                        "title": "Staff Backend Engineer",
                        "company": "ScaleAI",
                        "location": {"name": "Remote"},
                        "departments": [{"name": "Platform"}],
                        "absolute_url": "https://boards.greenhouse.io/scaleai/jobs/1001",
                        "content": "Staff Backend Engineer position. Permanent remote role with Python, FastAPI, Docker, and Supabase.",
                        "updated_at": now_iso,
                    }
                ]
            }
            return ConnectorResponse(status_code=200, body=json.dumps(data), raw_data=data)

        elif "api.lever.co" in url:
            data = [
                {
                    "id": "lever_2002",
                    "text": "Senior Distributed Systems Engineer",
                    "company": "Stripe",
                    "hostedUrl": "https://jobs.lever.co/stripe/lever_2002",
                    "descriptionPlain": "Senior Distributed Systems Engineer. Contract remote opportunity building payment ledgers.",
                    "categories": {
                        "location": "Remote",
                        "department": "Infrastructure",
                        "commitment": "Contract",
                    },
                    "createdAt": 1750000000000,
                }
            ]
            return ConnectorResponse(status_code=200, body=json.dumps(data), raw_data=data)

        elif "api.ashbyhq.com" in url:
            data = {
                "jobs": [
                    {
                        "id": "ashby_3003",
                        "title": "Lead AI Solutions Architect",
                        "company": "Anthropic",
                        "locationName": "Remote",
                        "departmentName": "Applied AI",
                        "employmentType": "FullTime",
                        "jobUrl": "https://jobs.ashbyhq.com/anthropic/ashby_3003",
                        "descriptionPlain": "Lead AI Solutions Architect. Architecting LLM eval harnesses and agentic pipelines.",
                        "isRemote": True,
                        "publishedAt": now_iso,
                    }
                ]
            }
            return ConnectorResponse(status_code=200, body=json.dumps(data), raw_data=data)

        elif "techjobs.org/rss" in url:
            xml_data = """<?xml version="1.0" encoding="UTF-8"?>
            <rss version="2.0">
              <channel>
                <title>Tech Jobs Stream</title>
                <item>
                  <title>Principal Data Platform Engineer</title>
                  <company>TechJobs</company>
                  <link>https://techjobs.org/jobs/4004</link>
                  <guid>rss_4004</guid>
                  <pubDate>Mon, 18 Aug 2026 12:00:00 GMT</pubDate>
                  <description>Principal Data Platform Engineer. Remote permanent role in big data streaming.</description>
                </item>
              </channel>
            </rss>
            """
            return ConnectorResponse(
                status_code=200,
                body=xml_data,
                headers=(("content-type", "application/rss+xml"),),
            )

        elif "api.customboard.io" in url:
            data = {
                "status": "success",
                "data": {
                    "items": [
                        {
                            "id": "api_5005",
                            "title": "Senior Infrastructure Security Engineer",
                            "company": "CloudSec",
                            "url": "https://api.customboard.io/jobs/5005",
                            "content": "Senior Infrastructure Security Engineer. Remote hybrid role managing cloud security posture.",
                        }
                    ]
                },
            }
            return ConnectorResponse(status_code=200, body=json.dumps(data), raw_data=data)

        return ConnectorResponse(status_code=404, body="Not Found")

    transport = HttpTransport(request_handler=mock_router, allow_local_urls=True)

    # 2. Declarative Provisioning of all 5 heterogenous sources
    registry = SourceRegistry()
    provisioning_service = SourceProvisioningService(registry=registry, default_transport=transport)

    configs = [
        SourceProvisioningConfig(
            source_name="greenhouse_scale",
            source_type=SourceType.COMPANY_WEBSITE,
            connector_type="greenhouse",
            endpoint="scaleai",
        ),
        SourceProvisioningConfig(
            source_name="lever_stripe",
            source_type=SourceType.COMPANY_WEBSITE,
            connector_type="lever",
            endpoint="stripe",
        ),
        SourceProvisioningConfig(
            source_name="ashby_anthropic",
            source_type=SourceType.COMPANY_WEBSITE,
            connector_type="ashby",
            endpoint="anthropic",
        ),
        SourceProvisioningConfig(
            source_name="rss_techjobs",
            source_type=SourceType.COMPANY_WEBSITE,
            connector_type="rss",
            endpoint="https://techjobs.org/rss",
        ),
        SourceProvisioningConfig(
            source_name="structured_custom",
            source_type=SourceType.COMPANY_WEBSITE,
            connector_type="structured_api",
            endpoint="https://api.customboard.io/v1/jobs",
            items_path="data.items",
        ),
    ]

    registrations = provisioning_service.provision_sources(configs)
    assert len(registrations) == 5
    assert len(registry.list_enabled()) == 5

    # 3. Scheduled Autonomous Acquisition with Lease Locking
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

    scope = _build_test_scope()
    scheduled_result = scheduler.run_scheduled_cycle(scope=scope)

    # Verify all 5 sources executed successfully
    assert scheduled_result.total_executed == 5
    assert len(scheduled_result.executed_sources) == 5
    assert len(scheduled_result.skipped_sources) == 0

    summary = scheduled_result.summary
    assert summary.total_sources_attempted == 5
    assert summary.total_records_retrieved == 5
    assert summary.successful_sources == 5

    # Verify lease locking safely released after execution
    for cfg in configs:
        assert not lease_manager.is_locked(cfg.source_name)

    # 4. Verify Downstream Intelligence Pipeline Generation
    # OpportunityIntakeCoordinator automatically runs deduplication, evidence extraction,
    # evaluation, scoring, and queue selection.
    for report in summary.reports:
        assert report.status == AdapterStatus.HEALTHY
        assert report.checkpoint_advanced is True
        assert report.intake_batch_summary.total_received == 1

        res = report.intake_batch_summary.results[0]
        assert res.deduplication_status.value == "new"
        assert res.queue_eligible is True
    # 5. Verify Checkpoint Preservation on Second Acquisition Run
    second_scheduled_result = scheduler.run_scheduled_cycle(scope=scope)
    assert second_scheduled_result.total_executed == 5
    assert len(second_scheduled_result.executed_sources) == 5
    for report in second_scheduled_result.summary.reports:
        assert report.status == AdapterStatus.HEALTHY
        assert report.checkpoint_advanced is True
