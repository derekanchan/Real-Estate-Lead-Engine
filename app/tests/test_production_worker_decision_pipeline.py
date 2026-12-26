from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import MagicMock
from uuid import UUID, uuid4
import pytest

from app.domain.application_scope import (
    ApplicationScope,
    CompensationConstraint,
    LocationType,
    PriorityStrategy,
    WorkArrangement,
)
from app.domain.capability_profile import RoleFitClassification
from app.domain.opportunity import Opportunity, PipelineStatus
from app.domain.opportunity_intake import SourceOpportunityPayload
from app.domain.opportunity_recommendation import (
    OpportunityRecommendationResult,
    Recommendation,
)
from app.domain.opportunity_score import OpportunityScoreResult, PriorityTier
from app.domain.raw_document import DocumentType, RawDocument, SourceType
from app.services.application_scope_evaluator import (
    ConstraintEvaluation,
    ConstraintStatus,
    DeterministicApplicationScopeEvaluator,
    DeterministicEvaluationResult,
    EvaluationStatus,
)
from app.services.job_evidence_extractor import JobEvidenceExtractor
from app.services.opportunity_deduplication import OpportunityDeduplicationService
from app.services.opportunity_intake_normalizer import OpportunityIntakeNormalizer
from app.services.opportunity_recommendation import OpportunityRecommendationService
from app.services.opportunity_scoring import OpportunityScoringService
from app.services.rolling_queue_coordinator import RollingQueueCoordinator
from app.tests.test_rolling_queue_coordinator_integration import InMemoryMockOpportunityRepository
from app.worker import ProductionWorkerPipeline
from app.services.document_persistence_service import PersistedDocument

def _make_payload(
    title: str,
    content: str,
    company: str = "Acme Global",
    location: str = "Remote",
    employment_type: str = "Full-Time",
    source_name: str = "greenhouse_cloudflare",
    external_id: str | None = None,
) -> SourceOpportunityPayload:
    ext_id = external_id or str(uuid4())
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
        source_url=f"https://example.com/jobs/{ext_id}",
        external_id=ext_id,
    )


@pytest.fixture
def personalized_scope() -> ApplicationScope:
    return ApplicationScope.personalized()


@pytest.fixture
def mock_repo() -> InMemoryMockOpportunityRepository:
    return InMemoryMockOpportunityRepository()


@pytest.fixture
def queue_coordinator(mock_repo: InMemoryMockOpportunityRepository) -> RollingQueueCoordinator:
    return RollingQueueCoordinator(opportunity_repository=mock_repo)


@pytest.fixture
def worker_pipeline(
    personalized_scope: ApplicationScope,
    mock_repo: InMemoryMockOpportunityRepository,
    queue_coordinator: RollingQueueCoordinator,
) -> ProductionWorkerPipeline:
    return ProductionWorkerPipeline(
        scope=personalized_scope,
        normalizer=OpportunityIntakeNormalizer(),
        evidence_extractor=JobEvidenceExtractor(),
        scope_evaluator=DeterministicApplicationScopeEvaluator(),
        scoring_service=OpportunityScoringService(),
        recommendation_service=OpportunityRecommendationService(),
        deduplication_service=OpportunityDeduplicationService(),
        doc_persistence=None,
        opportunity_repository=mock_repo,
        queue_coordinator=queue_coordinator,
    )

