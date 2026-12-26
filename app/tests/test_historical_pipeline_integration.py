from datetime import datetime, timezone
from uuid import uuid4

import pytest

from app.domain.application_scope import (
    ApplicationScope,
    CompensationConstraint,
    LocationType,
    PriorityStrategy,
    WorkArrangement,
)
from app.domain.evidence import Evidence, EvidenceCategory
from app.domain.historical_intelligence import ReliabilityLevel
from app.domain.opportunity import Opportunity, PipelineStatus
from app.domain.opportunity_outcome import (
    OpportunityOutcome,
    OutcomeDecisionSnapshot,
    OutcomeEvent,
    OutcomeEventType,
    OutcomeLifecycleStatus,
)
from app.domain.opportunity_recommendation import Recommendation
from app.domain.opportunity_score import PriorityTier
from app.domain.raw_document import DocumentType, RawDocument, SourceType
from app.services.application_scope_evaluator import (
    DeterministicApplicationScopeEvaluator,
    EvaluationStatus,
)
from app.services.historical_intelligence_provider import (
    DeterministicHistoricalIntelligenceProvider,
)
from app.services.historical_outcome_service import HistoricalOutcomeService
from app.services.opportunity_pipeline import EvaluatedOpportunity, OpportunityPipelineService
from app.services.opportunity_recommendation import OpportunityRecommendationService
from app.services.opportunity_scoring import OpportunityScoringService


