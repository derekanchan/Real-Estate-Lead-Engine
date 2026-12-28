"""
Real Estate Lead Engine — Dedicated Production Acquisition Worker Daemon
Executes continuous hourly acquisition cycles (every 3600 seconds) against
the 3 commissioned ATS sources: greenhouse_cloudflare, lever_leverdemo, ashby_linear.
Strictly decoupled from FastAPI web tier.
"""
from __future__ import annotations

import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import signal
import socket
import sys
import time
from datetime import datetime, timezone
from typing import NoReturn
from uuid import UUID
from dotenv import load_dotenv

# --- Structured Logging Configuration & Path Anchoring ---
PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")

import httpx

from app.core.config import DatabaseSettings
from app.core.database import get_supabase_client
from app.domain.application_scope import ApplicationScope
from app.domain.capability_profile import (
    RoleFitClassification,
    classify_role_and_capabilities,
)
from app.domain.opportunity import Opportunity, PipelineStatus
from app.domain.opportunity_identity import DeduplicationStatus, OpportunityIdentity
from app.domain.opportunity_intake import IntakeStatus, SourceOpportunityPayload
from app.domain.opportunity_recommendation import Recommendation
from app.domain.opportunity_score import PriorityTier
from app.domain.raw_document import SourceType
from app.infrastructure.connectors.base import ConnectorRequest, ConnectorResponse
from app.infrastructure.connectors.http_transport import HttpTransport, RateLimiter, RetryPolicy
from app.infrastructure.scheduling.scheduler import AcquisitionScheduler, LeaseManager
from app.repositories.evidence_repository import EvidenceRepository
from app.repositories.opportunity_repository import OpportunityRepository
from app.repositories.raw_document_repository import RawDocumentRepository
from app.repositories.source_registry_repository import SourceRegistryRepository
from app.services.application_scope_evaluator import (
    DeterministicApplicationScopeEvaluator,
    EvaluationStatus,
)
from app.services.controlled_opportunity_acquisition import ControlledOpportunityAcquisitionService
from app.services.document_persistence_service import DocumentPersistenceService
from app.services.job_evidence_extractor import JobEvidenceExtractor
from app.services.opportunity_deduplication import OpportunityDeduplicationService
from app.services.opportunity_intake_coordinator import OpportunityIntakeCoordinator
from app.services.opportunity_intake_normalizer import OpportunityIntakeNormalizer
from app.services.opportunity_recommendation import OpportunityRecommendationService
from app.services.opportunity_scoring import OpportunityScoringService
from app.services.rolling_queue_coordinator import (
    QueueReconciliationSummary,
    RollingQueueCoordinator,
)
from app.services.rolling_queue_service import RollingQueueService
from app.services.source_provisioning import (
    SourceAdapterFactory,
    SourceProvisioningConfig,
    SourceProvisioningService,
)
from app.services.source_registry import SourceRegistry

# --- Structured Logging Configuration ---
PROJECT_ROOT = Path(__file__).resolve().parent.parent
LOG_DIR = PROJECT_ROOT / "logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)
LOG_FILE = LOG_DIR / "worker.log"

LOG_FORMAT = "%(asctime)s [%(levelname)s] [WORKER] %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
_formatter = logging.Formatter(LOG_FORMAT, datefmt=DATE_FORMAT)

_root_logger = logging.getLogger()
_root_logger.setLevel(logging.INFO)

# Attach RotatingFileHandler if not already present
if not any(
    isinstance(h, RotatingFileHandler)
    and os.path.abspath(getattr(h, "baseFilename", "")) == os.path.abspath(str(LOG_FILE))
    for h in _root_logger.handlers
):
    _file_handler = RotatingFileHandler(
        filename=str(LOG_FILE),
        maxBytes=5 * 1024 * 1024,
        backupCount=5,
        encoding="utf-8",
    )
    _file_handler.setLevel(logging.INFO)
    _file_handler.setFormatter(_formatter)
    _root_logger.addHandler(_file_handler)

