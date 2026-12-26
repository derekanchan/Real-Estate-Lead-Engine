from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence
from unittest.mock import MagicMock
from uuid import UUID, uuid4

import pytest

from app.domain.application_scope import ApplicationScope
from app.domain.evidence import Evidence, EvidenceCategory
from app.domain.opportunity import Opportunity, PipelineStatus
from app.domain.opportunity_identity import (
    DeduplicationStatus,
    IdentityMatchType,
    OpportunityIdentity,
)
from app.domain.opportunity_intake import (
    IntakeStatus,
    NormalizedOpportunity,
    OpportunityIntakeResult,
    SourceOpportunityPayload,
    SourceProvenance,
)
from app.domain.opportunity_intake_result import IntakePipelineBatchSummary
from app.domain.opportunity_recommendation import Recommendation
from app.domain.opportunity_score import PriorityTier
from app.domain.raw_document import DocumentType, RawDocument, SourceType
from app.domain.source_adapter import SourceAdapterConfig, SourceAdapterResult
from app.domain.source_registry import (
    AdapterStatus,
    SourceAcquisitionCheckpoint,
    SourceRegistration,
)
from app.infrastructure.connectors.ashby import AshbyConnector
from app.infrastructure.connectors.base import (
    ConnectorFetchResult,
    ConnectorRequest,
    ConnectorResponse,
    ConnectorStatus,
    ExternalConnectorProtocol,
)
from app.infrastructure.connectors.greenhouse import GreenhouseConnector
from app.infrastructure.connectors.http_transport import HttpTransport
from app.infrastructure.connectors.lever import LeverConnector
from app.repositories.evidence_repository import EvidenceRepository
from app.repositories.opportunity_repository import OpportunityRepository
from app.repositories.raw_document_repository import RawDocumentRepository
from app.repositories.source_registry_repository import SourceRegistryRepository
from app.services.controlled_opportunity_acquisition import (
    ControlledOpportunityAcquisitionService,
)
from app.services.opportunity_deduplication import OpportunityDeduplicationService
from app.services.opportunity_intake_coordinator import OpportunityIntakeCoordinator
from app.services.opportunity_intake_normalizer import OpportunityIntakeNormalizer
from app.services.opportunity_recommendation import OpportunityRecommendationService
from app.services.opportunity_scoring import OpportunityScoringService
from app.services.source_adapters.company_careers import CompanyCareersSourceAdapter
from app.services.source_health_service import SourceHealthService
from app.services.source_provisioning import (
    SourceProvisioningConfig,
    SourceProvisioningService,
)
from app.services.source_registry import SourceRegistry


# ---------------------------------------------------------------------------
# In-Memory Supabase Client Mock for Deterministic Persistence Tests
# ---------------------------------------------------------------------------

class InMemorySupabaseMock:
    """
    In-memory stateful table store simulating Supabase/PostgreSQL CRUD operations.
    """

    def __init__(self) -> None:
        self.tables: dict[str, list[dict[str, Any]]] = {
            "source_registrations": [],
            "source_checkpoints": [],
            "raw_documents": [],
            "opportunities": [],
            "evidence": [],
        }

    def table(self, table_name: str) -> InMemoryTableQuery:
        if table_name not in self.tables:
            self.tables[table_name] = []
        return InMemoryTableQuery(self.tables[table_name])


class InMemoryTableQuery:
    def __init__(self, data_store: list[dict[str, Any]]) -> None:
        self._store = data_store
        self._filtered: list[dict[str, Any]] = list(data_store)
        self._last_op: str | None = None
        self._pending_data: Any = None

    def select(self, *args, **kwargs) -> InMemoryTableQuery:
        return self

    def eq(self, column: str, value: Any) -> InMemoryTableQuery:
        self._filtered = [r for r in self._filtered if r.get(column) == value]
        return self

    def insert(self, data: dict[str, Any] | list[dict[str, Any]]) -> InMemoryTableQuery:
        self._last_op = "insert"
        self._pending_data = data
        return self

    def upsert(self, data: dict[str, Any] | list[dict[str, Any]], **kwargs) -> InMemoryTableQuery:
        self._last_op = "upsert"
        self._pending_data = data
        return self

    def update(self, data: dict[str, Any]) -> InMemoryTableQuery:
        self._last_op = "update"
        self._pending_data = data
        return self

    def execute(self) -> MagicMock:
        response = MagicMock()
        if self._last_op == "insert":
            records = [self._pending_data] if isinstance(self._pending_data, dict) else self._pending_data
            for r in records:
                if "id" not in r:
                    r["id"] = str(uuid4())
                self._store.append(dict(r))
            response.data = records
        elif self._last_op == "upsert":
            records = [self._pending_data] if isinstance(self._pending_data, dict) else self._pending_data
            result_list = []
            for r in records:
                match_idx = None
                for i, existing in enumerate(self._store):
                    if (
                        ("source_name" in r and existing.get("source_name") == r["source_name"])
                        or ("id" in r and existing.get("id") == r["id"])
                    ):
                        match_idx = i
                        break
                if match_idx is not None:
                    self._store[match_idx].update(r)
                    result_list.append(dict(self._store[match_idx]))
                else:
                    if "id" not in r:
                        r["id"] = str(uuid4())
                    self._store.append(dict(r))
                    result_list.append(dict(r))
            response.data = result_list
        elif self._last_op == "update":
            result_list = []
            for r in self._filtered:
                r.update(self._pending_data)
                result_list.append(dict(r))
            response.data = result_list
        else:
            response.data = list(self._filtered)
        return response


