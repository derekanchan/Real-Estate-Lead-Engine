"""FastAPI application entrypoint for the Real Estate Lead Engine API."""

from __future__ import annotations

import base64
from datetime import datetime, timezone
import html
import re
from typing import Any
from uuid import UUID

from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Query, status
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, field_validator

from app.domain.adaptive_intelligence import (
    AdaptiveOpportunityAssessment,
    AdaptiveRankingSignal,
)
from app.domain.application_scope import (
    ApplicationScope,
    LocationType,
    PriorityStrategy,
    WorkArrangement,
)
from app.domain.application_submission import (
    ApplicationSubmissionRequest,
    ApplicationSubmissionResult,
    SubmissionChannel,
)
from app.domain.historical_intelligence import HistoricalIntelligenceReport, ReliabilityLevel
from app.domain.opportunity import Opportunity, PipelineStatus
from app.domain.opportunity_outcome import (
    OpportunityOutcome,
    OutcomeDecisionSnapshot,
    OutcomeEvent,
    OutcomeEventType,
    OutcomeLifecycleStatus,
)
from app.domain.opportunity_recommendation import (
    OpportunityRecommendationResult,
    Recommendation,
)
from app.domain.opportunity_score import OpportunityScoreResult, PriorityTier
from app.domain.raw_document import DocumentType, RawDocument, SourceType
from app.core.database import execute_with_retry
from app.repositories.exceptions import RepositoryError
from app.repositories.opportunity_outcome_repository import OpportunityOutcomeRepository
from app.repositories.opportunity_repository import OpportunityRepository
from app.services.adaptive_opportunity_prioritizer import AdaptiveOpportunityPrioritizer
from app.services.application_scope_evaluator import (
    DeterministicApplicationScopeEvaluator,
    EvaluationStatus,
)
from app.services.application_submission_service import ApplicationSubmissionService
from app.services.document_persistence_service import (
    DocumentPersistenceService,
    PersistedDocument,
)
from app.services.historical_intelligence_provider import (
    DeterministicHistoricalIntelligenceProvider,
)
from app.domain.candidate_suitability import (
    CandidateSuitabilityAssessmentRecord,
    compute_job_input_fingerprint,
    resolve_job_company,
    resolve_job_title,
)
from app.domain.human_review import (
    HumanDecision,
    HumanDecisionSubStatus,
    HumanOpportunityReview,
    validate_decision_sub_status,
)
from app.domain.candidate_profile import get_verified_candidate_profile_v1_2
from app.domain.tailoring_synthesis import TailoringSynthesisInput
from app.services.tailoring_synthesis_service import TailoringGatingError, TailoringSynthesisService
from app.repositories.candidate_suitability_repository import CandidateSuitabilityRepository
from app.repositories.human_review_repository import HumanOpportunityReviewRepository
from app.services.historical_outcome_service import HistoricalOutcomeService
from app.services.job_evidence_extractor import JobEvidenceExtractor
from app.services.real_estate_lead_extractor import (
    ExtractedRealEstateLead,
    LeadPriority,
    RealEstateLeadExtractor,
)
from app.services.opportunity_persistence_service import (
    OpportunityDetail,
    OpportunityPersistenceService,
)
from app.services.opportunity_recommendation import OpportunityRecommendationService
from app.services.opportunity_scoring import OpportunityScoringService

app = FastAPI(
    title="Real Estate Lead Engine API",
    description="API for real estate lead discovery, evidence extraction, pipeline management, and historical outcome tracking.",
    version="0.4.0",
)

extractor = JobEvidenceExtractor()
historical_service = HistoricalOutcomeService()
adaptive_prioritizer = AdaptiveOpportunityPrioritizer()


def get_persistence_service() -> DocumentPersistenceService:
    """Dependency provider for DocumentPersistenceService."""
    return DocumentPersistenceService()



def get_opportunity_repository() -> OpportunityRepository:
    """Dependency provider for OpportunityRepository."""
    return OpportunityRepository()

def get_opportunity_persistence_service() -> OpportunityPersistenceService:
    """Dependency provider for OpportunityPersistenceService."""
    return OpportunityPersistenceService()


def get_opportunity_outcome_repository() -> OpportunityOutcomeRepository:
    """Dependency provider for OpportunityOutcomeRepository."""
    return OpportunityOutcomeRepository()


def get_historical_outcome_service() -> HistoricalOutcomeService:
    """Dependency provider for HistoricalOutcomeService."""
    return historical_service


def get_adaptive_prioritizer() -> AdaptiveOpportunityPrioritizer:
    """Dependency provider for AdaptiveOpportunityPrioritizer."""
    return adaptive_prioritizer


def get_candidate_suitability_repository() -> CandidateSuitabilityRepository:
    """Dependency provider for CandidateSuitabilityRepository."""
    return CandidateSuitabilityRepository()


def get_human_review_repository() -> HumanOpportunityReviewRepository:
    """Dependency provider for HumanOpportunityReviewRepository."""
    return HumanOpportunityReviewRepository()


def get_application_submission_service(
    opp_repo: OpportunityRepository = Depends(get_opportunity_repository),
    outcome_repo: OpportunityOutcomeRepository = Depends(get_opportunity_outcome_repository),
) -> ApplicationSubmissionService:
    """Dependency provider for ApplicationSubmissionService."""
    return ApplicationSubmissionService(
        opportunity_repository=opp_repo,
        outcome_repository=outcome_repo,
    )


class ApplicationSubmissionApiRequest(BaseModel):
    submission_channel: str
    applied_at: datetime | None = None
    confirmation_reference: str | None = None
    customized_notes: str | None = None
    applicant: str | None = None


class ApplicationSubmissionApiResponse(BaseModel):
    opportunity_id: UUID
    status: str
    submission_channel: str
    applied_at: datetime
    confirmation_reference: str | None = None
    customized_notes: str | None = None
    applicant: str | None = None
    outcome_event_id: UUID


class JobExtractionRequest(BaseModel):
    source: SourceType
    raw_content: str
    source_url: str | None = None


class RawDocumentResponse(BaseModel):
    id: UUID
    source: str
    document_type: str
    raw_content: str
    source_url: str | None = None
    collected_at: datetime


class EvidenceResponse(BaseModel):
    id: UUID
    category: str
    value: str
    supporting_text: str
    source_document_id: UUID
    confidence: float
    extracted_by: str
    extracted_at: datetime


class JobExtractionResponse(BaseModel):
    document: RawDocumentResponse
    evidence: list[EvidenceResponse]


class OpportunityResponse(BaseModel):
    id: UUID
    source_document_id: UUID
    status: str
    recommendation: str
    opportunity_score: float
    priority: str
    recommendation_confidence: float
    evaluated_at: datetime
    selected_at: datetime | None = None
    queue_position: int | None = None
    created_at: datetime
    updated_at: datetime
    job_title: str | None = None
    company: str | None = None
    supporting_evidence_ids: list[UUID] = []


class DailyOpportunityListResponse(BaseModel):
    opportunities: list[OpportunityResponse]
    total_count: int


@app.get("/health")
def health_check():
    """Health check endpoint for verifying Real Estate Lead Engine API availability."""
    return {"status": "ok"}


@app.post(
    "/jobs/extract-evidence",
    response_model=JobExtractionResponse,
    summary="Extract and persist lead evidence",
)
def extract_and_persist_job_evidence(
    request: JobExtractionRequest,
    persistence_service: DocumentPersistenceService = Depends(get_persistence_service),
):
    """
    Extract structured real estate lead evidence from a raw source document
    and persist both the document and extracted evidence to storage.
    """
    document = RawDocument(
        source=request.source,
        document_type=DocumentType.JOB_POSTING,
        raw_content=request.raw_content,
        source_url=request.source_url,
    )

    evidence = extractor.extract(document)

    try:
        persisted = persistence_service.persist_document_with_evidence(
            document=document,
            evidence=evidence,
        )
    except RepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to persist job document: {exc}",
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc

    return _to_job_extraction_response(persisted)


@app.get(
    "/jobs/{document_id}",
    response_model=JobExtractionResponse,
    summary="Get persisted lead document and evidence",
)
def get_job_document(
    document_id: UUID,
    persistence_service: DocumentPersistenceService = Depends(get_persistence_service),
):
    """
    Retrieve a persisted real estate lead source document and its extracted
    evidence by document ID.
    """
    try:
        persisted = persistence_service.get_document_with_evidence(document_id)
    except RepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to retrieve job document: {exc}",
        ) from exc

    if persisted is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Job document '{document_id}' not found.",
        )

    return _to_job_extraction_response(persisted)


@app.get("/opportunities/today", response_model=DailyOpportunityListResponse)
def get_today_opportunities(
    pipeline_state: str | None = Query(default=None, alias="state"),
    opportunity_service: OpportunityPersistenceService = Depends(get_opportunity_persistence_service),
):
    """
    Retrieve opportunities selected for the daily queue.
    Optionally filter by pipeline state (e.g. 'queued', 'reviewed', 'applied').
    """
    filter_status = None
    if pipeline_state is not None:
        try:
            filter_status = PipelineStatus(pipeline_state.lower())
        except ValueError:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Invalid pipeline state filter '{pipeline_state}'.",
            )

    try:
        details = opportunity_service.get_daily_opportunities(status=filter_status)
    except RepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to retrieve daily opportunities: {exc}",
        ) from exc

    responses = [_to_opportunity_response(detail) for detail in details]
    return DailyOpportunityListResponse(
        opportunities=responses,
        total_count=len(responses),
    )


@app.get("/opportunities/{opportunity_id}", response_model=OpportunityResponse)
def get_opportunity(
    opportunity_id: UUID,
    opportunity_service: OpportunityPersistenceService = Depends(get_opportunity_persistence_service),
):
    """
    Retrieve a specific persisted opportunity by its unique identifier.
    """
    try:
        detail = opportunity_service.get_opportunity_by_id(opportunity_id)
    except RepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to retrieve opportunity: {exc}",
        ) from exc

    if detail is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Opportunity '{opportunity_id}' not found.",
        )

    return _to_opportunity_response(detail)


def _to_opportunity_response(detail: OpportunityDetail) -> OpportunityResponse:
    opp = detail.opportunity
    return OpportunityResponse(
        id=opp.id,
        source_document_id=opp.source_document_id,
        status=opp.status.value,
        recommendation=opp.recommendation.value,
        opportunity_score=opp.opportunity_score,
        priority=opp.priority.value,
        recommendation_confidence=opp.recommendation_confidence,
        evaluated_at=opp.evaluated_at,
        selected_at=opp.selected_at,
        queue_position=opp.queue_position,
        created_at=opp.created_at,
        updated_at=opp.updated_at,
        job_title=detail.job_title,
        company=detail.company,
        supporting_evidence_ids=list(detail.supporting_evidence_ids),
    )


def _to_job_extraction_response(persisted: PersistedDocument) -> JobExtractionResponse:
    doc = persisted.document
    return JobExtractionResponse(
        document=RawDocumentResponse(
            id=doc.id,
            source=doc.source.value,
            document_type=doc.document_type.value,
            raw_content=doc.raw_content,
            source_url=doc.source_url,
            collected_at=doc.collected_at,
        ),
        evidence=[
            EvidenceResponse(
                id=item.id,
                category=item.category.value,
                value=item.value,
                supporting_text=item.supporting_text,
                source_document_id=item.source_document_id,
                confidence=item.confidence,
                extracted_by=item.extracted_by,
                extracted_at=item.extracted_at,
            )
            for item in persisted.evidence
        ],
    )


class TailoredBulletResponse(BaseModel):
    text: str
    capability_name: str
    evidence_category: str
    evidence_value: str
    rationale: str


class TailoredCoverLetterResponse(BaseModel):
    salutation: str
    opening_pitch: str
    core_alignment: str
    closing_call_to_action: str
    full_text: str


class TailoredApplicationArtifactResponse(BaseModel):
    opportunity_id: UUID
    job_title: str
    company_name: str
    tailored_bullets: list[TailoredBulletResponse]
    cover_letter: TailoredCoverLetterResponse
    confidence_score: float
    provenance_citations: list[str]

# --- Historical Outcome DTOs ---

class RecordOutcomeEventRequest(BaseModel):
    event_type: str
    occurred_at: datetime | None = None
    reason: str | None = None
    notes: str | None = None
    earned_compensation: float | None = None
    metadata: dict[str, Any] = {}