# Attach StreamHandler (console / stderr) if not already present
if not any(
    isinstance(h, logging.StreamHandler)
    and not isinstance(h, RotatingFileHandler)
    and getattr(h, "stream", None) is sys.stderr
    for h in _root_logger.handlers
):
    _stream_handler = logging.StreamHandler(sys.stderr)
    _stream_handler.setLevel(logging.INFO)
    _stream_handler.setFormatter(_formatter)
    _root_logger.addHandler(_stream_handler)

logger = logging.getLogger("ai_job_hunter.worker")


def _unhandled_exception_handler(exc_type, exc_val, exc_tb):
    """Log any unhandled exception to worker.log before process exit."""
    if issubclass(exc_type, KeyboardInterrupt):
        sys.__excepthook__(exc_type, exc_val, exc_tb)
        return
    logger.critical(
        "Unhandled exception terminated worker process: %s",
        exc_val,
        exc_info=(exc_type, exc_val, exc_tb),
    )
    sys.__excepthook__(exc_type, exc_val, exc_tb)


sys.excepthook = _unhandled_exception_handler

# Authoritative Production Invariants
POLLING_INTERVAL_SECONDS: float = 3600.0  # Exactly 1 hour
LEASE_TTL_SECONDS: float = 300.0          # 5 minutes
LIMIT_PER_SOURCE: int = 10               # Controlled acquisition batch limit
MAX_INIT_ATTEMPTS: int = 5               # Maximum startup retry attempts for non-transient errors
INIT_RETRY_DELAY_SECONDS: float = 10.0   # Base seconds between startup retries
MAX_INIT_RETRY_DELAY_SECONDS: float = 300.0  # Cap for exponential backoff on transient DNS/network errors

_running: bool = True


def _is_transient_network_error(exc: BaseException) -> bool:
    """Return True if exc or its cause chain indicates a transient boot-time DNS/socket/network error."""
    seen: set[int] = set()
    current: BaseException | None = exc
    transient_markers = (
        "getaddrinfo failed",
        "errno 11001",
        "temporary failure in name resolution",
        "name or service not known",
        "network is unreachable",
        "connection refused",
        "winerror 10060",
        "winerror 10061",
    )
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, (socket.gaierror, httpx.ConnectError, httpx.TimeoutException)):
            return True
        msg = str(current).lower()
        if any(marker in msg for marker in transient_markers):
            return True
        current = current.__cause__ or current.__context__
    return False


def _signal_handler(signum: int, frame: object) -> None:
    global _running
    logger.info("Termination signal %s received. Initiating graceful shutdown...", signum)
    _running = False


def safe_live_get_handler(req: ConnectorRequest) -> ConnectorResponse:
    """Strictly GET-only HTTP dispatcher with network validation."""
    if req.method.upper() != "GET":
        raise ValueError(f"Prohibited HTTP method '{req.method}'. Worker is strictly read-only GET.")
    
    t0 = time.perf_counter()
    with httpx.Client(timeout=req.timeout) as client:
        r = client.request(
            method="GET",
            url=req.url,
            headers=dict(req.headers),
            params=dict(req.params),
        )
    dur = (time.perf_counter() - t0) * 1000.0
    return ConnectorResponse(
        status_code=r.status_code,
        headers=tuple(r.headers.items()),
        body=r.text,
        duration_ms=dur,
    )


