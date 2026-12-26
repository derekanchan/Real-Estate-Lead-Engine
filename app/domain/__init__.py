from app.domain.ai_semantic_assessment import (
    AISemanticReport,
    SemanticAssessment,
    SemanticStatus,
)
from app.domain.application_scope import (
    ApplicationScope,
    CompensationConstraint,
    LocationType,
    PriorityStrategy,
    ScheduleConstraint,
    WorkArrangement,
)
from app.domain.evidence import Evidence, EvidenceCategory
from app.domain.opportunity import Opportunity, PipelineStatus
from app.domain.opportunity_queue import (
    DailyOpportunityQueue,
    QueuedOpportunity,
)
from app.domain.opportunity_recommendation import (
    OpportunityRecommendationResult,
    Recommendation,
    RecommendationFactor,
)
from app.domain.opportunity_score import (
    DimensionScore,
    OpportunityScoreResult,
    PriorityTier,
    ScoreFactor,
    ScoreFactorType,
)
from app.domain.raw_document import DocumentType, RawDocument, SourceType

from app.domain.adaptive_intelligence import (
    AdaptiveOpportunityAssessment,
    AdaptiveRankingResult,
    AdaptiveRankingSignal,
    AdaptiveSignalType,
)
from app.domain.historical_intelligence import (
    DimensionPerformance,
    HistoricalIntelligenceReport,
    HistoricalOutcomeMetrics,
    HistoricalSignal,
    HistoricalSignalAssessment,
    ReliabilityLevel,
    ScoreBandPerformance,
)
from app.domain.opportunity_intake import (
    IntakeStatus,
    NormalizedOpportunity,
    OpportunityIntakeResult,
    SourceOpportunityPayload,
    SourceProvenance,
)
from app.domain.opportunity_identity import (
    CanonicalOpportunity,
    DeduplicationDecision,
    DeduplicationStatus,
    IdentityMatchType,
    OpportunityIdentity,
)
from app.domain.opportunity_intake_result import (
    IntakePipelineBatchSummary,
    OrchestratedIntakeResult,
)
from app.domain.opportunity_outcome import (
    OpportunityOutcome,
    OutcomeDecisionSnapshot,
    OutcomeEvent,
    OutcomeEventType,
    OutcomeLifecycleStatus,
)
from app.domain.source_adapter import (
    SourceAdapterConfig,
    SourceAdapterResult,
)
from app.domain.source_registry import (
    AcquisitionBatchReport,
    AdapterStatus,
    ControlledAcquisitionSummary,
    SourceAcquisitionCheckpoint,
    SourceRegistration,
)

__all__ = [
    "RawDocument",
    "SourceType",
    "DocumentType",
    "Evidence",
    "EvidenceCategory",
    "ApplicationScope",
    "WorkArrangement",
    "LocationType",
    "PriorityStrategy",
    "CompensationConstraint",
    "ScheduleConstraint",
    "SemanticStatus",
    "SemanticAssessment",
    "AISemanticReport",
    "PriorityTier",
    "ScoreFactorType",
    "ScoreFactor",
    "DimensionScore",
    "OpportunityScoreResult",
    "Recommendation",
    "RecommendationFactor",
    "OpportunityRecommendationResult",
    "QueuedOpportunity",
    "DailyOpportunityQueue",
    "PipelineStatus",
    "Opportunity",
    "OutcomeLifecycleStatus",
    "OutcomeEventType",
    "OutcomeDecisionSnapshot",
    "OpportunityOutcome",
    "OutcomeEvent",
    "ReliabilityLevel",
    "DimensionPerformance",
    "ScoreBandPerformance",
    "HistoricalSignal",
    "HistoricalOutcomeMetrics",
    "HistoricalIntelligenceReport",
    "HistoricalSignalAssessment",
    "AdaptiveSignalType",
    "AdaptiveRankingSignal",
    "AdaptiveOpportunityAssessment",
    "AdaptiveRankingResult",
    "IntakeStatus",
    "SourceOpportunityPayload",
    "SourceProvenance",
    "NormalizedOpportunity",
    "OpportunityIntakeResult",
    "SourceAdapterConfig",
    "SourceAdapterResult",
    "IdentityMatchType",
    "DeduplicationStatus",
    "OpportunityIdentity",
    "DeduplicationDecision",
    "CanonicalOpportunity",
    "OrchestratedIntakeResult",
    "IntakePipelineBatchSummary",
    "AdapterStatus",
    "SourceRegistration",
    "SourceAcquisitionCheckpoint",
    "AcquisitionBatchReport",
    "ControlledAcquisitionSummary",
]