class OutcomeDecisionSnapshotResponse(BaseModel):
    recommendation: str
    opportunity_score: float
    priority: str
    work_arrangement: str | None = None
    location_type: str | None = None
    compensation_type: str | None = None
    expected_compensation: float | None = None
    source: str | None = None
    skill_matches: list[str] = []
    scope_version: str | None = None
    recommendation_confidence: float
    captured_at: datetime


class OutcomeEventResponse(BaseModel):
    id: UUID
    outcome_id: UUID | None = None
    opportunity_id: UUID
    source_document_id: UUID
    event_type: str
    occurred_at: datetime
    reason: str | None = None
    metadata: dict[str, Any] = {}


class OpportunityOutcomeResponse(BaseModel):
    id: UUID
    opportunity_id: UUID
    source_document_id: UUID
    current_status: str
    decision_snapshot: OutcomeDecisionSnapshotResponse
    selected_at: datetime | None = None
    applied_at: datetime | None = None
    first_response_at: datetime | None = None
    closed_at: datetime | None = None
    response_time_hours: float | None = None
    earned_compensation: float | None = None
    supporting_evidence_ids: list[UUID] = []
    notes: str | None = None
    created_at: datetime
    updated_at: datetime


class OpportunityHistoryResponse(BaseModel):
    outcome: OpportunityOutcomeResponse
    events: list[OutcomeEventResponse]


class HistoricalMetricsResponse(BaseModel):
    total_opportunities: int
    opportunities_selected: int
    applications_made: int
    responses_received: int
    interviews_held: int
    offers_received: int
    wins_secured: int
    rejections_received: int
    no_responses_recorded: int
    overall_response_rate: float | None = None
    overall_interview_rate: float | None = None
    overall_offer_rate: float | None = None
    overall_win_rate: float | None = None
    overall_rejection_rate: float | None = None
    overall_no_response_rate: float | None = None
    avg_response_time_hours: float | None = None
    median_response_time_hours: float | None = None
    total_earned_compensation: float | None = None
    reliability: str
    signals: list[dict[str, Any]] = []


class AdaptiveSignalResponse(BaseModel):
    dimension: str
    key: str
    signal_type: str
    raw_adjustment: float
    weighted_adjustment: float
    reliability: str
    sample_size: int
    explanation: str


class AdaptiveIntelligenceResponse(BaseModel):
    opportunity_id: UUID
    document_id: UUID
    base_score: float
    historical_adjustment: float
    adaptive_score: float
    reliability: str
    is_adjustment_applied: bool
    applied_signals: list[AdaptiveSignalResponse] = []
    informational_signals: list[dict[str, Any]] = []
    explanation: str


# --- Historical Outcome API Endpoints ---

@app.post(
    "/opportunities/{opportunity_id}/outcomes/events",
    response_model=OpportunityHistoryResponse,
    status_code=status.HTTP_201_CREATED,
)
def record_opportunity_outcome_event(
    opportunity_id: UUID,
    request: RecordOutcomeEventRequest,
    outcome_repo: OpportunityOutcomeRepository = Depends(get_opportunity_outcome_repository),
    opp_service: OpportunityPersistenceService = Depends(get_opportunity_persistence_service),
    opp_repo: OpportunityRepository = Depends(get_opportunity_repository),
):
    """
    Record an outcome event and transition the opportunity's historical lifecycle state.
    """
    try:
        event_type = OutcomeEventType(request.event_type.lower())
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Invalid event_type '{request.event_type}'.",
        )

    # 1. Fetch or create the OpportunityOutcome
    try:
        outcome = outcome_repo.get_outcome_by_opportunity_id(opportunity_id)
    except RepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error checking existing outcome: {exc}",
        ) from exc

    if outcome is None:
        try:
            opp_detail = opp_service.get_opportunity_by_id(opportunity_id)
        except RepositoryError as exc:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Error retrieving opportunity: {exc}",
            ) from exc

        if opp_detail is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Opportunity '{opportunity_id}' not found.",
            )

        opp = opp_detail.opportunity
        snapshot = OutcomeDecisionSnapshot(
            recommendation=opp.recommendation,
            opportunity_score=opp.opportunity_score,
            priority=opp.priority,
            recommendation_confidence=opp.recommendation_confidence,
            captured_at=opp.evaluated_at,
        )
        outcome = OpportunityOutcome(
            opportunity_id=opp.id,
            source_document_id=opp.source_document_id,
            decision_snapshot=snapshot,
            current_status=OutcomeLifecycleStatus.SELECTED,
            selected_at=opp.selected_at or opp.created_at,
            supporting_evidence_ids=opp_detail.supporting_evidence_ids,
        )
        try:
            outcome = outcome_repo.save_outcome(outcome)
        except RepositoryError as exc:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to create initial outcome: {exc}",
            ) from exc

    # 2. Transition outcome status if event implies a status change
    target_status = None
    try:
        target_status = OutcomeLifecycleStatus(event_type.value)
    except ValueError:
        pass

    if target_status is not None:
        try:
            outcome = outcome.transition_to(
                target_status=target_status,
                occurred_at=request.occurred_at,
                notes=request.notes if request.notes is not None else outcome.notes,
                earned_compensation=request.earned_compensation if request.earned_compensation is not None else outcome.earned_compensation,
            )
            outcome = outcome_repo.update_outcome(outcome)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc
        except RepositoryError as exc:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to update outcome status: {exc}",
            ) from exc

        # Synchronize opportunity pipeline status for canonical lifecycle transitions
        target_pipe_status = None
        if target_status == OutcomeLifecycleStatus.REVIEWED:
            is_hold = bool(request.metadata and str(request.metadata.get("verdict", "")).upper() == "HOLD")
            if not is_hold:
                target_pipe_status = PipelineStatus.REVIEWED
        elif target_status == OutcomeLifecycleStatus.REJECTED:
            target_pipe_status = PipelineStatus.REJECTED
        elif target_status == OutcomeLifecycleStatus.WITHDRAWN:
            target_pipe_status = PipelineStatus.WITHDRAWN

        if target_pipe_status is not None:
            try:
                opp_repo.update_pipeline_status(opportunity_id, target_pipe_status)
            except RepositoryError as exc:
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail=f"Failed to synchronize opportunity pipeline status: {exc}",
                ) from exc

    # 3. Record the append-only event
    event = OutcomeEvent(
        outcome_id=outcome.id,
        opportunity_id=outcome.opportunity_id,
        source_document_id=outcome.source_document_id,
        event_type=event_type,
        occurred_at=request.occurred_at or datetime.now(timezone.utc),
        reason=request.reason,
        metadata=request.metadata,
    )

    try:
        outcome_repo.record_event(event)
        all_events = outcome_repo.get_events_for_opportunity(opportunity_id)
    except RepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to record outcome event: {exc}",
        ) from exc

    return OpportunityHistoryResponse(
        outcome=_to_opportunity_outcome_response(outcome),
        events=[_to_outcome_event_response(e) for e in all_events],
    )


@app.post(
    "/opportunities/{opportunity_id}/submissions",
    response_model=ApplicationSubmissionApiResponse,
    status_code=status.HTTP_201_CREATED,
)
def submit_application(
    opportunity_id: UUID,
    request: ApplicationSubmissionApiRequest,
    submission_service: ApplicationSubmissionService = Depends(get_application_submission_service),
):
    """
    Record an explicit operator-approved outreach submission for a real estate lead opportunity.
    Transitions PipelineStatus.REVIEWED -> APPLIED and logs an immutable OutcomeEvent.
    """
    try:
        sub_req = ApplicationSubmissionRequest(
            opportunity_id=opportunity_id,
            submission_channel=request.submission_channel,
            applied_at=request.applied_at,
            confirmation_reference=request.confirmation_reference,
            customized_notes=request.customized_notes,
            applicant=request.applicant,
        )
        result = submission_service.submit_application(sub_req)
    except ValueError as exc:
        err_str = str(exc)
        if "not found" in err_str.lower():
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=err_str,
            ) from exc
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=err_str,
        ) from exc
    except RepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to submit application: {exc}",
        ) from exc

    return ApplicationSubmissionApiResponse(
        opportunity_id=result.opportunity.id,
        status=result.opportunity.status.value,
        submission_channel=result.submission_channel,
        applied_at=result.applied_at,
        confirmation_reference=result.confirmation_reference,
        customized_notes=result.customized_notes,
        applicant=result.applicant,
        outcome_event_id=result.event.id,
    )


@app.get(
    "/opportunities/{opportunity_id}/history",
    response_model=OpportunityHistoryResponse,
)
def get_opportunity_history(
    opportunity_id: UUID,
    outcome_repo: OpportunityOutcomeRepository = Depends(get_opportunity_outcome_repository),
):
    """
    Retrieve an opportunity's outcome state and full audit event log.
    """
    try:
        outcome = outcome_repo.get_outcome_by_opportunity_id(opportunity_id)
    except RepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Database error while retrieving outcome: {exc}",
        ) from exc

    if outcome is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Outcome history for opportunity '{opportunity_id}' not found.",
        )

    try:
        events = outcome_repo.get_events_for_opportunity(opportunity_id)
    except RepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Database error while retrieving outcome events: {exc}",
        ) from exc

    return OpportunityHistoryResponse(
        outcome=_to_opportunity_outcome_response(outcome),
        events=[_to_outcome_event_response(e) for e in events],
    )


@app.get(
    "/opportunities/history/metrics",
    response_model=HistoricalMetricsResponse,
)
def get_historical_metrics(
    outcome_repo: OpportunityOutcomeRepository = Depends(get_opportunity_outcome_repository),
    service: HistoricalOutcomeService = Depends(get_historical_outcome_service),
):
    """
    Retrieve aggregated historical conversion metrics and deterministic intelligence signals.
    """
    try:
        outcomes = outcome_repo.list_outcomes()
    except RepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Database error while retrieving outcomes for metrics: {exc}",
        ) from exc

    report = service.generate_intelligence_report(outcomes)
    m = report.metrics

    signal_dicts = [
        {
            "signal_type": s.signal_type,
            "dimension": s.dimension,
            "key": s.key,
            "description": s.description,
            "sample_size": s.sample_size,
            "reliability": s.reliability.value,
            "metric_value": s.metric_value,
        }
        for s in report.signals
    ]

    return HistoricalMetricsResponse(
        total_opportunities=m.total_opportunities,
        opportunities_selected=m.opportunities_selected,
        applications_made=m.applications_made,
        responses_received=m.responses_received,
        interviews_held=m.interviews_held,
        offers_received=m.offers_received,
        wins_secured=m.wins_secured,
        rejections_received=m.rejections_received,
        no_responses_recorded=m.no_responses_recorded,
        overall_response_rate=m.overall_response_rate,
        overall_interview_rate=m.overall_interview_rate,
        overall_offer_rate=m.overall_offer_rate,
        overall_win_rate=m.overall_win_rate,
        overall_rejection_rate=m.overall_rejection_rate,
        overall_no_response_rate=m.overall_no_response_rate,
        avg_response_time_hours=m.avg_response_time_hours,
        median_response_time_hours=m.median_response_time_hours,
        total_earned_compensation=m.total_earned_compensation,
        reliability=report.reliability.value,
        signals=signal_dicts,
    )