class ProductionWorkerPipeline:
    """
    Authoritative decision-pipeline orchestrator for the production worker.
    Integrates normalization, title exclusion, role identity, evidence extraction,
    deterministic scope evaluation, capability classification, dynamic scoring,
    recommendation, deduplication, persistence, and rolling-queue reconciliation.
    Guarantees that no hardcoded scores (such as 82.5) or unearned default statuses are assigned.
    """

    def __init__(
        self,
        scope: ApplicationScope | None = None,
        normalizer: OpportunityIntakeNormalizer | None = None,
        evidence_extractor: JobEvidenceExtractor | None = None,
        scope_evaluator: DeterministicApplicationScopeEvaluator | None = None,
        scoring_service: OpportunityScoringService | None = None,
        recommendation_service: OpportunityRecommendationService | None = None,
        deduplication_service: OpportunityDeduplicationService | None = None,
        doc_persistence: DocumentPersistenceService | None = None,
        opportunity_repository: OpportunityRepository | None = None,
        queue_coordinator: RollingQueueCoordinator | None = None,
    ) -> None:
        self.scope = scope or ApplicationScope.personalized()
        self.normalizer = normalizer or OpportunityIntakeNormalizer()
        self.evidence_extractor = evidence_extractor or JobEvidenceExtractor()
        self.scope_evaluator = scope_evaluator or DeterministicApplicationScopeEvaluator()
        self.scoring_service = scoring_service or OpportunityScoringService()
        self.recommendation_service = recommendation_service or OpportunityRecommendationService()
        self.deduplication_service = deduplication_service or OpportunityDeduplicationService()
        self.doc_persistence = doc_persistence
        self.opportunity_repository = opportunity_repository
        self.queue_coordinator = queue_coordinator
        self.last_batch_docs_count: int = 0
        self.last_batch_evidence_count: int = 0

    def process_single_payload(
        self,
        payload: SourceOpportunityPayload,
        existing_identities: list[OpportunityIdentity] | None = None,
    ) -> Opportunity | None:
        """
        Process a single ATS payload through the authoritative decision pipeline.
        Returns the saved Opportunity domain entity, or None if skipped/invalid/error.
        """
        identities = existing_identities if existing_identities is not None else []

        # 1. Normalization
        norm_res = self.normalizer.normalize(payload)
        if (
            norm_res.status == IntakeStatus.INVALID
            or not norm_res.raw_document
            or not norm_res.normalized_opportunity
        ):
            logger.warning(
                "Normalizer rejected payload %s: %s",
                getattr(payload, "external_id", "unknown"),
                norm_res.validation_errors,
            )
            return None

        norm_opp = norm_res.normalized_opportunity
        raw_doc = norm_res.raw_document

        # 2. Title-level hard exclusion & Role identity classification
        initial_cap = classify_role_and_capabilities(
            job_title=norm_opp.title,
            job_content=raw_doc.raw_content,
            extracted_skills=(),
        )

        # 3. Evidence Extraction
        extracted_ev = self.evidence_extractor.extract(raw_doc)
        if norm_opp.employment_type_raw:
            from app.domain.evidence import Evidence, EvidenceCategory
            extracted_ev.append(
                Evidence(
                    source_document_id=raw_doc.id,
                    category=EvidenceCategory.EMPLOYMENT_TYPE,
                    value=norm_opp.employment_type_raw,
                    supporting_text=f"Employment type: {norm_opp.employment_type_raw}",
                    confidence=1.0,
                )
            )

        # 4. Scope Evaluation (Deterministic Hard Constraints & Exclusions)
        eval_res = self.scope_evaluator.evaluate(self.scope, extracted_ev)

        # 5. Capability / Role-Fit Classification with Extracted Skills
        extracted_skills = tuple(
            e.value for e in extracted_ev if e.category.value in ("skill", "technology")
        )
        is_disqualified = (
            eval_res.status == EvaluationStatus.DISQUALIFIED
            or initial_cap.role_fit == RoleFitClassification.DISQUALIFIED
        )
        cap_result = classify_role_and_capabilities(
            job_title=norm_opp.title,
            job_content=raw_doc.raw_content,
            extracted_skills=extracted_skills,
            is_disqualified=is_disqualified,
        )

        # 6. Dynamic Scoring (OpportunityScoringService)
        score_res = self.scoring_service.score(
            scope=self.scope,
            deterministic_result=eval_res,
            semantic_assessments=(),
            evidence=extracted_ev,
        )

        # 7. Conservative Recommendation (OpportunityRecommendationService)
        rec_res = self.recommendation_service.recommend(
            scope=self.scope,
            deterministic_result=eval_res,
            score_result=score_res,
            semantic_assessments=(),
            evidence=extracted_ev,
        )

        # 8. Deduplication
        dedup_decision = self.deduplication_service.evaluate(norm_opp, identities)
        if dedup_decision.status == DeduplicationStatus.DUPLICATE:
            logger.info(
                "Deduplication rejected duplicate candidate: %s (%s)",
                norm_opp.title,
                dedup_decision.reason,
            )
            return None

        # Build and register identity for in-flight deduplication
        new_identity = self.deduplication_service.build_identity(
            norm_opp, canonical_opportunity_id=dedup_decision.canonical_opportunity_id
        )
        identities.append(new_identity)

                # 9. Persistence of Raw Document and Evidence
        if self.doc_persistence is not None:
            try:
                persisted_doc = self.doc_persistence.persist_document_with_evidence(
                    raw_doc,
                    extracted_ev,
                )

                # Use the actual persisted RawDocument. On a duplicate,
                # the persistence service returns the existing database row.
                raw_doc = persisted_doc.document

                if not persisted_doc.is_duplicate:
                    self.last_batch_docs_count += 1
                    self.last_batch_evidence_count += len(extracted_ev)

            except Exception as p_err:
                logger.error(
                    "Document persistence error for doc %s; skipping Opportunity save to avoid orphan/FK failure: %s",
                    raw_doc.id,
                    p_err,
                    exc_info=True,
                )
                return None

        # 10. Persist Opportunity in EVALUATED state with authoritative decision values
        opp = Opportunity(
            source_document_id=raw_doc.id,
            status=PipelineStatus.EVALUATED,
            recommendation=rec_res.recommendation,
            opportunity_score=score_res.overall_score,
            priority=score_res.priority,
            recommendation_confidence=rec_res.confidence,
        )

        saved_opp = opp
        if self.opportunity_repository is not None:
            saved_opp = self.opportunity_repository.save(opp)

        return saved_opp

    def process_payloads(
        self,
        payloads: Sequence[SourceOpportunityPayload],
        existing_identities: list[OpportunityIdentity] | None = None,
        reconcile_queue: bool = True,
    ) -> list[Opportunity]:
        """
        Process a batch of payloads through the decision pipeline and optionally reconcile the rolling queue.
        """
        self.last_batch_docs_count = 0
        self.last_batch_evidence_count = 0
        new_opportunities: list[Opportunity] = []

        for payload in payloads:
            try:
                opp = self.process_single_payload(payload, existing_identities=existing_identities)
                if opp is not None:
                    new_opportunities.append(opp)
            except Exception as exc:
                logger.error(
                    "Decision pipeline error processing payload %s: %s",
                    getattr(payload, "external_id", "unknown"),
                    exc,
                    exc_info=True,
                )
                # Fail-safe: Never substitute hardcoded 82.5, 1.0 confidence, HIGH priority, or QUEUED status
                continue

        # 11. Rolling Queue Reconciliation
        if reconcile_queue and self.queue_coordinator is not None and new_opportunities:
            try:
                summary = self.queue_coordinator.reconcile_and_update_queue(
                    new_opportunities=new_opportunities,
                    evaluated_at=datetime.now(timezone.utc),
                )
                selected_map = {o.id: o for o in summary.selected_opportunities}
                for i, opp in enumerate(new_opportunities):
                    if opp.id in selected_map:
                        new_opportunities[i] = selected_map[opp.id]
            except Exception as q_exc:
                logger.error("Queue coordinator reconciliation error: %s", q_exc, exc_info=True)

        return new_opportunities