def test_duplicate_document_uses_existing_persisted_document_id(
    personalized_scope: ApplicationScope,
    mock_repo: InMemoryMockOpportunityRepository,
    queue_coordinator: RollingQueueCoordinator,
) -> None:
    """
    A duplicate RawDocument must use the existing persisted document UUID
    when creating the Opportunity, rather than the new in-memory UUID.
    """
    payload = _make_payload(
        title="Senior Marketing Automation Manager",
        content=(
            "We are seeking a Senior Marketing Automation Manager to lead "
            "our lifecycle campaigns. Expertise in HubSpot, Marketo, SQL, "
            "CRM integration, analytics, and marketing automation. "
            "Fully remote full-time position."
        ),
        external_id="duplicate-regression-001",
    )

    existing_document_id = uuid4()

    existing_document = RawDocument(
        id=existing_document_id,
        source=SourceType.COMPANY_WEBSITE,
        document_type=DocumentType.JOB_POSTING,
        raw_content="Previously persisted job posting",
        source_url=payload.source_url,
        collected_at=datetime.now(timezone.utc),
    )

    mock_doc_persistence = MagicMock()
    mock_doc_persistence.persist_document_with_evidence.return_value = PersistedDocument(
        document=existing_document,
        evidence=[],
        is_duplicate=True,
    )

    pipeline = ProductionWorkerPipeline(
        scope=personalized_scope,
        normalizer=OpportunityIntakeNormalizer(),
        evidence_extractor=JobEvidenceExtractor(),
        scope_evaluator=DeterministicApplicationScopeEvaluator(),
        scoring_service=OpportunityScoringService(),
        recommendation_service=OpportunityRecommendationService(),
        deduplication_service=OpportunityDeduplicationService(),
        doc_persistence=mock_doc_persistence,
        opportunity_repository=mock_repo,
        queue_coordinator=queue_coordinator,
    )

    saved_opp = pipeline.process_single_payload(payload)

    assert saved_opp is not None
    assert saved_opp.source_document_id == existing_document_id

    mock_doc_persistence.persist_document_with_evidence.assert_called_once()

    assert len(mock_repo.records) == 1
    saved_record = next(iter(mock_repo.records.values()))
    assert saved_record.source_document_id == existing_document_id


def test_persistence_failure_aborts_before_saving_unsaved_opportunity(
    personalized_scope: ApplicationScope,
    mock_repo: InMemoryMockOpportunityRepository,
    queue_coordinator: RollingQueueCoordinator,
) -> None:
    """When RawDocument persistence fails, pipeline must abort and NOT save an Opportunity with an unsaved UUID."""
    from app.repositories.exceptions import RepositoryError

    payload = _make_payload(
        title="Senior Marketing Automation Manager",
        content=(
            "We are seeking a Senior Marketing Automation Manager to lead "
            "our lifecycle campaigns. Expertise in HubSpot, Marketo, SQL, "
            "CRM integration, analytics, and marketing automation. "
            "Fully remote full-time position."
        ),
        external_id="persist-fail-001",
    )

    mock_doc_persistence = MagicMock()
    mock_doc_persistence.persist_document_with_evidence.side_effect = RepositoryError(
        "Simulated Supabase outage"
    )

    pipeline = ProductionWorkerPipeline(
        scope=personalized_scope,
        normalizer=OpportunityIntakeNormalizer(),
        evidence_extractor=JobEvidenceExtractor(),
        scope_evaluator=DeterministicApplicationScopeEvaluator(),
        scoring_service=OpportunityScoringService(),
        recommendation_service=OpportunityRecommendationService(),
        deduplication_service=OpportunityDeduplicationService(),
        doc_persistence=mock_doc_persistence,
        opportunity_repository=mock_repo,
        queue_coordinator=queue_coordinator,
    )

    saved_opp = pipeline.process_single_payload(payload)

    assert saved_opp is None
    assert len(mock_repo.records) == 0

# ======================================================================
# TEST 1 — REAL DECISION PIPELINE
# ======================================================================
def test_01_real_decision_pipeline(worker_pipeline: ProductionWorkerPipeline, mock_repo: InMemoryMockOpportunityRepository) -> None:
    """A representative marketing candidate passes through the complete pipeline and is dynamically evaluated."""
    payload = _make_payload(
        title="Senior Marketing Automation Manager",
        content=(
            "We are seeking a Senior Marketing Automation Manager to lead our lifecycle campaigns. "
            "Expertise in HubSpot, Marketo, SQL, campaign strategy, email marketing, analytics, "
            "and marketing operations. 100% remote work arrangement. $140,000 - $160,000 per year."
        ),
        location="Remote",
    )

    opps = worker_pipeline.process_payloads([payload], reconcile_queue=True)
    assert len(opps) == 1
    opp = opps[0]

    # Dynamically calculated decision values
    assert isinstance(opp.opportunity_score, float)
    assert 0.0 <= opp.opportunity_score <= 100.0
    assert opp.opportunity_score != 82.5
    assert opp.recommendation in (Recommendation.APPLY, Recommendation.REVIEW)
    assert opp.priority in (PriorityTier.HIGH, PriorityTier.MEDIUM)
    assert opp.status == PipelineStatus.QUEUED
    assert opp.queue_position == 1

    # Persisted into repository with matching values
    repo_opp = mock_repo.get_by_id(opp.id)
    assert repo_opp is not None
    assert repo_opp.opportunity_score == opp.opportunity_score
    assert repo_opp.status == PipelineStatus.QUEUED
    assert repo_opp.queue_position == 1