@app.get(
    "/opportunities/{opportunity_id}/adaptive-intelligence",
    response_model=AdaptiveIntelligenceResponse,
)
def get_opportunity_adaptive_intelligence(
    opportunity_id: UUID,
    opp_service: OpportunityPersistenceService = Depends(get_opportunity_persistence_service),
    outcome_repo: OpportunityOutcomeRepository = Depends(get_opportunity_outcome_repository),
    prioritizer: AdaptiveOpportunityPrioritizer = Depends(get_adaptive_prioritizer),
):
    """
    Retrieve deterministic adaptive intelligence assessment for a specific opportunity,
    incorporating empirical historical outcome data while preserving temporal integrity.
    """
    try:
        opp_detail = opp_service.get_opportunity_by_id(opportunity_id)
    except RepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Database error while retrieving opportunity: {exc}",
        ) from exc

    if opp_detail is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Opportunity '{opportunity_id}' not found.",
        )

    opp = opp_detail.opportunity

    # Temporal integrity: only use outcomes occurring at or before this opportunity's evaluation
    try:
        all_outcomes = outcome_repo.list_outcomes()
    except RepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Database error while retrieving historical outcomes: {exc}",
        ) from exc

    cutoff_time = opp.evaluated_at or opp.created_at
    historical_outcomes = [
        o for o in all_outcomes
        if (o.selected_at or o.created_at) <= cutoff_time
    ]

    provider = DeterministicHistoricalIntelligenceProvider(
        historical_outcomes=historical_outcomes,
    )

    is_disqualified = opp.priority == PriorityTier.DISQUALIFIED or opp.recommendation == Recommendation.SKIP
    score_result = OpportunityScoreResult(
        overall_score=opp.opportunity_score,
        priority=opp.priority,
        is_eligible=not is_disqualified,
        dimension_scores=(),
        positive_factors=(),
        negative_factors=(),
        unknown_factors=(),
        daily_opportunity_target=10,
        priority_strategy=PriorityStrategy.BALANCED,
        explanation="",
    )
    rec_result = OpportunityRecommendationResult(
        recommendation=opp.recommendation,
        opportunity_score=opp.opportunity_score,
        priority=opp.priority,
        eligibility_status=EvaluationStatus.DISQUALIFIED if is_disqualified else EvaluationStatus.ELIGIBLE,
        confidence=opp.recommendation_confidence,
        summary_reason="",
    )

    assessment = prioritizer.assess_opportunity(
        document_id=opp.source_document_id,
        score_result=score_result,
        recommendation_result=rec_result,
        intelligence_provider=provider,
    )

    applied_signals = [
        AdaptiveSignalResponse(
            dimension=s.dimension,
            key=s.key,
            signal_type=s.signal_type.value,
            raw_adjustment=s.raw_adjustment,
            weighted_adjustment=s.weighted_adjustment,
            reliability=s.reliability.value,
            sample_size=s.sample_size,
            explanation=s.explanation,
        )
        for s in assessment.applied_signals
    ]

    info_signals = [
        {
            "signal_type": s.signal_type,
            "dimension": s.dimension,
            "key": s.key,
            "description": s.description,
            "sample_size": s.sample_size,
            "reliability": s.reliability.value,
            "metric_value": s.metric_value,
        }
        for s in assessment.informational_signals
    ]

    return AdaptiveIntelligenceResponse(
        opportunity_id=opp.id,
        document_id=opp.source_document_id,
        base_score=assessment.base_score,
        historical_adjustment=assessment.historical_adjustment,
        adaptive_score=assessment.adaptive_score,
        reliability=assessment.reliability.value,
        is_adjustment_applied=assessment.is_adjustment_applied,
        applied_signals=applied_signals,
        informational_signals=info_signals,
        explanation=assessment.explanation,
    )


def _to_opportunity_outcome_response(outcome: OpportunityOutcome) -> OpportunityOutcomeResponse:
    snap = outcome.decision_snapshot
    snap_resp = OutcomeDecisionSnapshotResponse(
        recommendation=snap.recommendation.value,
        opportunity_score=snap.opportunity_score,
        priority=snap.priority.value,
        work_arrangement=snap.work_arrangement.value if snap.work_arrangement else None,
        location_type=snap.location_type.value if snap.location_type else None,
        compensation_type=snap.compensation_type,
        expected_compensation=snap.expected_compensation,
        source=snap.source.value if hasattr(snap.source, "value") else snap.source,
        skill_matches=list(snap.skill_matches),
        scope_version=snap.scope_version,
        recommendation_confidence=snap.recommendation_confidence,
        captured_at=snap.captured_at,
    )
    return OpportunityOutcomeResponse(
        id=outcome.id,
        opportunity_id=outcome.opportunity_id,
        source_document_id=outcome.source_document_id,
        current_status=outcome.current_status.value,
        decision_snapshot=snap_resp,
        selected_at=outcome.selected_at,
        applied_at=outcome.applied_at,
        first_response_at=outcome.first_response_at,
        closed_at=outcome.closed_at,
        response_time_hours=outcome.response_time_hours,
        earned_compensation=outcome.earned_compensation,
        supporting_evidence_ids=list(outcome.supporting_evidence_ids),
        notes=outcome.notes,
        created_at=outcome.created_at,
        updated_at=outcome.updated_at,
    )


def _to_outcome_event_response(event: OutcomeEvent) -> OutcomeEventResponse:
    return OutcomeEventResponse(
        id=event.id,
        outcome_id=event.outcome_id,
        opportunity_id=event.opportunity_id,
        source_document_id=event.source_document_id,
        event_type=event.event_type.value,
        occurred_at=event.occurred_at,
        reason=event.reason,
        metadata=dict(event.metadata),
    )


@app.post(
    "/opportunities/{opportunity_id}/tailor",
    response_model=TailoredApplicationArtifactResponse,
    tags=["Tailoring"],
)
def tailor_opportunity_application(
    opportunity_id: UUID,
    opp_service: OpportunityPersistenceService = Depends(get_opportunity_persistence_service),
    persistence_service: DocumentPersistenceService = Depends(get_persistence_service),
):
    """
    Generate an evidence-grounded outreach tailoring draft and cover note for a real estate lead opportunity.
    Pure read/synthesis operation with zero database mutations.
    """
    from app.services.resume_tailoring_service import ResumeTailoringService

    try:
        opp_detail = opp_service.get_opportunity_by_id(opportunity_id)
    except RepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to retrieve opportunity for tailoring: {exc}",
        ) from exc

    if opp_detail is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Opportunity '{opportunity_id}' not found.",
        )

    evidence_items = []
    job_desc = ""
    try:
        doc_persisted = persistence_service.get_document_with_evidence(opp_detail.opportunity.source_document_id)
        if doc_persisted is not None:
            evidence_items = list(doc_persisted.evidence)
            job_desc = doc_persisted.document.raw_content
    except Exception:
        evidence_items = []

    service = ResumeTailoringService()
    artifact = service.tailor_application(
        opportunity=opp_detail.opportunity,
        evidence=evidence_items,
        job_title=opp_detail.job_title,
        company_name=opp_detail.company,
        job_description=job_desc,
    )

    bullets = [
        TailoredBulletResponse(
            text=b.text,
            capability_name=b.capability_name,
            evidence_category=b.evidence_category.value,
            evidence_value=b.evidence_value,
            rationale=b.rationale,
        )
        for b in artifact.tailored_bullets
    ]

    cover_letter = TailoredCoverLetterResponse(
        salutation=artifact.cover_letter.salutation,
        opening_pitch=artifact.cover_letter.opening_pitch,
        core_alignment=artifact.cover_letter.core_alignment,
        closing_call_to_action=artifact.cover_letter.closing_call_to_action,
        full_text=artifact.cover_letter.format_full_text(),
    )

    return TailoredApplicationArtifactResponse(
        opportunity_id=artifact.opportunity_id,
        job_title=artifact.job_title,
        company_name=artifact.company_name,
        tailored_bullets=bullets,
        cover_letter=cover_letter,
        confidence_score=artifact.confidence_score,
        provenance_citations=list(artifact.provenance_citations),
    )


# --- Stage 14E.16 Controlled Queue & Phase 4B.2 Enriched Queue Endpoints ---
class StageAQueueProjection(BaseModel):
    recommendation: str
    opportunity_score: float
    priority: str
    recommendation_confidence: float
    status: str


class StageBDimensionProjection(BaseModel):
    dimension: str
    score: float
    weight: float
    evidence_state: str
    summary: str


class StageBQueueProjection(BaseModel):
    id: UUID
    recommendation: str
    suitability_score: float
    confidence: float
    candidate_profile_version: str
    evaluator_version: str
    job_input_fingerprint: str
    is_stale: bool = False
    stale_reason: str | None = None
    badges: list[str] = []
    critical_blockers: list[str] = []
    review_reasons: list[str] = []
    positive_highlights: list[str] = []
    summary: str = ""
    assessed_at: datetime
    dimensions: list[StageBDimensionProjection] = []


class HumanReviewQueueProjection(BaseModel):
    decision: str | None = None
    state: str = "UNREVIEWED"
    sub_status: str | None = None
    decision_reason: str | None = None
    notes: str | None = None
    reviewer_identity: str | None = None
    decided_at: datetime | None = None


class EnrichedOpportunityQueueItemResponse(OpportunityResponse):
    stage_a: StageAQueueProjection
    stage_b: StageBQueueProjection | None = None
    human_review: HumanReviewQueueProjection


class RollingQueueListResponse(BaseModel):
    queue: list[EnrichedOpportunityQueueItemResponse]
    total_count: int
    capacity: int = 25
    evaluated_at: datetime


class ControlledQueueDryRunResponse(BaseModel):
    execution_mode: str
    production_acquisition: str
    supabase_writes: str
    candidates_enqueued: int
    candidates_dequeued: int
    candidates_processed: int
    candidates_persisted: int
    selected_count: int
    displaced_count: int
    ceiling_violations: int
    result: str