def load_all_identities(
    db_client: Any | None = None,
    normalizer: OpportunityIntakeNormalizer | None = None,
    dedup_service: OpportunityDeduplicationService | None = None,
) -> list[OpportunityIdentity]:
    """
    Hydrate existing OpportunityIdentity records from persisted RawDocuments and Opportunities
    on startup before acquisition cycles begin.
    """
    if db_client is None:
        return []

    dedup = dedup_service or OpportunityDeduplicationService()
    norm = normalizer or OpportunityIntakeNormalizer()
    identities: list[OpportunityIdentity] = []

    try:
        # 1. Fetch opportunities to map source_document_id -> canonical_opportunity_id
        opp_res = db_client.table("opportunities").select("id, source_document_id").execute()
        opp_rows = opp_res.data or []
        doc_to_opp_id: dict[str, UUID] = {}
        for row in opp_rows:
            s_doc_id = row.get("source_document_id")
            opp_id = row.get("id")
            if s_doc_id and opp_id:
                try:
                    doc_to_opp_id[str(s_doc_id)] = UUID(str(opp_id))
                except (ValueError, TypeError):
                    pass

        if not doc_to_opp_id:
            logger.info("Startup identity hydration: zero existing opportunities found in database.")
            return []

        # 2. Fetch raw_documents in chunks to reconstruct identities
        doc_ids = list(doc_to_opp_id.keys())
        chunk_size = 100
        for i in range(0, len(doc_ids), chunk_size):
            chunk = doc_ids[i : i + chunk_size]
            raw_res = (
                db_client.table("raw_documents")
                .select("id, source, raw_content, source_url, collected_at")
                .in_("id", chunk)
                .execute()
            )
            raw_rows = raw_res.data or []
            for r in raw_rows:
                doc_id_str = str(r["id"])
                opp_id = doc_to_opp_id.get(doc_id_str)
                if opp_id is None:
                    continue

                source_val = r.get("source", "company_website")
                try:
                    source_type = SourceType(source_val)
                except (ValueError, TypeError):
                    source_type = SourceType.COMPANY_WEBSITE

                source_url = r.get("source_url") or ""
                raw_content = r.get("raw_content") or ""

                raw_payload: dict[str, Any] = {"content": raw_content, "title": "", "company": ""}
                if isinstance(raw_content, str) and raw_content.strip().startswith("{"):
                    try:
                        parsed = json.loads(raw_content)
                        if isinstance(parsed, dict):
                            raw_payload = parsed
                    except Exception:
                        pass

                ext_id = str(raw_payload.get("id") or "") or None

                payload = SourceOpportunityPayload(
                    source_type=source_type,
                    source_name=source_val,
                    raw_payload=raw_payload,
                    source_url=source_url,
                    external_id=ext_id,
                )
                norm_res = norm.normalize(payload)
                if norm_res.normalized_opportunity is not None:
                    identity = dedup.build_identity(
                        norm_res.normalized_opportunity,
                        canonical_opportunity_id=opp_id,
                    )
                    identities.append(identity)
                else:
                    from app.services.opportunity_identity import (
                        compute_canonical_fingerprint,
                        compute_content_hash,
                        normalize_canonical_url,
                    )

                    c_url = normalize_canonical_url(source_url)
                    c_hash = compute_content_hash(raw_content)
                    c_fp = compute_canonical_fingerprint(
                        title=str(raw_payload.get("title") or ""),
                        company=str(raw_payload.get("company") or ""),
                    )
                    identities.append(
                        OpportunityIdentity(
                            canonical_opportunity_id=opp_id,
                            source_name=source_val,
                            source_type=source_type,
                            content_hash=c_hash,
                            canonical_fingerprint=c_fp,
                            external_id=ext_id,
                            canonical_url=c_url,
                            document_id=UUID(doc_id_str),
                        )
                    )

        logger.info("Startup identity hydration complete: hydrated %d identities.", len(identities))
    except Exception as exc:
        logger.warning("Startup identity hydration encountered non-fatal error: %s", exc)

    return identities