# ======================================================================
# TEST 2 — NO 82.5 BYPASS
# ======================================================================
def test_02_no_82_5_bypass(worker_pipeline: ProductionWorkerPipeline) -> None:
    """Assert that worker processing does NOT assign opportunity_score = 82.5 as a default."""
    payload = _make_payload(
        title="Growth Marketing Specialist",
        content=(
            "Join our team as a Growth Marketing Specialist focusing on conversion rate optimization, "
            "A/B testing, paid search, SEO, and Google Analytics. Fully remote role."
        ),
        location="Remote",
    )

    opps = worker_pipeline.process_payloads([payload], reconcile_queue=True)
    assert len(opps) == 1
    opp = opps[0]

    # Explicit check: No hardcoded 82.5 anywhere in the produced opportunity
    assert opp.opportunity_score != 82.5
    # Priority and recommendation are derived dynamically
    assert opp.priority != PriorityTier.DISQUALIFIED


# ======================================================================
# TEST 3 — TECHNICAL FALSE POSITIVE
# ======================================================================
def test_03_technical_false_positive(worker_pipeline: ProductionWorkerPipeline, mock_repo: InMemoryMockOpportunityRepository) -> None:
    """Senior Golang Developer with WordPress/Shopify boilerplate must produce LOW_FIT_TECHNICAL, <=55, LOW, SKIP, excluded from queue."""
    payload = _make_payload(
        title="Senior Golang Developer",
        content=(
            "We are seeking a Senior Golang Developer to build high-performance microservices. "
            "Must have extensive experience with Go, Docker, Kubernetes, gRPC, and distributed systems. "
            "About our company: We run ecommerce marketing sites using WordPress and Shopify with SEO."
        ),
        location="Remote",
    )

    opps = worker_pipeline.process_payloads([payload], reconcile_queue=True)
    assert len(opps) == 1
    opp = opps[0]

    assert opp.opportunity_score <= 55.0
    assert opp.priority == PriorityTier.LOW
    assert opp.recommendation == Recommendation.SKIP
    assert opp.status == PipelineStatus.EVALUATED
    assert opp.queue_position is None

    # Repo record is saved as EVALUATED and excluded from queue
    repo_opp = mock_repo.get_by_id(opp.id)
    assert repo_opp is not None
    assert repo_opp.status == PipelineStatus.EVALUATED
    assert repo_opp.queue_position is None


def _make_score_result(
    score: float,
    priority: PriorityTier = PriorityTier.HIGH,
    is_eligible: bool = True,
    explanation: str = "CORE FIT: Marketing Automation",
) -> OpportunityScoreResult:
    return OpportunityScoreResult(
        overall_score=score,
        priority=priority,
        is_eligible=is_eligible,
        dimension_scores=(),
        positive_factors=(),
        negative_factors=(),
        unknown_factors=(),
        daily_opportunity_target=10,
        priority_strategy=PriorityStrategy.BALANCED,
        explanation=explanation,
    )


# ======================================================================
# TEST 4 — CORE MARKETING
# ======================================================================
def test_04_core_marketing(worker_pipeline: ProductionWorkerPipeline) -> None:
    """Senior Marketing Automation Manager must be CORE_FIT, dynamically scored, APPLY, and queue-eligible."""
    payload = _make_payload(
        title="Senior Marketing Automation Manager",
        content=(
            "Looking for a Senior Marketing Automation Manager with deep hands-on expertise in Marketo, "
            "HubSpot, CRM integration, SQL data modeling, lead lifecycle optimization, email deliverability, "
            "and multi-touch attribution. Requirements: 5+ years experience in digital marketing and SaaS. "
            "Salary: $150,000 per year. Fully remote full-time permanent position."
        ),
        location="Remote",
    )

    opps = worker_pipeline.process_payloads([payload], reconcile_queue=True)
    assert len(opps) == 1
    opp = opps[0]

    assert opp.opportunity_score >= 75.0
    assert opp.opportunity_score != 82.5
    assert opp.priority == PriorityTier.HIGH
    assert opp.recommendation == Recommendation.APPLY
    assert opp.status == PipelineStatus.QUEUED
    assert opp.queue_position == 1