@app.get(
    "/api/v1/queue",
    response_model=RollingQueueListResponse,
    tags=["Controlled Queue"],
)
def get_live_rolling_queue(
    opp_repo: OpportunityRepository = Depends(get_opportunity_repository),
    opp_service: OpportunityPersistenceService = Depends(get_opportunity_persistence_service),
    suitability_repo: CandidateSuitabilityRepository = Depends(get_candidate_suitability_repository),
    human_review_repo: HumanOpportunityReviewRepository = Depends(get_human_review_repository),
):
    """
    Retrieve the current live deterministic Rolling Top-25 Opportunity Queue.
    Enforces deterministic priority ranking, minimum score thresholds, and max capacity of 25.
    Enriches each queued item with authoritative Stage A, Stage B, and Human Review projections.
    """
    from app.services.rolling_queue_coordinator import RollingQueueCoordinator
    coordinator = RollingQueueCoordinator(opportunity_repository=opp_repo)
    summary = coordinator.reconcile_and_update_queue(dry_run=True)

    # 1. Batch prefetch Stage B assessments if client available
    assessments_by_opp: dict[str, Any] = {}
    try:
        opp_ids_str = [str(o.id) for o in summary.selected_opportunities]
        if opp_ids_str and hasattr(suitability_repo, "_client") and suitability_repo._client is not None:
            res = (
                suitability_repo._client.table("candidate_suitability_assessments")
                .select("*")
                .in_("opportunity_id", opp_ids_str)
                .order("assessed_at", desc=True)
                .order("id", desc=True)
                .execute()
            )
            if res.data:
                for row in res.data:
                    record = suitability_repo._row_to_entity(row)
                    k = str(record.opportunity_id)
                    if k not in assessments_by_opp:
                        assessments_by_opp[k] = record
    except Exception:
        pass

    # 2. Batch prefetch human reviews if client available
    reviews_by_opp: dict[str, Any] = {}
    try:
        opp_ids_str = [str(o.id) for o in summary.selected_opportunities]
        if opp_ids_str and hasattr(human_review_repo, "_client") and human_review_repo._client is not None:
            res = (
                human_review_repo._client.table("human_opportunity_reviews")
                .select("*")
                .in_("opportunity_id", opp_ids_str)
                .order("decided_at", desc=True)
                .order("id", desc=True)
                .execute()
            )
            if res.data:
                for row in res.data:
                    rev_record = human_review_repo._row_to_entity(row)
                    k = str(rev_record.opportunity_id)
                    if k not in reviews_by_opp:
                        reviews_by_opp[k] = rev_record
    except Exception:
        pass

    items: list[EnrichedOpportunityQueueItemResponse] = []
    for opp in summary.selected_opportunities:
        opp_key = str(opp.id)

        # Retrieve detail for metadata
        detail = None
        try:
            if hasattr(opp_service, "get_opportunity_by_id"):
                detail = opp_service.get_opportunity_by_id(opp.id)
            elif hasattr(opp_service, "get_opportunity"):
                detail = opp_service.get_opportunity(opp.id)
        except Exception:
            pass

        job_title = detail.job_title if detail is not None else getattr(opp, "job_title", None)
        company = detail.company if detail is not None else getattr(opp, "company", None)
        supporting_evidence_ids = (
            list(detail.supporting_evidence_ids)
            if detail is not None
            else list(getattr(opp, "supporting_evidence_ids", []))
        )

        # Stage A Projection
        stage_a_proj = StageAQueueProjection(
            recommendation=opp.recommendation.value,
            opportunity_score=opp.opportunity_score,
            priority=opp.priority.value,
            recommendation_confidence=opp.recommendation_confidence,
            status=opp.status.value,
        )

        # Stage B Projection
        stage_b_proj = None
        assessment = assessments_by_opp.get(opp_key)
        if assessment is None:
            try:
                assessment = suitability_repo.get_current_assessment(opp.id)
            except Exception:
                assessment = None

        if assessment is not None:
            is_stale = getattr(assessment, "is_stale", False)
            stale_reason = getattr(assessment, "stale_reason", None)
            if hasattr(opp_service, "_evidence_repo") and hasattr(opp_service._evidence_repo, "_client"):
                try:
                    raw_doc_res = (
                        opp_service._evidence_repo._client.table("raw_documents")
                        .select("raw_content, source_url")
                        .eq("id", str(opp.source_document_id))
                        .limit(1)
                        .execute()
                    )
                    if raw_doc_res.data and len(raw_doc_res.data) > 0:
                        content = raw_doc_res.data[0].get("raw_content") or ""
                        src_url = raw_doc_res.data[0].get("source_url") or ""
                        job_title = resolve_job_title(content, src_url, job_title)
                        company = resolve_job_company(content, src_url, company)
                        if not is_stale:
                            current_fp = compute_job_input_fingerprint(job_title, company, content)
                            if current_fp != assessment.job_input_fingerprint:
                                is_stale = True
                                stale_reason = "JOB_CONTENT_CHANGED"
                except Exception:
                    pass

            if is_stale and stale_reason is None:
                stale_reason = "JOB_CONTENT_CHANGED"

            dims = [
                StageBDimensionProjection(
                    dimension=(
                        getattr(d, "dimension_code", None)
                        or getattr(d, "dimension_name", None)
                        or (d.dimension.value if hasattr(d, "dimension") and hasattr(d.dimension, "value") else str(getattr(d, "dimension", "unknown")))
                    ),
                    score=d.score,
                    weight=d.weight,
                    evidence_state=d.evidence_state.value if hasattr(d.evidence_state, "value") else str(d.evidence_state),
                    summary=d.summary,
                )
                for d in getattr(assessment, "dimensions", ())
            ]

            stage_b_proj = StageBQueueProjection(
                id=assessment.id,
                recommendation=assessment.recommendation.value if hasattr(assessment.recommendation, "value") else str(assessment.recommendation),
                suitability_score=assessment.suitability_score,
                confidence=assessment.confidence,
                candidate_profile_version=assessment.candidate_profile_version,
                evaluator_version=assessment.evaluator_version,
                job_input_fingerprint=assessment.job_input_fingerprint,
                is_stale=is_stale,
                stale_reason=stale_reason,
                badges=list(getattr(assessment, "badges", ())),
                critical_blockers=list(getattr(assessment, "critical_blockers", ())),
                review_reasons=list(getattr(assessment, "review_reasons", ())),
                positive_highlights=list(getattr(assessment, "positive_highlights", ())),
                summary=assessment.summary,
                assessed_at=assessment.assessed_at,
                dimensions=dims,
            )

        # Human Review Projection
        curr_rev = reviews_by_opp.get(opp_key)
        if curr_rev is None:
            try:
                curr_rev = human_review_repo.get_current_decision(opp.id)
            except Exception:
                curr_rev = None

        if curr_rev is not None:
            if curr_rev.decision == HumanDecision.YES:
                rev_state = "APPROVED_FOR_TAILORING"
            elif curr_rev.decision == HumanDecision.NO:
                rev_state = "DISQUALIFIED"
            else:
                rev_state = "MAYBE"

            human_review_proj = HumanReviewQueueProjection(
                decision=curr_rev.decision.value,
                state=rev_state,
                sub_status=curr_rev.sub_status.value,
                decision_reason=curr_rev.decision_reason,
                notes=curr_rev.notes,
                reviewer_identity=curr_rev.reviewer_identity,
                decided_at=curr_rev.decided_at,
            )
        else:
            human_review_proj = HumanReviewQueueProjection(
                decision=None,
                state="UNREVIEWED",
            )

        items.append(
            EnrichedOpportunityQueueItemResponse(
                id=opp.id,
                source_document_id=opp.source_document_id,
                status=opp.status.value,
                recommendation=opp.recommendation.value,
                opportunity_score=opp.opportunity_score,
                priority=opp.priority.value,
                recommendation_confidence=opp.recommendation_confidence,
                evaluated_at=opp.evaluated_at,
                selected_at=opp.selected_at,
                queue_position=opp.queue_position,
                created_at=opp.created_at,
                updated_at=opp.updated_at,
                job_title=job_title,
                company=company,
                supporting_evidence_ids=supporting_evidence_ids,
                stage_a=stage_a_proj,
                stage_b=stage_b_proj,
                human_review=human_review_proj,
            )
        )

    return RollingQueueListResponse(
        queue=items,
        total_count=len(items),
        capacity=25,
        evaluated_at=summary.evaluated_at,
    )


@app.post(
    "/api/v1/queue/dry-run",
    response_model=ControlledQueueDryRunResponse,
    tags=["Controlled Queue"],
)
def run_queue_dry_run_endpoint(
    opp_repo: OpportunityRepository = Depends(get_opportunity_repository),
):
    """
    Execute a controlled read-only dry-run rolling queue reconciliation without mutating Supabase.
    """
    from app.services.rolling_queue_coordinator import RollingQueueCoordinator
    coordinator = RollingQueueCoordinator(opportunity_repository=opp_repo)
    summary = coordinator.reconcile_and_update_queue(dry_run=True)
    return ControlledQueueDryRunResponse(
        execution_mode="DRY-RUN",
        production_acquisition="DISABLED",
        supabase_writes="DISABLED",
        candidates_enqueued=0,
        candidates_dequeued=0,
        candidates_processed=summary.selected_count + summary.displaced_count,
        candidates_persisted=0,
        selected_count=summary.selected_count,
        displaced_count=summary.displaced_count,
        ceiling_violations=0,
        result="PASS",
    )


# --- Phase 4B.2 Human Opportunity Review Endpoints ---

class HumanReviewCreateRequest(BaseModel):
    decision: str
    sub_status: str
    decision_reason: str = ""
    notes: str = ""
    reviewer_identity: str = "operator"

    model_config = ConfigDict(extra="forbid")


class HumanReviewItemResponse(BaseModel):
    id: UUID
    opportunity_id: UUID
    decision: str
    sub_status: str
    decision_reason: str
    notes: str
    reviewer_identity: str
    stage_a_recommendation_snapshot: str
    stage_a_score_snapshot: float
    stage_b_recommendation_snapshot: str
    stage_b_suitability_score_snapshot: float
    candidate_profile_version: str
    evaluator_version: str
    job_input_fingerprint: str
    decided_at: datetime
    created_at: datetime


class HumanReviewHistoryResponse(BaseModel):
    opportunity_id: UUID
    current_decision: HumanReviewItemResponse | None = None
    history: list[HumanReviewItemResponse] = []
    total_events: int = 0


def _to_human_review_item_response(record: HumanOpportunityReview) -> HumanReviewItemResponse:
    return HumanReviewItemResponse(
        id=record.id,
        opportunity_id=record.opportunity_id,
        decision=record.decision.value,
        sub_status=record.sub_status.value,
        decision_reason=record.decision_reason,
        notes=record.notes,
        reviewer_identity=record.reviewer_identity,
        stage_a_recommendation_snapshot=record.stage_a_recommendation_snapshot,
        stage_a_score_snapshot=record.stage_a_score_snapshot,
        stage_b_recommendation_snapshot=record.stage_b_recommendation_snapshot,
        stage_b_suitability_score_snapshot=record.stage_b_suitability_score_snapshot,
        candidate_profile_version=record.candidate_profile_version,
        evaluator_version=record.evaluator_version,
        job_input_fingerprint=record.job_input_fingerprint,
        decided_at=record.decided_at,
        created_at=record.created_at,
    )


@app.post(
    "/api/v1/opportunities/{opportunity_id}/reviews",
    response_model=HumanReviewItemResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["Human Review"],
)
def record_human_review_decision(
    opportunity_id: UUID,
    request: HumanReviewCreateRequest,
    opp_repo: OpportunityRepository = Depends(get_opportunity_repository),
    opp_service: OpportunityPersistenceService = Depends(get_opportunity_persistence_service),
    suitability_repo: CandidateSuitabilityRepository = Depends(get_candidate_suitability_repository),
    human_review_repo: HumanOpportunityReviewRepository = Depends(get_human_review_repository),
):
    """
    Record an immutable, append-only human review decision (YES, MAYBE, NO) for an opportunity.
    Server constructs authoritative Stage A and Stage B snapshots from persisted evaluation state.
    Clients cannot fabricate or override system evaluation scores or recommendations.
    """
    # 1. Opportunity existence check
    opp = opp_repo.get_by_id(opportunity_id)
    if opp is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Opportunity '{opportunity_id}' not found.",
        )

    # 2. Decision validation
    try:
        decision_enum = HumanDecision(request.decision.lower())
    except (ValueError, AttributeError):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Invalid human decision '{request.decision}'. Allowed decisions: {', '.join(d.value for d in HumanDecision)}.",
        )

    # 3. Sub-status validation
    try:
        sub_status_enum = HumanDecisionSubStatus(request.sub_status.lower())
    except (ValueError, AttributeError):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Invalid sub_status '{request.sub_status}'. Allowed sub-statuses: {', '.join(s.value for s in HumanDecisionSubStatus)}.",
        )

    # 4. Decision + Sub-status compatibility validation
    try:
        validate_decision_sub_status(decision_enum, sub_status_enum)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        )

    # 5. Authoritative Stage B assessment retrieval
    stage_b_record = suitability_repo.get_current_assessment(opportunity_id)
    if stage_b_record is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Cannot record human review: Stage B suitability assessment is missing for opportunity '{opportunity_id}'.",
        )

    # 6. Staleness check: verify Stage B assessment is not stale
    if getattr(stage_b_record, "is_stale", False):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Cannot record human review: Stage B suitability assessment is stale for opportunity '{opportunity_id}'. Re-evaluation required.",
        )

    # If document content is available, verify fingerprint match
    try:
        detail = (
            opp_service.get_opportunity_by_id(opportunity_id)
            if hasattr(opp_service, "get_opportunity_by_id")
            else opp_service.get_opportunity(opportunity_id)
        )
        job_title = detail.job_title if detail is not None else getattr(opp, "job_title", "")
        company = detail.company if detail is not None else getattr(opp, "company", "")
        if hasattr(opp_service, "_evidence_repo") and hasattr(opp_service._evidence_repo, "_client"):
            raw_doc_res = (
                opp_service._evidence_repo._client.table("raw_documents")
                .select("raw_content, source_url")
                .eq("id", str(opp.source_document_id))
                .limit(1)
                .execute()
            )
            if raw_doc_res.data and len(raw_doc_res.data) > 0:
                content = raw_doc_res.data[0].get("raw_content") or ""
                src_url = raw_doc_res.data[0].get("source_url") or ""
                eff_title = resolve_job_title(content, src_url, job_title)
                eff_company = resolve_job_company(content, src_url, company)
                computed_fp = compute_job_input_fingerprint(eff_title, eff_company, content)
                if computed_fp != stage_b_record.job_input_fingerprint:
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                        detail=f"Cannot record human review: Stage B suitability assessment is stale for opportunity '{opportunity_id}' (job content changed). Re-evaluation required.",
                    )
    except HTTPException:
        raise
    except Exception:
        pass

    # 7. Construct immutable HumanOpportunityReview with authoritative snapshots
    try:
        review = HumanOpportunityReview(
            opportunity_id=opp.id,
            decision=decision_enum,
            sub_status=sub_status_enum,
            decision_reason=request.decision_reason,
            notes=request.notes,
            reviewer_identity=request.reviewer_identity.strip() or "operator",
            stage_a_recommendation_snapshot=opp.recommendation.value,
            stage_a_score_snapshot=float(opp.opportunity_score),
            stage_b_recommendation_snapshot=stage_b_record.recommendation.value,
            stage_b_suitability_score_snapshot=float(stage_b_record.suitability_score),
            candidate_profile_version=stage_b_record.candidate_profile_version,
            evaluator_version=stage_b_record.evaluator_version,
            job_input_fingerprint=stage_b_record.job_input_fingerprint,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Invalid review parameters: {exc}",
        )

    # 8. Record in append-only ledger via repository
    try:
        saved_record = human_review_repo.record_decision(review)
    except RepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to record human review: {exc}",
        )

    return _to_human_review_item_response(saved_record)