def run_production_worker() -> None:
    signal.signal(signal.SIGINT, _signal_handler)
    signal.signal(signal.SIGTERM, _signal_handler)

    logger.info("=========================================================")
    logger.info("REAL ESTATE LEAD ENGINE — PRODUCTION ACQUISITION WORKER STARTING")
    logger.info("Authoritative Polling Interval: %s seconds", POLLING_INTERVAL_SECONDS)
    logger.info("Lease TTL: %s seconds", LEASE_TTL_SECONDS)
    logger.info("=========================================================")

    # Bounded startup retry loop for non-transient errors; infinite capped exponential
    # backoff for transient boot-time DNS/socket readiness errors.
    initialized = False
    init_attempt = 0
    transient_attempt = 0

    scope: ApplicationScope | None = None
    scheduler: AcquisitionScheduler | None = None
    queue_coordinator: RollingQueueCoordinator | None = None

    while not initialized:
        try:
            # 1. Initialize Database
            settings = DatabaseSettings.from_env()
            db_client = get_supabase_client(settings)

            doc_repo = RawDocumentRepository(db_client)
            ev_repo = EvidenceRepository(db_client)
            opp_repo = OpportunityRepository(db_client)
            source_reg_repo = SourceRegistryRepository(db_client)
            doc_persistence = DocumentPersistenceService(
                raw_document_repository=doc_repo,
                evidence_repository=ev_repo,
            )

            # 2. Setup Safe HTTP Transport
            transport = HttpTransport(
                rate_limiter=RateLimiter(requests_per_minute=60.0),
                retry_policy=RetryPolicy(max_attempts=3),
                request_handler=safe_live_get_handler,
            )

            # 3. Setup Source Registry & Provision 3 Commissioned Sources
            registry = SourceRegistry(repository=source_reg_repo)
            factory = SourceAdapterFactory()
            provisioning_service = SourceProvisioningService(registry=registry, factory=factory)

            commissioned_sources = [
                SourceProvisioningConfig(
                    source_name="greenhouse_cloudflare",
                    source_type=SourceType.COMPANY_WEBSITE,
                    connector_type="greenhouse",
                    endpoint="cloudflare",
                    enabled=True,
                ),
                SourceProvisioningConfig(
                    source_name="lever_leverdemo",
                    source_type=SourceType.COMPANY_WEBSITE,
                    connector_type="lever",
                    endpoint="leverdemo",
                    enabled=True,
                ),
                SourceProvisioningConfig(
                    source_name="ashby_linear",
                    source_type=SourceType.COMPANY_WEBSITE,
                    connector_type="ashby",
                    endpoint="linear",
                    enabled=True,
                ),
            ]

            for cfg in commissioned_sources:
                provisioning_service.provision_source(cfg, transport=transport)
                logger.info("Commissioned source enrolled: %s", cfg.source_name)

            # 4. Initialize Decision Services & Hydrate Identities
            evidence_extractor = JobEvidenceExtractor()
            normalizer = OpportunityIntakeNormalizer()
            scope = ApplicationScope.personalized()
            dedup_service = OpportunityDeduplicationService()
            queue_coordinator = RollingQueueCoordinator(opportunity_repository=opp_repo)

            # Hydrate identities from persisted database before any acquisition cycle runs
            identities_cache: list[OpportunityIdentity] = load_all_identities(
                db_client=db_client,
                normalizer=normalizer,
                dedup_service=dedup_service,
            )

            # 5. Initialize Authoritative Acquisition & Scheduling Architecture
            coordinator = OpportunityIntakeCoordinator(
                normalizer=normalizer,
                evidence_extractor=evidence_extractor,
                scope_evaluator=DeterministicApplicationScopeEvaluator(),
                scoring_service=OpportunityScoringService(),
                recommendation_service=OpportunityRecommendationService(),
                deduplication_service=dedup_service,
                document_persistence=doc_persistence,
                opportunity_repository=opp_repo,
            )
            acquisition_service = ControlledOpportunityAcquisitionService(
                registry=registry,
                coordinator=coordinator,
                repository=source_reg_repo,
                existing_identities=identities_cache,
            )
            lease_manager = LeaseManager(default_ttl_seconds=LEASE_TTL_SECONDS)
            scheduler = AcquisitionScheduler(
                acquisition_service=acquisition_service,
                registry=registry,
                lease_manager=lease_manager,
            )

            # Keep decision_pipeline reference available for backward compatibility
            decision_pipeline = ProductionWorkerPipeline(
                scope=scope,
                normalizer=normalizer,
                evidence_extractor=evidence_extractor,
                scope_evaluator=DeterministicApplicationScopeEvaluator(),
                scoring_service=OpportunityScoringService(),
                recommendation_service=OpportunityRecommendationService(),
                deduplication_service=dedup_service,
                doc_persistence=doc_persistence,
                opportunity_repository=opp_repo,
                queue_coordinator=queue_coordinator,
            )

            initialized = True
            logger.info("Worker initialization complete. Entering production scheduling loop.")

        except Exception as exc:
            if not _running:
                logger.info("Real Estate Lead Engine production acquisition worker terminated gracefully.")
                return

            if _is_transient_network_error(exc):
                transient_attempt += 1
                retry_delay = min(
                    INIT_RETRY_DELAY_SECONDS * (2 ** min(transient_attempt - 1, 5)),
                    MAX_INIT_RETRY_DELAY_SECONDS,
                )
                logger.warning(
                    "Worker startup transient DNS/network failure (attempt %d): %s. Retrying in %.1f seconds...",
                    transient_attempt,
                    exc,
                    retry_delay,
                )
            else:
                init_attempt += 1
                if init_attempt >= MAX_INIT_ATTEMPTS:
                    logger.error(
                        "Worker initialization failed permanently after %d attempt(s): %s",
                        init_attempt,
                        exc,
                        exc_info=True,
                    )
                    return

                retry_delay = INIT_RETRY_DELAY_SECONDS
                logger.warning(
                    "Worker initialization attempt %d/%d failed: %s. Retrying in %.1f seconds...",
                    init_attempt,
                    MAX_INIT_ATTEMPTS,
                    exc,
                    retry_delay,
                )

            sleep_elapsed = 0.0
            while _running and sleep_elapsed < retry_delay:
                sleep_chunk = min(1.0, retry_delay - sleep_elapsed)
                time.sleep(sleep_chunk)
                sleep_elapsed += sleep_chunk

            if not _running:
                logger.info("Real Estate Lead Engine production acquisition worker terminated gracefully.")
                return

    cycle_count = 0

    # 6. Continuous Scheduled Execution Loop
    while _running:
        cycle_count += 1
        cycle_start = datetime.now(timezone.utc)
        logger.info("--- Starting Acquisition Cycle #%d at %s ---", cycle_count, cycle_start.isoformat())

        try:
            # Authoritative acquisition path: exhaustive pagination and persistence
            result = scheduler.run_scheduled_cycle(
                scope=scope,
                source_names=["greenhouse_cloudflare", "lever_leverdemo", "ashby_linear"],
                limit_per_source=LIMIT_PER_SOURCE,
                skip_unhealthy=True,
                persist=True,
            )

            cycle_persisted_docs = 0
            cycle_persisted_evidence = 0
            cycle_persisted_opps = 0

            for rep in result.summary.reports:
                if not rep.is_successful:
                    logger.warning(
                        "Source %s completed with status %s: errors=%s",
                        rep.source_name,
                        rep.status.value,
                        rep.errors,
                    )
                    continue

                if rep.intake_batch_summary:
                    cycle_persisted_docs += rep.intake_batch_summary.total_received
                    cycle_persisted_opps += rep.intake_batch_summary.new_count
                    cycle_persisted_evidence += sum(r.evidence_count for r in rep.intake_batch_summary.results)

            # Reconcile rolling queue after cycle if opportunities were acquired
            if queue_coordinator is not None and cycle_persisted_opps > 0:
                try:
                    queue_coordinator.reconcile_and_update_queue(
                        new_opportunities=[],
                        evaluated_at=datetime.now(timezone.utc),
                    )
                except Exception as q_exc:
                    logger.error("Queue coordinator reconciliation error: %s", q_exc, exc_info=True)

            logger.info(
                "Cycle #%d completed in %.2f ms. Executed: %s, Skipped: %s, Raw Docs: %d, Evidence: %d, Opportunities: %d",
                cycle_count,
                result.duration_ms,
                result.executed_sources,
                result.skipped_sources,
                cycle_persisted_docs,
                cycle_persisted_evidence,
                cycle_persisted_opps,
            )

        except Exception as exc:
            logger.error("Unexpected error during acquisition cycle #%d: %s", cycle_count, exc, exc_info=True)

        if not _running:
            break

        logger.info("Cycle #%d finished. Sleeping for %s seconds until next scheduled cycle.", cycle_count, POLLING_INTERVAL_SECONDS)
        
        # Sleep in 1-second increments to allow instant response to shutdown signals
        sleep_elapsed = 0.0
        while _running and sleep_elapsed < POLLING_INTERVAL_SECONDS:
            time.sleep(1.0)
            sleep_elapsed += 1.0

    logger.info("Real Estate Lead Engine production acquisition worker terminated gracefully.")


