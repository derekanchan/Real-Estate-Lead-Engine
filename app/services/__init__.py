from app.services.ai_semantic_intelligence import (
    AIProvider,
    AIProviderError,
    AISemanticIntelligenceService,
)
from app.services.application_scope_evaluator import (
    ConstraintEvaluation,
    ConstraintStatus,
    DeterministicApplicationScopeEvaluator,
    DeterministicEvaluationResult,
    EvaluationStatus,
    PreferenceEvaluation,
    PreferenceStatus,
)
from app.services.document_persistence_service import (
    DocumentPersistenceService,
    PersistedDocument,
)
from app.services.job_evidence_extractor import JobEvidenceExtractor
from app.services.opportunity_persistence_service import (
    OpportunityDetail,
    OpportunityPersistenceService,
)
from app.services.opportunity_pipeline import (
    EvaluatedOpportunity,
    OpportunityPipelineService,
)
from app.services.opportunity_recommendation import OpportunityRecommendationService
from app.services.opportunity_scoring import OpportunityScoringService

from app.services.adaptive_opportunity_prioritizer import AdaptiveOpportunityPrioritizer
from app.services.historical_intelligence_provider import (
    DeterministicHistoricalIntelligenceProvider,
    HistoricalIntelligenceProvider,
)
from app.services.historical_outcome_service import HistoricalOutcomeService
from app.services.controlled_opportunity_acquisition import (
    ControlledOpportunityAcquisitionService,
)
from app.services.opportunity_deduplication import OpportunityDeduplicationService
from app.services.opportunity_identity import (
    compute_canonical_fingerprint,
    normalize_canonical_url,
)
from app.services.opportunity_intake_coordinator import OpportunityIntakeCoordinator
from app.services.opportunity_intake_normalizer import OpportunityIntakeNormalizer
from app.services.source_adapter import SourceAdapter
from app.services.source_adapters import (
    CompanyCareersSourceAdapter,
    FeedSourceAdapter,
    ManualOpportunitySourceAdapter,
    StructuredApiSourceAdapter,
)
from app.repositories.source_registry_repository import SourceRegistryRepository
from app.services.source_registry import SourceRegistry
from app.services.source_provisioning import (
    SourceAdapterFactory,
    SourceProvisioningConfig,
    SourceProvisioningService,
)
from app.services.source_health_service import (
    DiagnosticResult,
    SourceHealthService,
)
from app.services.source_reconciliation_service import (
    ReconciliationResult,
    ReconciliationSummary,
    SourceReconciliationService,
)
from app.services.opportunity_review_service import OpportunityReviewService
from app.services.application_submission_service import ApplicationSubmissionService
from app.services.recruiter_response_service import RecruiterResponseService
from app.services.stale_application_service import StaleApplicationService

__all__ = [
    "JobEvidenceExtractor",
    "DocumentPersistenceService",
    "PersistedDocument",
    "DeterministicApplicationScopeEvaluator",
    "DeterministicEvaluationResult",
    "EvaluationStatus",
    "ConstraintStatus",
    "PreferenceStatus",
    "ConstraintEvaluation",
    "PreferenceEvaluation",
    "AIProvider",
    "AIProviderError",
    "AISemanticIntelligenceService",
    "OpportunityScoringService",
    "OpportunityRecommendationService",
    "EvaluatedOpportunity",
    "OpportunityPipelineService",
    "OpportunityDetail",
    "OpportunityPersistenceService",
    "HistoricalOutcomeService",
    "HistoricalIntelligenceProvider",
    "DeterministicHistoricalIntelligenceProvider",
    "AdaptiveOpportunityPrioritizer",
    "SourceAdapter",
    "OpportunityIntakeNormalizer",
    "ManualOpportunitySourceAdapter",
    "CompanyCareersSourceAdapter",
    "FeedSourceAdapter",
    "StructuredApiSourceAdapter",
    "OpportunityDeduplicationService",
    "normalize_canonical_url",
    "compute_canonical_fingerprint",
    "OpportunityIntakeCoordinator",
    "SourceRegistry",
    "SourceRegistryRepository",
    "ControlledOpportunityAcquisitionService",
    "SourceAdapterFactory",
    "SourceProvisioningConfig",
    "SourceProvisioningService",
    "DiagnosticResult",
    "SourceHealthService",
    "ReconciliationResult",
    "ReconciliationSummary",
    "SourceReconciliationService",
    "OpportunityReviewService",
    "ApplicationSubmissionService",
    "RecruiterResponseService",
    "StaleApplicationService",
]