@app.get(
    "/api/v1/opportunities/{opportunity_id}/reviews",
    response_model=HumanReviewHistoryResponse,
    tags=["Human Review"],
)
def get_human_review_history(
    opportunity_id: UUID,
    opp_repo: OpportunityRepository = Depends(get_opportunity_repository),
    human_review_repo: HumanOpportunityReviewRepository = Depends(get_human_review_repository),
):
    """
    Retrieve current human review decision and complete chronological decision history
    for an opportunity.
    """
    opp = opp_repo.get_by_id(opportunity_id)
    if opp is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Opportunity '{opportunity_id}' not found.",
        )

    try:
        current = human_review_repo.get_current_decision(opportunity_id)
        history = human_review_repo.get_decision_history(opportunity_id)
    except RepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to retrieve human review history: {exc}",
        )

    current_resp = _to_human_review_item_response(current) if current is not None else None
    history_resp = [_to_human_review_item_response(item) for item in history]

    return HumanReviewHistoryResponse(
        opportunity_id=opp.id,
        current_decision=current_resp,
        history=history_resp,
        total_events=len(history_resp),
    )


# --- Phase 4D Read-Only Tailoring Preparation DTOs & Endpoint ---

class GroundedBulletDto(BaseModel):
    bullet_text: str
    target_capability: str
    job_requirement_cited: str
    job_evidence_id: UUID | None = None
    evidence_state: str
    safety_rationale: str


class TraceabilityLinkDto(BaseModel):
    job_requirement: str
    job_evidence_supporting_text: str
    candidate_fact_source: str
    match_classification: str
    allowed_claim: str
    disallowed_claim: str


class CoverLetterThemesDto(BaseModel):
    salutation: str
    opening: str
    alignment_themes: list[str]
    closing: str


class TailoringPreparationSynthesisResponse(BaseModel):
    synthesis_id: UUID
    opportunity_id: UUID
    candidate_profile_version: str
    evaluator_version: str
    synthesis_version: str
    job_input_fingerprint: str
    synthesized_at: datetime
    confidence_score: float
    target_role_archetype: str
    tailored_headline: str
    positioning_pitch: str
    professional_summary: str
    grounded_bullets: list[GroundedBulletDto]
    demonstrated_skills: list[str]
    learnable_tool_gaps: list[str]
    transferable_competencies: list[str]
    hard_blockers: list[str]
    credential_considerations: list[str]
    explicit_unknowns: list[str]
    prohibited_claims: list[str]
    talking_points: list[str]
    likely_interview_questions: list[str]
    candidate_questions_for_employer: list[str]
    cover_letter_themes: CoverLetterThemesDto
    traceability_matrix: list[TraceabilityLinkDto]


@app.get(
    "/api/v1/opportunities/{opportunity_id}/tailoring-synthesis",
    response_model=TailoringPreparationSynthesisResponse,
    tags=["Tailoring Preparation"],
)
def get_tailoring_preparation_synthesis(
    opportunity_id: UUID,
    opp_repo: OpportunityRepository = Depends(get_opportunity_repository),
    opp_service: OpportunityPersistenceService = Depends(get_opportunity_persistence_service),
    suitability_repo: CandidateSuitabilityRepository = Depends(get_candidate_suitability_repository),
    human_review_repo: HumanOpportunityReviewRepository = Depends(get_human_review_repository),
):
    """
    Generate an evidence-grounded, anti-hallucinatory read-only outreach synthesis
    for an approved real estate lead opportunity with an authoritative Human YES decision.
    Pure read/synthesis with ZERO database mutations.
    """
    # 1. Load Opportunity
    opp = opp_repo.get_by_id(opportunity_id)
    if opp is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Opportunity '{opportunity_id}' not found.",
        )

    # 2. Stage A check
    if opp.recommendation not in (Recommendation.APPLY, Recommendation.REVIEW):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Tailoring preparation not authorized: Stage A recommendation is {opp.recommendation.value}, must be APPLY or REVIEW.",
        )

    # 3. Load latest Human Review
    current_review = human_review_repo.get_current_decision(opportunity_id)
    if current_review is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Tailoring preparation not authorized: Opportunity '{opportunity_id}' is UNREVIEWED. Explicit Human YES required.",
        )
    if current_review.decision != HumanDecision.YES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Tailoring preparation not authorized: Current Human Decision is {current_review.decision.value.upper()}. Explicit Human YES required.",
        )
    if current_review.sub_status != HumanDecisionSubStatus.READY_FOR_TAILORING:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Tailoring preparation not authorized: Sub-status is {current_review.sub_status.value}, requires READY_FOR_TAILORING.",
        )

    # 4. Load Stage B assessment
    stage_b_record = suitability_repo.get_current_assessment(opportunity_id)
    if stage_b_record is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Tailoring preparation requires an authoritative Stage B assessment for opportunity '{opportunity_id}'.",
        )

    # 5. Check Stage B staleness
    if getattr(stage_b_record, "is_stale", False):
        stale_reason = getattr(stage_b_record, "stale_reason", "JOB_CONTENT_CHANGED")
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Cannot synthesize tailoring: Stage B suitability assessment is stale ({stale_reason}). Re-evaluation required.",
        )

    # 6. Extract job detail and raw content for fingerprint check
    detail = None
    evidence_items = []
    raw_content = ""
    try:
        if hasattr(opp_service, "get_opportunity_by_id"):
            detail = opp_service.get_opportunity_by_id(opportunity_id)
        elif hasattr(opp_service, "get_opportunity"):
            detail = opp_service.get_opportunity(opportunity_id)
    except Exception:
        detail = None

    job_title = detail.job_title if detail is not None else getattr(opp, "job_title", "")
    company = detail.company if detail is not None else getattr(opp, "company", "")

    source_url = ""
    if hasattr(opp_service, "_evidence_repo") and hasattr(opp_service._evidence_repo, "_client") and opp_service._evidence_repo._client is not None:
        try:
            raw_doc_res = (
                opp_service._evidence_repo._client.table("raw_documents")
                .select("raw_content, source_url")
                .eq("id", str(opp.source_document_id))
                .limit(1)
                .execute()
            )
            if raw_doc_res.data and len(raw_doc_res.data) > 0:
                raw_content = raw_doc_res.data[0].get("raw_content") or ""
                source_url = raw_doc_res.data[0].get("source_url") or ""
        except Exception:
            pass

        try:
            ev_res = (
                opp_service._evidence_repo._client.table("evidence")
                .select("*")
                .eq("source_document_id", str(opp.source_document_id))
                .execute()
            )
            if ev_res.data:
                for row in ev_res.data:
                    evidence_items.append(opp_service._evidence_repo._row_to_entity(row))
        except Exception:
            pass

    # Resolve authoritative title and company
    job_title = resolve_job_title(raw_content, source_url, job_title)
    company = resolve_job_company(raw_content, source_url, company)

    # Check fingerprint if raw_content available
    if raw_content:
        computed_fp = compute_job_input_fingerprint(job_title, company, raw_content)
        if stage_b_record.job_input_fingerprint and computed_fp != stage_b_record.job_input_fingerprint:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Cannot synthesize tailoring: Job description fingerprint changed. Re-evaluation required.",
            )
    else:
        computed_fp = stage_b_record.job_input_fingerprint

    # 7. Construct synthesis input & invoke service
    synthesis_service = TailoringSynthesisService()
    profile = synthesis_service.profile

    try:
        synthesis_service.validate_gating_preconditions(
            opportunity=opp,
            stage_b_assessment=stage_b_record,
            latest_human_review=current_review,
            job_input_fingerprint=computed_fp,
        )
        synthesis_input = TailoringSynthesisInput(
            opportunity_id=opp.id,
            job_title=job_title or "Target Role",
            company_name=company or "Target Company",
            source_document_id=opp.source_document_id,
            raw_job_description=raw_content,
            job_input_fingerprint=computed_fp,
            evidence_items=tuple(evidence_items),
            stage_a_recommendation=opp.recommendation.value,
            stage_a_score=float(opp.opportunity_score),
            stage_b_assessment=stage_b_record,
            human_review_event=current_review,
            candidate_profile=profile,
        )
        synthesis = synthesis_service.synthesize(synthesis_input)
    except TailoringGatingError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Tailoring synthesis error: {exc}",
        )

    # 8. Transform to Response DTO
    bullet_dtos = [
        GroundedBulletDto(
            bullet_text=b.bullet_text,
            target_capability=b.target_capability,
            job_requirement_cited=b.job_requirement_cited,
            job_evidence_id=b.job_evidence_id,
            evidence_state=b.evidence_state.value if hasattr(b.evidence_state, "value") else str(b.evidence_state),
            safety_rationale=b.safety_rationale,
        )
        for b in synthesis.grounded_bullets
    ]

    traceability_dtos = [
        TraceabilityLinkDto(
            job_requirement=t.job_requirement,
            job_evidence_supporting_text=t.job_evidence_supporting_text,
            candidate_fact_source=t.candidate_fact_source,
            match_classification=t.match_classification.value if hasattr(t.match_classification, "value") else str(t.match_classification),
            allowed_claim=t.allowed_claim,
            disallowed_claim=t.disallowed_claim,
        )
        for t in synthesis.traceability_matrix
    ]

    cover_letter_dto = CoverLetterThemesDto(
        salutation=synthesis.cover_letter_themes.salutation,
        opening=synthesis.cover_letter_themes.opening,
        alignment_themes=list(synthesis.cover_letter_themes.alignment_themes),
        closing=synthesis.cover_letter_themes.closing,
    )

    return TailoringPreparationSynthesisResponse(
        synthesis_id=synthesis.synthesis_id,
        opportunity_id=synthesis.opportunity_id,
        candidate_profile_version=synthesis.candidate_profile_version,
        evaluator_version=synthesis.evaluator_version,
        synthesis_version=synthesis.synthesis_version,
        job_input_fingerprint=synthesis.job_input_fingerprint,
        synthesized_at=synthesis.synthesized_at,
        confidence_score=synthesis.confidence_score,
        target_role_archetype=synthesis.target_role_archetype,
        tailored_headline=synthesis.tailored_headline,
        positioning_pitch=synthesis.positioning_pitch,
        professional_summary=synthesis.professional_summary,
        grounded_bullets=bullet_dtos,
        demonstrated_skills=list(synthesis.demonstrated_skills),
        learnable_tool_gaps=list(synthesis.learnable_tool_gaps),
        transferable_competencies=list(synthesis.transferable_competencies),
        hard_blockers=list(synthesis.hard_blockers),
        credential_considerations=list(synthesis.credential_considerations),
        explicit_unknowns=list(synthesis.explicit_unknowns),
        prohibited_claims=list(synthesis.prohibited_claims),
        talking_points=list(synthesis.talking_points),
        likely_interview_questions=list(synthesis.likely_interview_questions),
        candidate_questions_for_employer=list(synthesis.candidate_questions_for_employer),
        cover_letter_themes=cover_letter_dto,
        traceability_matrix=traceability_dtos,
    )


# --- Phase 5B Pipeline Conversion Analytics DTOs ---

class DimensionPerformanceDto(BaseModel):
    dimension_name: str
    dimension_value: str
    total_opportunities: int
    applications: int
    responses: int
    interviews: int
    offers: int
    wins: int
    rejections: int
    no_responses: int
    response_rate: float | None = None
    interview_rate: float | None = None
    offer_rate: float | None = None
    win_rate: float | None = None


class ScoreBandPerformanceDto(BaseModel):
    band_name: str
    min_score: float
    max_score: float
    total_opportunities: int
    applications: int
    responses: int
    interviews: int
    offers: int
    wins: int
    response_rate: float | None = None
    interview_rate: float | None = None
    win_rate: float | None = None


class ConversionFunnelDto(BaseModel):
    total_opportunities: int
    opportunities_reviewed: int
    applications_submitted: int
    responses_received: int
    interviews_held: int
    offers_received: int
    wins_secured: int
    rejections_received: int
    no_responses_recorded: int
    review_rate: float | None = None
    application_rate: float | None = None
    response_rate: float | None = None
    interview_rate: float | None = None
    offer_rate: float | None = None
    win_rate: float | None = None


class PipelineSignalDto(BaseModel):
    signal_type: str
    dimension: str
    key: str
    description: str
    sample_size: int
    reliability: str
    metric_value: float | None = None


class AnalyticsOverviewResponse(BaseModel):
    total_opportunities: int
    funnel: ConversionFunnelDto
    sources: list[DimensionPerformanceDto]
    score_bands: list[ScoreBandPerformanceDto]
    signals: list[PipelineSignalDto]
    evaluated_at: datetime