# ======================================================================
# TEST 5 — SPARSE GENERAL MARKETING
# ======================================================================
def test_05_sparse_general_marketing(worker_pipeline: ProductionWorkerPipeline) -> None:
    """General Marketing Manager with sparse specialization evidence must not be falsely promoted to CORE_FIT or APPLY."""
    payload = _make_payload(
        title="Marketing Manager",
        content=(
            "Marketing Manager responsible for coordinating marketing initiatives, organizing cross-departmental "
            "meetings, preparing monthly marketing reports, and assisting with team operations. Fully remote."
        ),
        location="Remote",
    )

    opps = worker_pipeline.process_payloads([payload], reconcile_queue=True)
    assert len(opps) == 1
    opp = opps[0]

    # Must be REVIEW, not APPLY (non-core / sparse evidence cannot APPLY)
    assert opp.recommendation == Recommendation.REVIEW
    assert opp.opportunity_score != 82.5
    # Dynamic score in general range
    assert 55.0 <= opp.opportunity_score <= 74.99


# ======================================================================
# TEST 6 — QUEUE FLOOR (64.99 vs 65.00)
# ======================================================================
def test_06_queue_floor_gate(
    personalized_scope: ApplicationScope,
    mock_repo: InMemoryMockOpportunityRepository,
    queue_coordinator: RollingQueueCoordinator,
) -> None:
    """Verify through worker integration: score 64.99 -> not queued; score 65.00 -> eligible for queue."""
    # Build pipeline with a mocked scoring service to test exact boundary values
    mock_scoring = MagicMock(spec=OpportunityScoringService)
    mock_rec = MagicMock(spec=OpportunityRecommendationService)

    pipeline = ProductionWorkerPipeline(
        scope=personalized_scope,
        scoring_service=mock_scoring,
        recommendation_service=mock_rec,
        opportunity_repository=mock_repo,
        queue_coordinator=queue_coordinator,
    )

    payload_a = _make_payload(title="Marketing Specialist A", content="Marketing tasks.", external_id="candidate-64-99")
    payload_b = _make_payload(title="Marketing Specialist B", content="Marketing tasks.", external_id="candidate-65-00")

    # A: score 64.99
    mock_scoring.score.return_value = _make_score_result(
        score=64.99,
        priority=PriorityTier.MEDIUM,
    )
    mock_rec.recommend.return_value = OpportunityRecommendationResult(
        recommendation=Recommendation.REVIEW,
        opportunity_score=64.99,
        priority=PriorityTier.MEDIUM,
        eligibility_status=EvaluationStatus.ELIGIBLE,
        confidence=0.85,
        summary_reason="Review candidate.",
    )
    opps_a = pipeline.process_payloads([payload_a], reconcile_queue=True)
    assert len(opps_a) == 1
    assert opps_a[0].opportunity_score == 64.99
    assert opps_a[0].status == PipelineStatus.EVALUATED
    assert opps_a[0].queue_position is None

    # B: score 65.00
    mock_scoring.score.return_value = _make_score_result(
        score=65.00,
        priority=PriorityTier.MEDIUM,
    )
    mock_rec.recommend.return_value = OpportunityRecommendationResult(
        recommendation=Recommendation.REVIEW,
        opportunity_score=65.00,
        priority=PriorityTier.MEDIUM,
        eligibility_status=EvaluationStatus.ELIGIBLE,
        confidence=0.85,
        summary_reason="Review candidate.",
    )
    opps_b = pipeline.process_payloads([payload_b], reconcile_queue=True)
    assert len(opps_b) == 1
    assert opps_b[0].opportunity_score == 65.00
    assert opps_b[0].status == PipelineStatus.QUEUED
    assert opps_b[0].queue_position is not None