def test_full_pipeline_to_historical_outcome_lifecycle():
    # 1. Raw Document & Evidence (Authoritative Facts)
    doc_id = uuid4()
    doc = RawDocument(
        id=doc_id,
        source=SourceType.LINKEDIN,
        document_type=DocumentType.JOB_POSTING,
        raw_content="Looking for Senior Python Developer, $120/hr, fully remote contract.",
    )

    ev_arr = Evidence(
        source_document_id=doc_id,
        category=EvidenceCategory.EMPLOYMENT_TYPE,
        value="contract",
        supporting_text="contract",
    )
    ev_loc = Evidence(
        source_document_id=doc_id,
        category=EvidenceCategory.REMOTE_POLICY,
        value="remote",
        supporting_text="fully remote",
    )
    ev_comp = Evidence(
        source_document_id=doc_id,
        category=EvidenceCategory.SALARY,
        value="120/hr",
        supporting_text="$120/hr",
    )
    ev_skill = Evidence(
        source_document_id=doc_id,
        category=EvidenceCategory.SKILL,
        value="python",
        supporting_text="Senior Python Developer",
    )
    ev_list = [ev_arr, ev_loc, ev_comp, ev_skill]

    # 2. ApplicationScope (Authoritative User Hard Constraints)
    scope = ApplicationScope(
        accepted_arrangements=frozenset({WorkArrangement.CONTRACT, WorkArrangement.PERMANENT}),
        accepted_locations=frozenset({LocationType.REMOTE}),
        compensation=CompensationConstraint(min_hourly_rate=80.0),
        daily_opportunity_target=5,
        minimum_match_score=80.0,
        priority_strategy=PriorityStrategy.BALANCED,
    )

    # 3. Deterministic ApplicationScope Evaluation
    evaluator = DeterministicApplicationScopeEvaluator()
    eval_res = evaluator.evaluate(scope, ev_list)
    assert eval_res.status == EvaluationStatus.ELIGIBLE

    # 4. Opportunity Fit Scoring
    scoring_service = OpportunityScoringService()
    score_res = scoring_service.score(
        scope=scope,
        deterministic_result=eval_res,
        evidence=ev_list,
    )
    assert score_res.overall_score > 70.0
    assert score_res.priority == PriorityTier.HIGH

    # 5. Recommendation
    rec_service = OpportunityRecommendationService()
    rec_res = rec_service.recommend(
        scope=scope,
        deterministic_result=eval_res,
        score_result=score_res,
        evidence=ev_list,
    )
    assert rec_res.recommendation == Recommendation.APPLY

    # 6. Pipeline Queue Selection
    pipeline_service = OpportunityPipelineService()
    eval_opp = EvaluatedOpportunity(
        document_id=doc_id,
        score_result=score_res,
        recommendation_result=rec_res,
    )
    queue = pipeline_service.select_daily_queue(scope=scope, opportunities=[eval_opp])
    assert len(queue.selected_opportunities) == 1
    selected = queue.selected_opportunities[0]

    # 7. Historical Decision Snapshot & Initial Outcome
    opp_id = uuid4()
    snapshot = OutcomeDecisionSnapshot(
        recommendation=selected.recommendation,
        opportunity_score=selected.opportunity_score,
        priority=selected.priority,
        work_arrangement=WorkArrangement.CONTRACT,
        location_type=LocationType.REMOTE,
        source=SourceType.LINKEDIN,
        skill_matches=("python",),
        scope_version="v1.0",
        recommendation_confidence=selected.confidence,
        captured_at=datetime.now(timezone.utc),
    )

    outcome = OpportunityOutcome(
        opportunity_id=opp_id,
        source_document_id=doc_id,
        decision_snapshot=snapshot,
        current_status=OutcomeLifecycleStatus.SELECTED,
        selected_at=datetime.now(timezone.utc),
        supporting_evidence_ids=selected.supporting_evidence_ids,
    )
    assert outcome.current_status == OutcomeLifecycleStatus.SELECTED

    # 8. Lifecycle Transitions & Event Log Audit
    applied_outcome = outcome.transition_to(OutcomeLifecycleStatus.APPLIED)
    ev_applied = OutcomeEvent(
        outcome_id=applied_outcome.id,
        opportunity_id=opp_id,
        source_document_id=doc_id,
        event_type=OutcomeEventType.APPLIED,
    )

    resp_outcome = applied_outcome.transition_to(OutcomeLifecycleStatus.RESPONSE_RECEIVED)
    ev_resp = OutcomeEvent(
        outcome_id=resp_outcome.id,
        opportunity_id=opp_id,
        source_document_id=doc_id,
        event_type=OutcomeEventType.RESPONSE_RECEIVED,
    )

    won_outcome = resp_outcome.transition_to(
        OutcomeLifecycleStatus.WON,
        earned_compensation=10000.0,
    )
    ev_won = OutcomeEvent(
        outcome_id=won_outcome.id,
        opportunity_id=opp_id,
        source_document_id=doc_id,
        event_type=OutcomeEventType.WON,
        reason="Offer accepted",
    )

    events = [ev_applied, ev_resp, ev_won]
    assert len(events) == 3
    assert won_outcome.current_status == OutcomeLifecycleStatus.WON
    assert won_outcome.earned_compensation == 10000.0

    # 9. Historical Outcome Service Metrics
    hist_service = HistoricalOutcomeService()
    metrics = hist_service.calculate_metrics([won_outcome])
    assert metrics.total_opportunities == 1
    assert metrics.applications_made == 1
    assert metrics.responses_received == 1
    assert metrics.wins_secured == 1
    assert metrics.overall_response_rate == 1.0
    assert metrics.overall_win_rate == 1.0
    assert metrics.total_earned_compensation == 10000.0

    # 10. Adaptive Intelligence Preparation
    provider = DeterministicHistoricalIntelligenceProvider(
        historical_outcomes=[won_outcome],
        outcome_service=hist_service,
    )
    assessment = provider.assess_opportunity(
        document_id=doc_id,
        recommendation=Recommendation.APPLY,
        opportunity_score=won_outcome.decision_snapshot.opportunity_score,
        priority=won_outcome.decision_snapshot.priority,
        work_arrangement=WorkArrangement.CONTRACT,
        source=SourceType.LINKEDIN,
    )
    # Underlying scoring and scope are never mutated
    assert score_res.overall_score == eval_opp.score_result.overall_score
    assert scope.minimum_match_score == 80.0