@app.get(
    "/api/v1/analytics/overview",
    response_model=AnalyticsOverviewResponse,
    tags=["Pipeline Analytics"],
)
def get_analytics_overview(
    outcome_repo: OpportunityOutcomeRepository = Depends(get_opportunity_outcome_repository),
    opp_service: OpportunityPersistenceService = Depends(get_opportunity_persistence_service),
    hist_service: HistoricalOutcomeService = Depends(get_historical_outcome_service),
) -> AnalyticsOverviewResponse:
    """
    Retrieve deterministic aggregated conversion funnel and pipeline analytics.
    Operates strictly on empirical outcome records without using an LLM.
    """
    try:
        outcomes = outcome_repo.list_outcomes()
        opp_count = (
            opp_service.count_opportunities()
            if hasattr(opp_service, "count_opportunities")
            else len(opp_service.get_daily_opportunities())
        )
        total_opps = max(opp_count, len(outcomes))

        metrics = hist_service.calculate_metrics(outcomes)
        report = hist_service.generate_intelligence_report(outcomes)

        reviewed_count = sum(
            1
            for o in outcomes
            if o.current_status not in {
                OutcomeLifecycleStatus.DISCOVERED,
                OutcomeLifecycleStatus.SELECTED,
            }
        )
        if reviewed_count == 0 and metrics.applications_made > 0:
            reviewed_count = metrics.applications_made

        review_rate = round(reviewed_count / total_opps, 4) if total_opps > 0 else None
        app_rate = (
            round(metrics.applications_made / reviewed_count, 4)
            if reviewed_count > 0
            else (round(metrics.applications_made / total_opps, 4) if total_opps > 0 else None)
        )

        funnel_dto = ConversionFunnelDto(
            total_opportunities=total_opps,
            opportunities_reviewed=reviewed_count,
            applications_submitted=metrics.applications_made,
            responses_received=metrics.responses_received,
            interviews_held=metrics.interviews_held,
            offers_received=metrics.offers_received,
            wins_secured=metrics.wins_secured,
            rejections_received=metrics.rejections_received,
            no_responses_recorded=metrics.no_responses_recorded,
            review_rate=review_rate,
            application_rate=app_rate,
            response_rate=metrics.overall_response_rate,
            interview_rate=metrics.overall_interview_rate,
            offer_rate=metrics.overall_offer_rate,
            win_rate=metrics.overall_win_rate,
        )

        sources_dto = [
            DimensionPerformanceDto(
                dimension_name=s.dimension_name,
                dimension_value=s.dimension_value,
                total_opportunities=s.total_opportunities,
                applications=s.applications,
                responses=s.responses,
                interviews=s.interviews,
                offers=s.offers,
                wins=s.wins,
                rejections=s.rejections,
                no_responses=s.no_responses,
                response_rate=s.response_rate,
                interview_rate=s.interview_rate,
                offer_rate=s.offer_rate,
                win_rate=s.win_rate,
            )
            for s in metrics.sources
        ]

        score_bands_dto = [
            ScoreBandPerformanceDto(
                band_name=sb.band_name,
                min_score=sb.min_score,
                max_score=sb.max_score,
                total_opportunities=sb.total_opportunities,
                applications=sb.applications,
                responses=sb.responses,
                interviews=sb.interviews,
                offers=sb.offers,
                wins=sb.wins,
                response_rate=sb.response_rate,
                interview_rate=sb.interview_rate,
                win_rate=sb.win_rate,
            )
            for sb in metrics.score_bands
        ]

        signals_dto = [
            PipelineSignalDto(
                signal_type=sig.signal_type,
                dimension=sig.dimension,
                key=sig.key,
                description=sig.description,
                sample_size=sig.sample_size,
                reliability=sig.reliability.value,
                metric_value=sig.metric_value,
            )
            for sig in report.signals
        ]

        return AnalyticsOverviewResponse(
            total_opportunities=total_opps,
            funnel=funnel_dto,
            sources=sources_dto,
            score_bands=score_bands_dto,
            signals=signals_dto,
            evaluated_at=datetime.now(timezone.utc),
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to generate analytics overview: {exc}",
        ) from exc


# ---------------------------------------------------------------------------
# Phase 6B: All Jobs Search, Browse & Unified Dossier Endpoints
# ---------------------------------------------------------------------------

class OpportunitySummaryItemDto(BaseModel):
    id: UUID
    opportunity_id: UUID | None = None
    source_document_id: UUID
    job_title: str
    company: str
    source: str
    source_url: str
    location: str | None = None
    remote_status: str | None = None
    queue_position: int | None = None
    priority_rank: int | None = None
    global_priority_rank: int | None = None
    status: str
    recommendation: str | None = None
    stage_a_recommendation: str
    stage_a_score: float
    stage_a_priority: str
    stage_b: dict[str, Any] | None = None
    stage_b_recommendation: str | None = None
    stage_b_score: float | None = None
    stage_b_is_stale: bool = False
    human_review: dict[str, Any] | None = None
    human_review_decision: str | None = None
    human_review_state: str = "UNREVIEWED"
    evaluated_at: datetime | None = None
    created_at: datetime | None = None


class PaginatedOpportunityListResponse(BaseModel):
    items: list[OpportunitySummaryItemDto]
    total: int
    total_count: int
    page: int
    page_size: int
    total_pages: int
    has_next: bool
    has_prev: bool


class StageADossierDto(BaseModel):
    recommendation: str
    opportunity_score: float
    priority: str
    recommendation_confidence: float
    status: str
    evaluated_at: datetime | None = None
    supporting_evidence: list[dict[str, Any]] = []


class StageBDossierDto(BaseModel):
    id: UUID
    recommendation: str
    suitability_score: float
    confidence: float
    candidate_profile_version: str
    evaluator_version: str
    job_input_fingerprint: str
    is_stale: bool = False
    stale_reason: str | None = None
    badges: list[str] = []
    positive_highlights: list[str] = []
    critical_blockers: list[str] = []
    review_reasons: list[str] = []
    summary: str
    assessed_at: datetime | None = None
    dimensions: list[StageBDimensionProjection] = []


class HumanReviewDossierDto(BaseModel):
    current_decision: str | None = None
    state: str = "UNREVIEWED"
    sub_status: str | None = None
    decision_reason: str | None = None
    notes: str | None = None
    reviewer_identity: str | None = None
    decided_at: datetime | None = None
    history: list[HumanReviewItemResponse] = []


class TailoringGateDossierDto(BaseModel):
    is_available: bool
    reason: str


class OpportunityDossierResponse(BaseModel):
    id: UUID
    opportunity_id: UUID | None = None
    source_document_id: UUID
    job_title: str
    company: str
    source: str
    source_url: str
    raw_description: str
    location: str | None = None
    remote_status: str | None = None
    salary: str | None = None
    queue_position: int | None = None
    priority_rank: int | None = None
    global_priority_rank: int | None = None
    status: str
    posted_at: datetime | None = None
    collected_at: datetime | None = None
    stage_a: StageADossierDto
    stage_b: StageBDossierDto | None = None
    human_review: HumanReviewDossierDto
    tailoring: TailoringGateDossierDto