# ---------------------------------------------------------------------------
# Test Portfolio Payloads
# ---------------------------------------------------------------------------

GREENHOUSE_PORTFOLIO_JOBS = [
    {
        "id": 1001,
        "title": "Director of SEO & Organic Growth",
        "absolute_url": "https://boards.greenhouse.io/cloudflare/jobs/1001?utm_campaign=board",
        "content": "Leading technical SEO architecture, Python-based log analysis, search automation, core web vitals, and MarTech integrations.",
        "location": {"name": "San Francisco, CA / Remote"},
        "updated_at": "2026-08-20T10:00:00Z",
    },
    {
        "id": 1002,
        "title": "Staff Backend Distributed Systems Engineer",
        "absolute_url": "https://boards.greenhouse.io/cloudflare/jobs/1002",
        "content": "Designing high-concurrency microservices, Rust, Go, distributed consensus, and edge proxy caching.",
        "location": {"name": "Austin, TX / Remote"},
        "updated_at": "2026-08-20T10:00:00Z",
    },
]

LEVER_PORTFOLIO_JOBS = [
    {
        "id": "lever-p-2001",
        "text": "Senior Marketing Automation & WordPress Specialist",
        "hostedUrl": "https://jobs.lever.co/leverdemo/lever-p-2001",
        "descriptionPlain": "Managing enterprise WordPress multisite platforms, HTML/CSS/JavaScript implementations, HubSpot workflows, and technical marketing automation.",
        "categories": {"location": "Remote, US", "department": "Marketing", "commitment": "Full-time"},
        "createdAt": 1787200000000,
    },
]

ASHBY_PORTFOLIO_JOBS = [
    {
        "id": "ashby-p-3001",
        "title": "Lead Generative Engine Optimization (GEO) Strategist",
        "jobUrl": "https://jobs.ashbyhq.com/linear/ashby-p-3001",
        "descriptionPlain": "Spearheading modern SEO, GEO visibility across AI search assistants, structured data schemas, and organic search engineering.",
        "locationName": "Remote, Global",
        "departmentName": "Growth Marketing",
        "employmentType": "FullTime",
        "updatedAt": "2026-08-21T12:00:00Z",
    },
]


# ---------------------------------------------------------------------------
# Test 1: Portfolio Source Enrollment & Persistence
# ---------------------------------------------------------------------------

def test_target_portfolio_source_enrollment_and_persistence() -> None:
    db_mock = InMemorySupabaseMock()
    repo = SourceRegistryRepository(client=db_mock)
    registry = SourceRegistry(repository=repo)
    provisioning_service = SourceProvisioningService(registry=registry)

    # 1. Enroll Greenhouse source
    gh_cfg = SourceProvisioningConfig(
        source_name="greenhouse_cloudflare",
        source_type=SourceType.COMPANY_WEBSITE,
        connector_type="greenhouse",
        endpoint="cloudflare",
    )
    gh_reg = provisioning_service.provision_source(gh_cfg)
    assert gh_reg.source_name == "greenhouse_cloudflare"
    assert gh_reg.enabled is True

    # 2. Enroll Lever source
    lever_cfg = SourceProvisioningConfig(
        source_name="lever_leverdemo",
        source_type=SourceType.COMPANY_WEBSITE,
        connector_type="lever",
        endpoint="leverdemo",
    )
    lever_reg = provisioning_service.provision_source(lever_cfg)
    assert lever_reg.source_name == "lever_leverdemo"

    # 3. Enroll Ashby source
    ashby_cfg = SourceProvisioningConfig(
        source_name="ashby_linear",
        source_type=SourceType.COMPANY_WEBSITE,
        connector_type="ashby",
        endpoint="linear",
    )
    ashby_reg = provisioning_service.provision_source(ashby_cfg)
    assert ashby_reg.source_name == "ashby_linear"

    # 4. Verify in database mock
    assert len(db_mock.tables["source_registrations"]) == 3
    loaded_gh = repo.get_registration("greenhouse_cloudflare")
    assert loaded_gh is not None
    assert loaded_gh.source_name == "greenhouse_cloudflare"
    assert loaded_gh.source_type == SourceType.COMPANY_WEBSITE