# ======================================================================
# TEST 7 — APPLY FLOOR (74.99 vs 75.00)
# ======================================================================
def test_07_apply_floor_gate(
    personalized_scope: ApplicationScope,
    mock_repo: InMemoryMockOpportunityRepository,
    queue_coordinator: RollingQueueCoordinator,
) -> None:
    """Verify through worker integration: score 74.99 cannot APPLY; score 75.00 may APPLY when all gates pass."""
    rec_service = OpportunityRecommendationService()
    eval_pass = DeterministicEvaluationResult(
        status=EvaluationStatus.ELIGIBLE,
        hard_constraints=(),
        preferences=(),
        disqualification_reasons=(),
        missing_evidence_reasons=(),
        preference_match_signals=(),
        evidence_count=5,
    )

    # A: Score 74.99
    score_74_99 = _make_score_result(
        score=74.99,
        priority=PriorityTier.HIGH,
    )
    from app.domain.evidence import Evidence, EvidenceCategory
    core_ev = [
        Evidence(
            source_document_id=uuid4(),
            category=EvidenceCategory.JOB_TITLE,
            value="Marketing Automation Manager",
            supporting_text="Marketing Automation Manager",
            confidence=1.0,
        ),
        Evidence(
            source_document_id=uuid4(),
            category=EvidenceCategory.SKILL,
            value="HubSpot",
            supporting_text="HubSpot automation",
            confidence=1.0,
        ),
        Evidence(
            source_document_id=uuid4(),
            category=EvidenceCategory.REMOTE_POLICY,
            value="remote",
            supporting_text="100% remote",
            confidence=1.0,
        ),
    ]

    rec_a = rec_service.recommend(
        scope=personalized_scope,
        deterministic_result=eval_pass,
        score_result=score_74_99,
        evidence=core_ev,
    )
    assert rec_a.recommendation == Recommendation.REVIEW  # Must be REVIEW at 74.99

    # B: Score 75.00
    score_75_00 = _make_score_result(
        score=75.00,
        priority=PriorityTier.HIGH,
    )
    rec_b = rec_service.recommend(
        scope=personalized_scope,
        deterministic_result=eval_pass,
        score_result=score_75_00,
        evidence=core_ev,
    )
    assert rec_b.recommendation == Recommendation.APPLY  # May be APPLY at 75.00


# ======================================================================
# TEST 8 — NON-CORE HIGH SCORE
# ======================================================================
def test_08_non_core_high_score_cannot_apply(
    personalized_scope: ApplicationScope,
    mock_repo: InMemoryMockOpportunityRepository,
    queue_coordinator: RollingQueueCoordinator,
) -> None:
    """A non-core role with a high numeric score must NOT become APPLY."""
    rec_service = OpportunityRecommendationService()
    eval_pass = DeterministicEvaluationResult(
        status=EvaluationStatus.ELIGIBLE,
        hard_constraints=(),
        preferences=(),
        disqualification_reasons=(),
        missing_evidence_reasons=(),
        preference_match_signals=(),
        evidence_count=5,
    )
    high_score = _make_score_result(
        score=92.0,
        priority=PriorityTier.HIGH,
        explanation="SUPPORT FIT: Copywriting",
    )

    from app.domain.evidence import Evidence, EvidenceCategory
    # Support fit evidence (Copywriter)
    support_ev = [
        Evidence(
            source_document_id=uuid4(),
            category=EvidenceCategory.JOB_TITLE,
            value="Creative Copywriter",
            supporting_text="Creative Copywriter",
            confidence=1.0,
        ),
        Evidence(
            source_document_id=uuid4(),
            category=EvidenceCategory.REMOTE_POLICY,
            value="remote",
            supporting_text="100% remote",
            confidence=1.0,
        ),
    ]

    rec = rec_service.recommend(
        scope=personalized_scope,
        deterministic_result=eval_pass,
        score_result=high_score,
        evidence=support_ev,
    )
    # Even at 92.0, non-CORE role cannot be APPLY
    assert rec.recommendation == Recommendation.REVIEW


# ======================================================================
# TEST 9 — UNKNOWN CONSTRAINTS
# ======================================================================
def test_09_unknown_constraints_remain_review(
    personalized_scope: ApplicationScope,
    mock_repo: InMemoryMockOpportunityRepository,
    queue_coordinator: RollingQueueCoordinator,
) -> None:
    """Missing / unknown critical constraints must not be silently converted into positive eligibility."""
    rec_service = OpportunityRecommendationService()
    eval_with_unknown = DeterministicEvaluationResult(
        status=EvaluationStatus.ELIGIBLE,
        hard_constraints=(
            ConstraintEvaluation(
                name="work_arrangement",
                status=ConstraintStatus.UNKNOWN,
                reason="Work arrangement evidence unavailable in job document.",
            ),
        ),
        preferences=(),
        disqualification_reasons=(),
        missing_evidence_reasons=("work_arrangement",),
        preference_match_signals=(),
        evidence_count=2,
    )
    score = _make_score_result(
        score=85.0,
        priority=PriorityTier.HIGH,
    )
    from app.domain.evidence import Evidence, EvidenceCategory
    core_ev = [
        Evidence(
            source_document_id=uuid4(),
            category=EvidenceCategory.JOB_TITLE,
            value="Marketing Automation Manager",
            supporting_text="Marketing Automation Manager",
            confidence=1.0,
        ),
    ]

    rec = rec_service.recommend(
        scope=personalized_scope,
        deterministic_result=eval_with_unknown,
        score_result=score,
        evidence=core_ev,
    )
    # Unknown critical constraint forces REVIEW
    assert rec.recommendation == Recommendation.REVIEW