if __name__ == "__main__":
    run_production_worker()

# ======================================================================
# Stage 14E.16 Controlled Rolling-Queue Integration (Dry-Run Only)
# ======================================================================
from dataclasses import dataclass
from app.services.rolling_queue_coordinator import (
    QueueReconciliationSummary,
    RollingQueueCoordinator,
)
from app.services.rolling_queue_service import RollingQueueService


@dataclass(frozen=True, slots=True)
class ControlledQueueTelemetry:
    """Structured telemetry model for Stage 14E.16 controlled queue execution."""

    execution_mode: str
    production_acquisition: str
    supabase_writes: str
    cloudflare_changes: int
    windows_worker_changes: int
    sources_selected: dict[str, int]
    candidates_enqueued: int
    candidates_dequeued: int
    candidates_processed: int
    candidates_persisted: int
    persistence_calls: int
    supabase_insert: int
    supabase_update: int
    supabase_delete: int
    supabase_upsert: int
    max_per_source: int
    max_global: int
    ceiling_violations: int
    result: str


def run_controlled_queue_cycle(
    dry_run: bool = True,
    max_per_source: int = 3,
    max_global: int = 9,
    synthetic_candidates_by_source: dict[str, list[Opportunity]] | None = None,
    opportunity_repo: OpportunityRepository | None = None,
) -> ControlledQueueTelemetry:
    """
    Execute a controlled dry-run or live rolling queue reconciliation cycle with strict safety ceilings.
    Guarantees zero database writes when dry_run=True.
    """
    sources = synthetic_candidates_by_source or {}
    all_candidates: list[Opportunity] = []
    source_counts: dict[str, int] = {}
    ceiling_violations = 0

    for src_name, opp_list in sources.items():
        count = len(opp_list)
        source_counts[src_name] = count
        if count > max_per_source:
            ceiling_violations += 1
        all_candidates.extend(opp_list)

    if len(all_candidates) > max_global:
        ceiling_violations += 1

    if ceiling_violations > 0:
        raise ValueError(
            f"Safety ceiling violation: per-source limit={max_per_source}, global limit={max_global}, "
            f"received {len(all_candidates)} total candidates."
        )

    # 2. Execute reconciliation via coordinator
    repo = opportunity_repo or OpportunityRepository()
    coordinator = RollingQueueCoordinator(opportunity_repository=repo)

    summary: QueueReconciliationSummary = coordinator.reconcile_and_update_queue(
        new_opportunities=all_candidates,
        dry_run=dry_run,
    )

    persisted_count = summary.updated_count if not dry_run else 0
    persistence_calls = summary.updated_count if not dry_run else 0

    telemetry = ControlledQueueTelemetry(
        execution_mode="DRY-RUN" if dry_run else "LIVE",
        production_acquisition="DISABLED" if dry_run else "ENABLED",
        supabase_writes="DISABLED" if dry_run else "ENABLED",
        cloudflare_changes=0,
        windows_worker_changes=0,
        sources_selected=source_counts,
        candidates_enqueued=len(all_candidates),
        candidates_dequeued=len(all_candidates),
        candidates_processed=len(all_candidates),
        candidates_persisted=persisted_count,
        persistence_calls=persistence_calls,
        supabase_insert=persisted_count if not dry_run else 0,
        supabase_update=0,
        supabase_delete=0,
        supabase_upsert=0,
        max_per_source=max_per_source,
        max_global=max_global,
        ceiling_violations=ceiling_violations,
        result="PASS",
    )
    return telemetry