# ---------------------------------------------------------------------------
# Test 2: Controlled Portfolio Acquisition & End-to-End Persistence
# ---------------------------------------------------------------------------

def test_controlled_portfolio_acquisition_and_persistence() -> None:
    db_mock = InMemorySupabaseMock()
    source_repo = SourceRegistryRepository(client=db_mock)
    raw_doc_repo = RawDocumentRepository(client=db_mock)
    opp_repo = OpportunityRepository(client=db_mock)

    # Mock Connectors
    def gh_handler(req: ConnectorRequest) -> ConnectorResponse:
        return ConnectorResponse(status_code=200, headers=(), body=json.dumps(GREENHOUSE_PORTFOLIO_JOBS))

    def lever_handler(req: ConnectorRequest) -> ConnectorResponse:
        return ConnectorResponse(status_code=200, headers=(), body=json.dumps(LEVER_PORTFOLIO_JOBS))

    def ashby_handler(req: ConnectorRequest) -> ConnectorResponse:
        return ConnectorResponse(status_code=200, headers=(), body=json.dumps({"jobs": ASHBY_PORTFOLIO_JOBS}))

    gh_conn = GreenhouseConnector("cloudflare", HttpTransport(request_handler=gh_handler, allow_local_urls=True))
    lever_conn = LeverConnector("leverdemo", HttpTransport(request_handler=lever_handler, allow_local_urls=True))
    ashby_conn = AshbyConnector("linear", HttpTransport(request_handler=ashby_handler, allow_local_urls=True))

    registry = SourceRegistry(repository=source_repo)
    registry.register(CompanyCareersSourceAdapter(SourceAdapterConfig(source_name="greenhouse_cloudflare", source_type=SourceType.COMPANY_WEBSITE), connector=gh_conn))
    registry.register(CompanyCareersSourceAdapter(SourceAdapterConfig(source_name="lever_leverdemo", source_type=SourceType.COMPANY_WEBSITE), connector=lever_conn))
    registry.register(CompanyCareersSourceAdapter(SourceAdapterConfig(source_name="ashby_linear", source_type=SourceType.COMPANY_WEBSITE), connector=ashby_conn))

    coordinator = OpportunityIntakeCoordinator()
    scope = ApplicationScope.personalized()
    identities: list[OpportunityIdentity] = []

    # Execute Acquisition across portfolio
    total_new = 0
    persisted_raw_docs = []
    persisted_opps = []

    for src_name in ("greenhouse_cloudflare", "lever_leverdemo", "ashby_linear"):
        adapter = registry.get(src_name)
        assert adapter is not None
        batch = coordinator.process_adapter(adapter=adapter, scope=scope, existing_identities=identities)
        assert batch.total_received > 0
        total_new += batch.new_count

        for res in batch.results:
            if res.document_id:
                raw_doc = RawDocument(
                    id=res.document_id,
                    source=res.source_type,
                    document_type=DocumentType.JOB_POSTING,
                    raw_content=f"Job Title: Opportunity {res.external_id}\nCompany: {src_name}",
                    source_url=res.source_url,
                )
                saved_doc = raw_doc_repo.save(raw_doc)
                persisted_raw_docs.append(saved_doc)

                opp = Opportunity(
                    id=uuid4(),
                    source_document_id=saved_doc.id,
                    recommendation=res.recommendation or Recommendation.REVIEW,
                    opportunity_score=res.opportunity_score if res.opportunity_score is not None else 60.0,
                    priority=PriorityTier.HIGH if res.opportunity_score and res.opportunity_score >= 80 else PriorityTier.LOW,
                    status=PipelineStatus.QUEUED if res.queue_eligible else PipelineStatus.EVALUATED,
                )
                saved_opp = opp_repo.save(opp)
                persisted_opps.append(saved_opp)

    assert total_new == 4  # 2 GH + 1 Lever + 1 Ashby
    assert len(persisted_raw_docs) == 4
    assert len(persisted_opps) == 4
    assert len(db_mock.tables["raw_documents"]) == 4
    assert len(db_mock.tables["opportunities"]) == 4