@app.get(
    "/api/v1/opportunities",
    response_model=PaginatedOpportunityListResponse,
    tags=["All Leads"],
)
def list_all_opportunities(
    page: int = Query(1, ge=1, description="1-based page index"),
    page_size: int = Query(25, ge=1, le=100, description="Records per page (default 25, max 100)"),
    q: str | None = Query(None, description="Case-insensitive search across lead title, brokerage/company, source, and URL"),
    stage_a: str | None = Query(None, description="Filter by Stage A recommendation (apply, review, skip, all)"),
    stage_b: str | None = Query(None, description="Filter by Stage B suitability state (has_assessment, no_assessment, strong_fit, good_fit, review, disqualified, all)"),
    human_review: str | None = Query(None, description="Filter by human review decision (unreviewed, yes, maybe, no, all)"),
    sort: str | None = Query("priority_desc", description="Sort order: priority_desc, score_desc, newest, oldest, queue_first"),
    opp_repo: OpportunityRepository = Depends(get_opportunity_repository),
    suitability_repo: CandidateSuitabilityRepository = Depends(get_candidate_suitability_repository),
    human_review_repo: HumanOpportunityReviewRepository = Depends(get_human_review_repository),
):
    """
    Paginated inventory of all stored real estate lead opportunities.
    Provides server-side search, filtering, and deterministic ordering across the entire stored lead universe.
    Zero database mutations; read-only projection.
    """
    bounded_page = max(1, page)
    bounded_size = max(1, min(100, page_size))
    offset = (bounded_page - 1) * bounded_size

    matching_doc_ids: list[str] | None = None
    include_opp_ids: list[str] | None = None
    exclude_opp_ids: list[str] | None = None

    client = opp_repo._client if hasattr(opp_repo, "_client") else None

    # 1. Search Query Handling (title, company, source, URL)
    if q and q.strip() and client:
        search_term = f"%{q.strip()}%"
        try:
            found_docs = execute_with_retry(
                lambda: (
                    client.table("raw_documents")
                    .select("id")
                    .or_(f"source_url.ilike.{search_term},source.ilike.{search_term},raw_content.ilike.{search_term}")
                    .execute()
                )
            )
            found_ev = execute_with_retry(
                lambda: (
                    client.table("evidence")
                    .select("source_document_id")
                    .ilike("value", search_term)
                    .execute()
                )
            )
            doc_ids_set = set()
            if found_docs.data:
                doc_ids_set.update(str(r["id"]) for r in found_docs.data)
            if found_ev.data:
                doc_ids_set.update(str(r["source_document_id"]) for r in found_ev.data)
            matching_doc_ids = list(doc_ids_set)
        except Exception:
            matching_doc_ids = []

        if len(matching_doc_ids) == 0:
            return PaginatedOpportunityListResponse(
                items=[],
                total=0,
                total_count=0,
                page=bounded_page,
                page_size=bounded_size,
                total_pages=0,
                has_next=False,
                has_prev=False,
            )

    # 2. Stage B State Filtering
    if stage_b and stage_b.lower() != "all" and client:
        sb_val = stage_b.lower().strip()
        try:
            if sb_val == "has_assessment":
                res = client.table("candidate_suitability_assessments").select("opportunity_id").execute()
                include_opp_ids = list(set(str(r["opportunity_id"]) for r in (res.data or [])))
            elif sb_val == "no_assessment":
                res = client.table("candidate_suitability_assessments").select("opportunity_id").execute()
                exclude_opp_ids = list(set(str(r["opportunity_id"]) for r in (res.data or [])))
            elif sb_val in ("strong_fit", "good_fit", "review", "disqualified"):
                res = client.table("candidate_suitability_assessments").select("opportunity_id").eq("recommendation", sb_val).execute()
                include_opp_ids = list(set(str(r["opportunity_id"]) for r in (res.data or [])))
        except Exception:
            pass

    # 3. Human Review State Filtering
    if human_review and human_review.lower() != "all" and client:
        hr_val = human_review.lower().strip()
        try:
            if hr_val == "unreviewed":
                res = client.table("human_opportunity_reviews").select("opportunity_id").execute()
                reviewed_ids = list(set(str(r["opportunity_id"]) for r in (res.data or [])))
                if exclude_opp_ids is None:
                    exclude_opp_ids = reviewed_ids
                else:
                    exclude_opp_ids = list(set(exclude_opp_ids + reviewed_ids))
            elif hr_val in ("yes", "maybe", "no"):
                res = client.table("human_opportunity_reviews").select("opportunity_id").eq("decision", hr_val).execute()
                hr_matching = list(set(str(r["opportunity_id"]) for r in (res.data or [])))
                if include_opp_ids is None:
                    include_opp_ids = hr_matching
                else:
                    include_opp_ids = [oid for oid in include_opp_ids if oid in hr_matching]
        except Exception:
            pass

    # 4. Query Paginated Opportunities
    opportunities, total_count = opp_repo.list_all(
        offset=offset,
        limit=bounded_size,
        stage_a=stage_a,
        source_doc_ids=matching_doc_ids,
        include_opp_ids=include_opp_ids,
        exclude_opp_ids=exclude_opp_ids,
        sort=sort,
    )

    if not opportunities:
        total_pages = (total_count + bounded_size - 1) // bounded_size if total_count > 0 else 0
        return PaginatedOpportunityListResponse(
            items=[],
            total=total_count,
            total_count=total_count,
            page=bounded_page,
            page_size=bounded_size,
            total_pages=total_pages,
            has_next=False,
            has_prev=bounded_page > 1,
        )

    # 5. Batch Prefetch Metadata for Opportunities on the Page
    opp_ids_str = [str(o.id) for o in opportunities]
    doc_ids_str = list(set(str(o.source_document_id) for o in opportunities))

    docs_by_id: dict[str, Any] = {}
    ev_by_doc: dict[str, list[dict[str, Any]]] = {}
    assessments_by_opp: dict[str, Any] = {}
    reviews_by_opp: dict[str, Any] = {}

    if client:
        try:
            doc_res = execute_with_retry(
                lambda: (
                    client.table("raw_documents")
                    .select("id, source, source_url, raw_content, collected_at")
                    .in_("id", doc_ids_str)
                    .execute()
                )
            )
            for r in (doc_res.data or []):
                docs_by_id[str(r["id"])] = r
        except Exception:
            pass

        try:
            ev_res = execute_with_retry(
                lambda: (
                    client.table("evidence")
                    .select("source_document_id, category, value")
                    .in_("source_document_id", doc_ids_str)
                    .execute()
                )
            )
            for r in (ev_res.data or []):
                dk = str(r["source_document_id"])
                ev_by_doc.setdefault(dk, []).append(r)
        except Exception:
            pass

        try:
            ass_res = execute_with_retry(
                lambda: (
                    client.table("candidate_suitability_assessments")
                    .select("*")
                    .in_("opportunity_id", opp_ids_str)
                    .order("assessed_at", desc=True)
                    .execute()
                )
            )
            for r in (ass_res.data or []):
                k = str(r["opportunity_id"])
                if k not in assessments_by_opp:
                    assessments_by_opp[k] = suitability_repo._row_to_entity(r)
        except Exception:
            pass

        try:
            rev_res = execute_with_retry(
                lambda: (
                    client.table("human_opportunity_reviews")
                    .select("*")
                    .in_("opportunity_id", opp_ids_str)
                    .order("decided_at", desc=True)
                    .execute()
                )
            )
            for r in (rev_res.data or []):
                k = str(r["opportunity_id"])
                if k not in reviews_by_opp:
                    reviews_by_opp[k] = human_review_repo._row_to_entity(r)
        except Exception:
            pass

    # 6. Transform to Summary Items
    items: list[OpportunitySummaryItemDto] = []
    for idx, opp in enumerate(opportunities):
        opp_k = str(opp.id)
        doc_k = str(opp.source_document_id)
        raw_doc = docs_by_id.get(doc_k, {})
        doc_evs = ev_by_doc.get(doc_k, [])
        content = raw_doc.get("raw_content") or ""
        src_url = raw_doc.get("source_url") or ""
        source_name = raw_doc.get("source") or "Job Board"

        ev_title = next((str(e["value"]).strip() for e in doc_evs if e.get("category") == "job_title" and e.get("value")), None)
        ev_company = next((str(e["value"]).strip() for e in doc_evs if e.get("category") == "company" and e.get("value")), None)
        loc_vals = [str(e["value"]).strip() for e in doc_evs if e.get("category") == "location" and e.get("value")]
        location_str = ", ".join(dict.fromkeys(loc_vals)) if loc_vals else None
        remote_ev = next((str(e["value"]).strip() for e in doc_evs if e.get("category") == "remote_policy" and e.get("value")), None)

        job_title = resolve_job_title(content, src_url, ev_title)
        company = resolve_job_company(content, src_url, ev_company)

        assessment = assessments_by_opp.get(opp_k)
        stage_b_rec = None
        stage_b_score = None
        stage_b_is_stale = False
        if assessment is not None:
            stage_b_rec = assessment.recommendation.value if hasattr(assessment.recommendation, "value") else str(assessment.recommendation)
            stage_b_score = assessment.suitability_score
            current_fp = compute_job_input_fingerprint(job_title, company, content)
            stage_b_is_stale = (current_fp != assessment.job_input_fingerprint)

        curr_rev = reviews_by_opp.get(opp_k)
        hr_decision = None
        hr_state = "UNREVIEWED"
        if curr_rev is not None:
            hr_decision = curr_rev.decision.value
            if curr_rev.decision == HumanDecision.YES:
                hr_state = "APPROVED_FOR_TAILORING"
            elif curr_rev.decision == HumanDecision.NO:
                hr_state = "DISQUALIFIED"
            else:
                hr_state = "MAYBE"

        global_priority_rank = offset + idx + 1

        items.append(
            OpportunitySummaryItemDto(
                id=opp.id,
                opportunity_id=opp.id,
                source_document_id=opp.source_document_id,
                job_title=job_title,
                company=company,
                source=source_name,
                source_url=src_url,
                location=location_str,
                remote_status=remote_ev,
                queue_position=opp.queue_position,
                priority_rank=global_priority_rank,
                global_priority_rank=global_priority_rank,
                status=opp.status.value,
                recommendation=opp.recommendation.value,
                stage_a_recommendation=opp.recommendation.value,
                stage_a_score=opp.opportunity_score,
                stage_a_priority=opp.priority.value,
                stage_b={"recommendation": stage_b_rec, "suitability_score": stage_b_score, "is_stale": stage_b_is_stale} if stage_b_rec else None,
                stage_b_recommendation=stage_b_rec,
                stage_b_score=stage_b_score,
                stage_b_is_stale=stage_b_is_stale,
                human_review={"current_decision": hr_decision, "decision": hr_decision, "sub_status": curr_rev.sub_status.value if curr_rev else None} if hr_decision else None,
                human_review_decision=hr_decision,
                human_review_state=hr_state,
                evaluated_at=opp.evaluated_at,
                created_at=opp.created_at,
            )
        )

    total_pages = (total_count + bounded_size - 1) // bounded_size if total_count > 0 else 0

    return PaginatedOpportunityListResponse(
        items=items,
        total=total_count,
        total_count=total_count,
        page=bounded_page,
        page_size=bounded_size,
        total_pages=total_pages,
        has_next=bounded_page < total_pages,
        has_prev=bounded_page > 1,
    )


@app.get(
    "/api/v1/opportunities/{opportunity_id}/dossier",
    response_model=OpportunityDossierResponse,
    tags=["All Leads"],
)
def get_opportunity_dossier(
    opportunity_id: UUID,
    opp_repo: OpportunityRepository = Depends(get_opportunity_repository),
    suitability_repo: CandidateSuitabilityRepository = Depends(get_candidate_suitability_repository),
    human_review_repo: HumanOpportunityReviewRepository = Depends(get_human_review_repository),
) -> OpportunityDossierResponse:
    """
    Retrieve unified read-only dossier for any real estate lead opportunity (both in and outside Top 25).
    Zero persistence side effects; no automatic evaluation; read-only.
    """
    opp = opp_repo.get_by_id(opportunity_id)
    if opp is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Opportunity {opportunity_id} not found in repository.",
        )

    client = opp_repo._client if hasattr(opp_repo, "_client") else None

    # 1. Fetch Document Content
    content = ""
    source_url = ""
    source_name = "Job Board"
    collected_at = None
    if client and opp.source_document_id:
        try:
            doc_res = (
                client.table("raw_documents")
                .select("raw_content, source_url, source, collected_at")
                .eq("id", str(opp.source_document_id))
                .limit(1)
                .execute()
            )
            if doc_res.data:
                d = doc_res.data[0]
                content = d.get("raw_content") or ""
                source_url = d.get("source_url") or ""
                source_name = d.get("source") or "Job Board"
                if d.get("collected_at"):
                    try:
                        collected_at = datetime.fromisoformat(str(d["collected_at"]).replace("Z", "+00:00"))
                    except Exception:
                        pass
        except Exception:
            pass

    job_title = resolve_job_title(content, source_url, None)
    company = resolve_job_company(content, source_url, None)

    # 2. Fetch Evidence
    evidence_items: list[dict[str, Any]] = []
    location = None
    remote_status = None
    salary = None
    if client:
        try:
            ev_res = (
                client.table("evidence")
                .select("id, category, value")
                .eq("source_document_id", str(opp.source_document_id))
                .execute()
            )
            for r in (ev_res.data or []):
                cat = r.get("category", "")
                val = r.get("value", "")
                evidence_items.append({"category": cat, "value": val})
                if cat == "location" and not location:
                    location = val
                elif cat == "remote_policy" and not remote_status:
                    remote_status = val
                elif cat == "salary" and not salary:
                    salary = val
        except Exception:
            pass

    # Extract metadata from header lines if evidence was sparse
    for line in content.splitlines()[:10]:
        l_lower = line.lower()
        if "location:" in l_lower and not location:
            location = line.split(":", 1)[1].strip()
        elif "employment type:" in l_lower and not remote_status:
            remote_status = line.split(":", 1)[1].strip()

    # 3. Construct Stage A Section
    stage_a_section = StageADossierDto(
        recommendation=opp.recommendation.value,
        opportunity_score=opp.opportunity_score,
        priority=opp.priority.value,
        recommendation_confidence=opp.recommendation_confidence,
        status=opp.status.value,
        evaluated_at=opp.evaluated_at,
        supporting_evidence=evidence_items,
    )

    # 4. Construct Stage B Section (None if unassessed)
    assessment = None
    try:
        assessment = suitability_repo.get_current_assessment(opp.id)
    except Exception:
        assessment = None

    stage_b_section = None
    stage_b_is_stale = False
    if assessment is not None:
        current_fp = compute_job_input_fingerprint(job_title, company, content)
        is_stale = (current_fp != assessment.job_input_fingerprint)
        stage_b_is_stale = is_stale
        stale_reason = "JOB_CONTENT_CHANGED" if is_stale else None

        dims = [
            StageBDimensionProjection(
                dimension=(
                    getattr(d, "dimension_code", None)
                    or getattr(d, "dimension_name", None)
                    or (d.dimension.value if hasattr(d, "dimension") and hasattr(d.dimension, "value") else str(getattr(d, "dimension", "unknown")))
                ),
                score=d.score,
                weight=d.weight,
                evidence_state=d.evidence_state.value if hasattr(d.evidence_state, "value") else str(d.evidence_state),
                summary=d.summary,
            )
            for d in getattr(assessment, "dimensions", ())
        ]

        stage_b_section = StageBDossierDto(
            id=assessment.id,
            recommendation=assessment.recommendation.value if hasattr(assessment.recommendation, "value") else str(assessment.recommendation),
            suitability_score=assessment.suitability_score,
            confidence=assessment.confidence,
            candidate_profile_version=assessment.candidate_profile_version,
            evaluator_version=assessment.evaluator_version,
            job_input_fingerprint=assessment.job_input_fingerprint,
            is_stale=is_stale,
            stale_reason=stale_reason,
            badges=list(getattr(assessment, "badges", ())),
            positive_highlights=list(getattr(assessment, "positive_highlights", ())),
            critical_blockers=list(getattr(assessment, "critical_blockers", ())),
            review_reasons=list(getattr(assessment, "review_reasons", ())),
            summary=assessment.summary,
            assessed_at=assessment.assessed_at,
            dimensions=dims,
        )

    # 5. Construct Human Review Section
    current_rev = None
    history_revs = []
    try:
        current_rev = human_review_repo.get_current_decision(opp.id)
        history_revs = human_review_repo.get_decision_history(opp.id)
    except Exception:
        pass

    if current_rev is not None:
        if current_rev.decision == HumanDecision.YES:
            hr_state = "APPROVED_FOR_TAILORING"
        elif current_rev.decision == HumanDecision.NO:
            hr_state = "DISQUALIFIED"
        else:
            hr_state = "MAYBE"

        history_dtos = [_to_human_review_item_response(h) for h in history_revs]

        human_review_section = HumanReviewDossierDto(
            current_decision=current_rev.decision.value,
            state=hr_state,
            sub_status=current_rev.sub_status.value,
            decision_reason=current_rev.decision_reason,
            notes=current_rev.notes,
            reviewer_identity=current_rev.reviewer_identity,
            decided_at=current_rev.decided_at,
            history=history_dtos,
        )
    else:
        human_review_section = HumanReviewDossierDto(
            current_decision=None,
            state="UNREVIEWED",
            sub_status=None,
            decision_reason=None,
            notes=None,
            reviewer_identity=None,
            decided_at=None,
            history=[],
        )

    # 6. Evaluate Tailoring Availability Gate
    tailoring_available = False
    tailoring_reason = ""

    if opp.recommendation not in (Recommendation.APPLY, Recommendation.REVIEW):
        tailoring_reason = f"Locked: Stage A recommendation is {opp.recommendation.value.upper()}. Tailoring is authorized only for APPLY or REVIEW."
    elif current_rev is None:
        tailoring_reason = "Locked: Opportunity is UNREVIEWED. Explicit Human YES required."
    elif current_rev.decision != HumanDecision.YES:
        tailoring_reason = f"Locked: Human Decision is {current_rev.decision.value.upper()}. Explicit Human YES required."
    elif current_rev.sub_status != HumanDecisionSubStatus.READY_FOR_TAILORING:
        tailoring_reason = f"Locked: Human review sub-status is {current_rev.sub_status.value}. Requires READY_FOR_TAILORING."
    elif assessment is None:
        tailoring_reason = "Locked: Stage B candidate suitability assessment is missing."
    elif stage_b_is_stale:
        tailoring_reason = "Locked: Stage B suitability assessment is stale (job content changed). Re-evaluation required."
    else:
        tailoring_available = True
        tailoring_reason = "Available: Opportunity approved with Human YES and ready_for_tailoring."

    tailoring_section = TailoringGateDossierDto(
        is_available=tailoring_available,
        reason=tailoring_reason,
    )

    return OpportunityDossierResponse(
        id=opp.id,
        opportunity_id=opp.id,
        source_document_id=opp.source_document_id,
        job_title=job_title,
        company=company,
        source=source_name,
        source_url=source_url,
        raw_description=content,
        location=location,
        remote_status=remote_status,
        salary=salary,
        queue_position=opp.queue_position,
        priority_rank=opp.queue_position,
        global_priority_rank=opp.queue_position,  # Preserves queue position when in Top 25
        status=opp.status.value,
        posted_at=opp.evaluated_at,
        collected_at=collected_at,
        stage_a=stage_a_section,
        stage_b=stage_b_section,
        human_review=human_review_section,
        tailoring=tailoring_section,
    )


class LeadIngestRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    source: str = "n8n"
    raw_content: str | None = None
    source_url: str | None = None
    document_type: str = "email"
    collected_at: datetime | None = None
    subject: str | None = None
    sender: str | None = None
    # Optional raw Gmail / n8n fields so workflows can skip flaky "Get a message" nodes
    payload: dict[str, Any] | None = None
    text: str | None = None
    textPlain: str | None = None
    snippet: str | None = None


def _decode_base64url(data: str) -> str:
    """Safely decode Gmail URL-safe base64 data with missing padding."""
    cleaned = data.strip()
    if not cleaned:
        return ""
    padded = cleaned + "=" * ((4 - len(cleaned) % 4) % 4)
    try:
        return base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8", errors="replace")
    except Exception:
        return ""


def _strip_html_to_text(raw_html: str) -> str:
    """Convert HTML email body into line-preserving plain text for extraction."""
    text = re.sub(r"(?is)<(script|style)\b[^>]*>.*?</\1>", " ", raw_html)
    text = re.sub(r"(?i)<br\s*/?>", "\n", text)
    text = re.sub(r"(?i)</(?:p|div|tr|li|h[1-6]|blockquote)>", "\n", text)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    text = html.unescape(text)
    cleaned_lines = [re.sub(r"[ \t\r\f\v]+", " ", line).strip() for line in text.splitlines()]
    compact = "\n".join(line for line in cleaned_lines if line)
    return compact.strip()


def _extract_gmail_header(payload: dict[str, Any] | None, header_name: str) -> str | None:
    """Read a named header (case-insensitive) from a Gmail message payload dict."""
    if not isinstance(payload, dict):
        return None
    headers = payload.get("headers")
    if not isinstance(headers, list):
        return None
    target = header_name.lower()
    for header in headers:
        if isinstance(header, dict) and str(header.get("name", "")).lower() == target:
            val = header.get("value")
            if isinstance(val, str) and val.strip():
                return val.strip()
    return None


def _collect_gmail_payload_texts(part: dict[str, Any], plain_parts: list[str], html_parts: list[str]) -> None:
    """Recursively traverse Gmail payload/parts tree collecting decoded text/plain and text/html bodies."""
    mime_type = str(part.get("mimeType") or "").lower()
    body = part.get("body")
    if isinstance(body, dict):
        data = body.get("data")
        if isinstance(data, str) and data.strip():
            decoded = _decode_base64url(data)
            if decoded.strip():
                if mime_type == "text/plain" or (not mime_type and not part.get("parts")):
                    plain_parts.append(decoded.strip())
                elif mime_type == "text/html":
                    stripped = _strip_html_to_text(decoded)
                    if stripped:
                        html_parts.append(stripped)

    sub_parts = part.get("parts")
    if isinstance(sub_parts, list):
        for sub_part in sub_parts:
            if isinstance(sub_part, dict):
                _collect_gmail_payload_texts(sub_part, plain_parts, html_parts)


def _decode_gmail_payload(payload: dict[str, Any] | None) -> str:
    """Extract best plain-text body from a raw Gmail payload object."""
    if not isinstance(payload, dict):
        return ""
    plain_parts: list[str] = []
    html_parts: list[str] = []
    _collect_gmail_payload_texts(payload, plain_parts, html_parts)
    if plain_parts:
        return "\n\n".join(plain_parts).strip()
    if html_parts:
        return "\n\n".join(html_parts).strip()
    return ""


def _resolve_lead_body(request: LeadIngestRequest) -> str:
    """
    Resolve lead text with priority:
    1. Decoded Gmail payload.parts / payload.body (text/plain, then stripped text/html)
    2. raw_content
    3. text
    4. textPlain
    5. snippet
    """
    decoded_payload = _decode_gmail_payload(request.payload)
    if decoded_payload:
        return decoded_payload

    for candidate in (request.raw_content, request.text, request.textPlain, request.snippet):
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip()

    return ""


class LeadIngestResponse(ExtractedRealEstateLead):
    """Response returned by POST /api/v1/leads/ingest with persistence metadata and extracted lead fields."""

    document_id: UUID
    opportunity_id: UUID
    document_type: str
    evidence_count: int
    status: str


real_estate_lead_extractor = RealEstateLeadExtractor()


def _resolve_ingest_source_type(source: str) -> SourceType:
    """Map external source labels such as 'n8n' to valid RawDocument SourceType enum values."""
    normalized = (source or "").strip().lower()
    try:
        return SourceType(normalized)
    except ValueError:
        return SourceType.MANUAL


def _normalize_lead_priority(priority: PriorityTier) -> LeadPriority:
    """Map internal PriorityTier (including disqualified) onto high | medium | low."""
    if priority == PriorityTier.HIGH:
        return "high"
    if priority == PriorityTier.MEDIUM:
        return "medium"
    return "low"


@app.post(
    "/api/v1/leads/ingest",
    response_model=LeadIngestResponse,
    tags=["All Leads"],
    summary="Ingest, extract structured real-estate fields, and score a lead",
)
def ingest_real_estate_lead(
    request: LeadIngestRequest,
    persistence_service: DocumentPersistenceService = Depends(get_persistence_service),
    opp_repo: OpportunityRepository = Depends(get_opportunity_repository),
) -> LeadIngestResponse:
    """
    Single-call real-estate lead intake endpoint for n8n workflows and batch scripts.

    Decodes raw Gmail base64url payload.parts when provided (falling back to raw_content,
    text, textPlain, snippet), persists or deduplicates the RawDocument, extracts structured
    real-estate fields (intent, BHK, INR budget, Mira Road micro-markets, timeline,
    contact_name, contact_phone, contact_email, property_address) alongside separate
    Evidence rows, scores under ApplicationScope.real_estate(), and persists Opportunity.
    """
    try:
        doc_type = DocumentType(request.document_type.strip().lower())
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Unsupported document_type '{request.document_type}'.",
        ) from exc

    body_text = _resolve_lead_body(request)
    if not body_text:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Lead content must not be empty (provide payload, raw_content, text, textPlain, or snippet).",
        )

    subject = (
        request.subject.strip()
        if isinstance(request.subject, str) and request.subject.strip()
        else _extract_gmail_header(request.payload, "Subject")
    )
    sender = (
        request.sender.strip()
        if isinstance(request.sender, str) and request.sender.strip()
        else _extract_gmail_header(request.payload, "From")
    )

    combined_content = "\n\n".join(
        part.strip()
        for part in (subject or "", body_text)
        if part and part.strip()
    )

    document = RawDocument(
        source=_resolve_ingest_source_type(request.source),
        document_type=doc_type,
        raw_content=combined_content,
        source_url=request.source_url,
        collected_at=request.collected_at or datetime.now(timezone.utc),
    )

    lead_fields = real_estate_lead_extractor.extract_fields(
        body_text,
        subject=subject,
        sender=sender,
    )
    base_evidence = extractor.extract(document)
    supplemental_evidence = real_estate_lead_extractor.build_supplemental_evidence(
        document=document,
        extracted_fields=lead_fields,
        existing_evidence=base_evidence,
    )
    extracted_evidence = [*base_evidence, *supplemental_evidence]

    try:
        persisted = persistence_service.persist_document_with_evidence(
            document=document,
            evidence=extracted_evidence,
        )
        persisted_doc = persisted.document
        persisted_evidence = list(persisted.evidence)
        if persisted.is_duplicate:
            existing_bundle = persistence_service.get_document_with_evidence(persisted_doc.id)
            if existing_bundle is not None:
                persisted_evidence = list(existing_bundle.evidence)
    except RepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to persist real-estate lead document: {exc}",
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc

    scope = ApplicationScope.real_estate()
    eval_res = DeterministicApplicationScopeEvaluator().evaluate(scope, persisted_evidence)
    score_res = OpportunityScoringService().score(
        scope=scope,
        deterministic_result=eval_res,
        evidence=persisted_evidence,
    )
    rec_res = OpportunityRecommendationService().recommend(
        scope=scope,
        deterministic_result=eval_res,
        score_result=score_res,
        evidence=persisted_evidence,
    )

    try:
        existing_opps = opp_repo.get_by_source_document_id(persisted_doc.id)
        if existing_opps:
            saved_opp = opp_repo.update_evaluation_fields(
                opportunity_id=existing_opps[0].id,
                recommendation=rec_res.recommendation,
                opportunity_score=score_res.overall_score,
                priority=score_res.priority,
                recommendation_confidence=rec_res.confidence,
                evaluated_at=datetime.now(timezone.utc),
            )
            if saved_opp is None:
                saved_opp = existing_opps[0]
        else:
            saved_opp = opp_repo.save(
                Opportunity(
                    source_document_id=persisted_doc.id,
                    status=PipelineStatus.EVALUATED,
                    recommendation=rec_res.recommendation,
                    opportunity_score=score_res.overall_score,
                    priority=score_res.priority,
                    recommendation_confidence=rec_res.confidence,
                )
            )
    except RepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to persist real-estate lead opportunity: {exc}",
        ) from exc

    # Prefer freshly extracted micro-markets; fall back to persisted location evidence for duplicates
    location_area = lead_fields.get("location_area")
    if not location_area:
        loc_vals = [
            e.value.strip()
            for e in persisted_evidence
            if e.category.value == "location" and e.value and e.value.strip()
        ]
        location_area = ", ".join(dict.fromkeys(loc_vals)) if loc_vals else None

    return LeadIngestResponse(
        document_id=persisted_doc.id,
        opportunity_id=saved_opp.id,
        document_type=persisted_doc.document_type.value,
        evidence_count=len(persisted_evidence),
        status=saved_opp.status.value,
        intent=lead_fields["intent"],  # type: ignore[arg-type]
        bhk=lead_fields["bhk"],  # type: ignore[arg-type]
        budget_text=lead_fields["budget_text"],  # type: ignore[arg-type]
        budget_min_inr=lead_fields["budget_min_inr"],  # type: ignore[arg-type]
        budget_max_inr=lead_fields["budget_max_inr"],  # type: ignore[arg-type]
        location_area=location_area,  # type: ignore[arg-type]
        timeline=lead_fields["timeline"],  # type: ignore[arg-type]
        contact_name=lead_fields["contact_name"],  # type: ignore[arg-type]
        contact_phone=lead_fields["contact_phone"],  # type: ignore[arg-type]
        contact_email=lead_fields["contact_email"],  # type: ignore[arg-type]
        property_address=lead_fields["property_address"],  # type: ignore[arg-type]
        stage_a_score=saved_opp.opportunity_score,
        stage_a_priority=_normalize_lead_priority(saved_opp.priority),
        recommendation=saved_opp.recommendation.value,
    )


# --- Mount Frontend Static Files ---
_frontend_dir = Path(__file__).resolve().parent.parent / "frontend"
if _frontend_dir.exists() and _frontend_dir.is_dir():
    app.mount("/", StaticFiles(directory=str(_frontend_dir), html=True), name="frontend")