# ======================================================================
# TEST 10 — DECISION SERVICE FAILURE SAFETY
# ======================================================================
def test_10_decision_service_failure_safety(
    personalized_scope: ApplicationScope,
    mock_repo: InMemoryMockOpportunityRepository,
    queue_coordinator: RollingQueueCoordinator,
) -> None:
    """Simulated scoring failure must not produce 82.5, confidence 1.0, HIGH, APPLY, or QUEUED fallback."""
    mock_scoring = MagicMock(spec=OpportunityScoringService)
    mock_scoring.score.side_effect = RuntimeError("Simulated transient scoring engine failure")

    pipeline = ProductionWorkerPipeline(
        scope=personalized_scope,
        scoring_service=mock_scoring,
        opportunity_repository=mock_repo,
        queue_coordinator=queue_coordinator,
    )

    payload = _make_payload(
        title="Marketing Director",
        content="Director of marketing leading global initiatives.",
    )

    # Must catch and isolate failure without raising unhandled exception
    opps = pipeline.process_payloads([payload], reconcile_queue=True)

    # Must NOT produce any malformed opportunities
    assert len(opps) == 0
    # Repository must remain untouched
    assert len(mock_repo.records) == 0


# ======================================================================
# TEST 11 — ORCHESTRATION INVOCATION ORDER
# ======================================================================
def test_11_orchestration_invocation_order(
    personalized_scope: ApplicationScope,
    mock_repo: InMemoryMockOpportunityRepository,
) -> None:
    """Verify that worker orchestration calls authoritative decision services in the exact required sequence."""
    order_log: list[str] = []

    mock_norm = MagicMock(wraps=OpportunityIntakeNormalizer())
    mock_extractor = MagicMock(wraps=JobEvidenceExtractor())
    mock_evaluator = MagicMock(wraps=DeterministicApplicationScopeEvaluator())
    mock_scoring = MagicMock(wraps=OpportunityScoringService())
    mock_rec = MagicMock(wraps=OpportunityRecommendationService())
    mock_dedup = MagicMock(wraps=OpportunityDeduplicationService())
    mock_coord = MagicMock(spec=RollingQueueCoordinator)

    mock_norm.normalize.side_effect = lambda *a, **kw: (order_log.append("normalize"), OpportunityIntakeNormalizer().normalize(*a, **kw))[1]
    mock_extractor.extract.side_effect = lambda *a, **kw: (order_log.append("extract"), JobEvidenceExtractor().extract(*a, **kw))[1]
    mock_evaluator.evaluate.side_effect = lambda *a, **kw: (order_log.append("evaluate"), DeterministicApplicationScopeEvaluator().evaluate(*a, **kw))[1]
    mock_scoring.score.side_effect = lambda *a, **kw: (order_log.append("score"), OpportunityScoringService().score(*a, **kw))[1]
    mock_rec.recommend.side_effect = lambda *a, **kw: (order_log.append("recommend"), OpportunityRecommendationService().recommend(*a, **kw))[1]
    mock_dedup.evaluate.side_effect = lambda *a, **kw: (order_log.append("dedup"), OpportunityDeduplicationService().evaluate(*a, **kw))[1]
    mock_coord.reconcile_and_update_queue.side_effect = lambda *a, **kw: (
        order_log.append("queue"),
        MagicMock(selected_opportunities=(), displaced_opportunities=()),
    )[1]

    pipeline = ProductionWorkerPipeline(
        scope=personalized_scope,
        normalizer=mock_norm,
        evidence_extractor=mock_extractor,
        scope_evaluator=mock_evaluator,
        scoring_service=mock_scoring,
        recommendation_service=mock_rec,
        deduplication_service=mock_dedup,
        opportunity_repository=mock_repo,
        queue_coordinator=mock_coord,
    )

    payload = _make_payload(
        title="Marketing Specialist",
        content="General digital marketing responsibilities.",
    )

    pipeline.process_payloads([payload], reconcile_queue=True)

    expected_sequence = ["normalize", "extract", "evaluate", "score", "recommend", "dedup", "queue"]
    assert order_log == expected_sequence