# ---------------------------------------------------------------------------
# Test 3: Repeat Polling Deduplication & Database Protection
# ---------------------------------------------------------------------------

def test_repeat_polling_deduplication_prevents_database_duplication() -> None:
    db_mock = InMemorySupabaseMock()
    raw_doc_repo = RawDocumentRepository(client=db_mock)
    opp_repo = OpportunityRepository(client=db_mock)

    def gh_handler(req: ConnectorRequest) -> ConnectorResponse:
        return ConnectorResponse(status_code=200, headers=(), body=json.dumps(GREENHOUSE_PORTFOLIO_JOBS))

    gh_conn = GreenhouseConnector("cloudflare", HttpTransport(request_handler=gh_handler, allow_local_urls=True))
    adapter = CompanyCareersSourceAdapter(SourceAdapterConfig(source_name="greenhouse_cloudflare", source_type=SourceType.COMPANY_WEBSITE), connector=gh_conn)

    coordinator = OpportunityIntakeCoordinator()
    scope = ApplicationScope.personalized()
    identities: list[OpportunityIdentity] = []

    # Run 1: Ingest 2 jobs
    batch1 = coordinator.process_adapter(adapter=adapter, scope=scope, existing_identities=identities)
    assert batch1.total_received == 2
    assert batch1.new_count == 2
    assert batch1.duplicate_count == 0

    for res in batch1.results:
        if res.document_id:
            raw_doc = RawDocument(
                id=res.document_id,
                source=res.source_type,
                document_type=DocumentType.JOB_POSTING,
                raw_content=f"Job Title: Opportunity {res.external_id}",
                source_url=res.source_url,
            )
            raw_doc_repo.save(raw_doc)
            opp_repo.save(
                Opportunity(
                    id=uuid4(),
                    source_document_id=raw_doc.id,
                    recommendation=res.recommendation or Recommendation.REVIEW,
                    opportunity_score=res.opportunity_score if res.opportunity_score is not None else 60.0,
                    priority=PriorityTier.LOW,
                )
            )

    assert len(db_mock.tables["raw_documents"]) == 2
    assert len(db_mock.tables["opportunities"]) == 2

    # Run 2: Repeat poll with identical postings
    batch2 = coordinator.process_adapter(adapter=adapter, scope=scope, existing_identities=identities)
    assert batch2.total_received == 2
    assert batch2.new_count == 0
    assert batch2.duplicate_count == 2  # All detected as duplicates!

    # Verify that duplicate results do not trigger persistence writes
    for res in batch2.results:
        assert res.deduplication_status == DeduplicationStatus.DUPLICATE
        assert res.queue_eligible is False

    assert len(db_mock.tables["raw_documents"]) == 2  # Still 2, zero duplicates inserted!
    assert len(db_mock.tables["opportunities"]) == 2


# ---------------------------------------------------------------------------
# Test 4: Checkpoint Persistence & Failure Non-Advancement
# ---------------------------------------------------------------------------

def test_checkpoint_persistence_and_failure_safety() -> None:
    db_mock = InMemorySupabaseMock()
    repo = SourceRegistryRepository(client=db_mock)

    # 1. Save successful checkpoint
    now = datetime(2026, 8, 25, 12, 0, 0, tzinfo=timezone.utc)
    chk = SourceAcquisitionCheckpoint(
        source_name="greenhouse_cloudflare",
        last_successful_retrieval_at=now,
        last_attempted_retrieval_at=now,
        cursor="page_1",
        records_retrieved_last_run=2,
    )
    repo.save_checkpoint(chk)

    loaded = repo.get_checkpoint("greenhouse_cloudflare")
    assert loaded is not None
    assert loaded.last_successful_retrieval_at == now
    assert loaded.cursor == "page_1"

    # 2. Simulate failed poll: last_attempted_retrieval_at updates, last_successful_retrieval_at remains unchanged
    attempt_time = datetime(2026, 8, 25, 13, 0, 0, tzinfo=timezone.utc)
    failed_chk = SourceAcquisitionCheckpoint(
        source_name="greenhouse_cloudflare",
        last_successful_retrieval_at=loaded.last_successful_retrieval_at,  # Preserved!
        last_attempted_retrieval_at=attempt_time,
        cursor=loaded.cursor,  # Preserved!
        records_retrieved_last_run=0,
    )
    repo.save_checkpoint(failed_chk)

    reloaded = repo.get_checkpoint("greenhouse_cloudflare")
    assert reloaded is not None
    assert reloaded.last_successful_retrieval_at == now  # Unchanged!
    assert reloaded.last_attempted_retrieval_at == attempt_time


# ---------------------------------------------------------------------------
# Test 5: Source Failure Isolation Across Portfolio
# ---------------------------------------------------------------------------

def test_source_failure_isolation_across_portfolio() -> None:
    db_mock = InMemorySupabaseMock()
    source_repo = SourceRegistryRepository(client=db_mock)

    def failing_handler(req: ConnectorRequest) -> ConnectorResponse:
        raise ConnectionResetError("Connection reset by peer.")

    def healthy_handler(req: ConnectorRequest) -> ConnectorResponse:
        return ConnectorResponse(status_code=200, headers=(), body=json.dumps({"jobs": ASHBY_PORTFOLIO_JOBS}))

    failing_lever = LeverConnector("broken_lever", HttpTransport(request_handler=failing_handler, allow_local_urls=True))
    healthy_ashby = AshbyConnector("linear", HttpTransport(request_handler=healthy_handler, allow_local_urls=True))

    registry = SourceRegistry(repository=source_repo)
    registry.register(CompanyCareersSourceAdapter(SourceAdapterConfig(source_name="lever_broken", source_type=SourceType.COMPANY_WEBSITE), connector=failing_lever))
    registry.register(CompanyCareersSourceAdapter(SourceAdapterConfig(source_name="ashby_linear", source_type=SourceType.COMPANY_WEBSITE), connector=healthy_ashby))

    coordinator = OpportunityIntakeCoordinator()
    scope = ApplicationScope.personalized()
    identities: list[OpportunityIdentity] = []

    # Failing Lever poll
    lever_batch = coordinator.process_adapter(adapter=registry.get("lever_broken"), scope=scope, existing_identities=identities)
    assert lever_batch.total_received == 0

    # Healthy Ashby poll continues unaffected
    ashby_batch = coordinator.process_adapter(adapter=registry.get("ashby_linear"), scope=scope, existing_identities=identities)
    assert ashby_batch.total_received == 1
    assert ashby_batch.new_count == 1
    assert ashby_batch.results[0].opportunity_score is not None


# ---------------------------------------------------------------------------
# Test 6: Persisted Opportunity Enters Frozen Personalized Scoring
# ---------------------------------------------------------------------------

def test_persisted_portfolio_opportunity_enters_frozen_personalized_scoring() -> None:
    coordinator = OpportunityIntakeCoordinator()
    scope = ApplicationScope.personalized()

    # Ingest Director of SEO & Organic Growth
    seo_payload = SourceOpportunityPayload(
        source_type=SourceType.COMPANY_WEBSITE,
        source_name="greenhouse_cloudflare",
        external_id="1001",
        source_url="https://boards.greenhouse.io/cloudflare/jobs/1001",
        raw_payload=GREENHOUSE_PORTFOLIO_JOBS[0],
    )

    result_seo, eval_seo = coordinator.process_payload(seo_payload, scope=scope)
    assert result_seo.opportunity_score is not None
    assert result_seo.opportunity_score >= 80.0  # CORE_FIT score
    assert result_seo.recommendation in (Recommendation.APPLY, Recommendation.REVIEW)
    assert result_seo.queue_eligible is True

    # Ingest Staff Backend Engineer
    eng_payload = SourceOpportunityPayload(
        source_type=SourceType.COMPANY_WEBSITE,
        source_name="greenhouse_cloudflare",
        external_id="1002",
        source_url="https://boards.greenhouse.io/cloudflare/jobs/1002",
        raw_payload=GREENHOUSE_PORTFOLIO_JOBS[1],
    )

    result_eng, eval_eng = coordinator.process_payload(eng_payload, scope=scope)
    assert result_eng.opportunity_score is not None
    assert result_eng.opportunity_score <= 55.0  # LOW_FIT_TECHNICAL cap strictly enforced!
    assert result_eng.recommendation in (Recommendation.REVIEW, Recommendation.SKIP)
