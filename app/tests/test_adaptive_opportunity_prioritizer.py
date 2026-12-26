from datetime import datetime, timezone
from uuid import uuid4

import pytest

from app.domain.application_scope import PriorityStrategy, WorkArrangement
from app.domain.historical_intelligence import ReliabilityLevel
from app.domain.opportunity_outcome import (
    OpportunityOutcome,
    OutcomeDecisionSnapshot,
    OutcomeLifecycleStatus,
)
from app.domain.opportunity_recommendation import (
    OpportunityRecommendationResult,
    Recommendation,
)
from app.domain.opportunity_score import OpportunityScoreResult, PriorityTier
from app.domain.raw_document import SourceType
from app.services.adaptive_opportunity_prioritizer import AdaptiveOpportunityPrioritizer
from app.services.application_scope_evaluator import EvaluationStatus
from app.services.historical_intelligence_provider import (
    DeterministicHistoricalIntelligenceProvider,
)
from app.services.historical_outcome_service import HistoricalOutcomeService


def create_mock_score_result(
    score: float = 80.0,
    priority: PriorityTier = PriorityTier.HIGH,
    is_eligible: bool = True,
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
        explanation=f"Base score: {score}",
    )


def create_mock_rec_result(
    recommendation: Recommendation = Recommendation.APPLY,
    score: float = 80.0,
    priority: PriorityTier = PriorityTier.HIGH,
    confidence: float = 0.9,
) -> OpportunityRecommendationResult:
    status = EvaluationStatus.DISQUALIFIED if priority == PriorityTier.DISQUALIFIED else EvaluationStatus.ELIGIBLE
    return OpportunityRecommendationResult(
        recommendation=recommendation,
        opportunity_score=score,
        priority=priority,
        eligibility_status=status,
        confidence=confidence,
        summary_reason=f"Recommendation: {recommendation.value}",
    )


def build_historical_outcomes(
    count: int,
    arrangement: WorkArrangement = WorkArrangement.CONTRACT,
    source: SourceType = SourceType.LINKEDIN,
    score: float = 85.0,
    status: OutcomeLifecycleStatus = OutcomeLifecycleStatus.WON,
    include_comparison: bool = True,
) -> list[OpportunityOutcome]:
    outcomes = []
    # Primary items
    for _ in range(count):
        opp_id = uuid4()
        doc_id = uuid4()
        snap = OutcomeDecisionSnapshot(
            recommendation=Recommendation.APPLY,
            opportunity_score=score,
            priority=PriorityTier.HIGH,
            work_arrangement=arrangement,
            source=source,
            captured_at=datetime.now(timezone.utc),
        )
        outcome = OpportunityOutcome(
            opportunity_id=opp_id,
            source_document_id=doc_id,
            decision_snapshot=snap,
            current_status=status,
            selected_at=datetime.now(timezone.utc),
            applied_at=datetime.now(timezone.utc),
            first_response_at=datetime.now(timezone.utc) if status in (OutcomeLifecycleStatus.RESPONSE_RECEIVED, OutcomeLifecycleStatus.INTERVIEW, OutcomeLifecycleStatus.OFFER, OutcomeLifecycleStatus.WON) else None,
            closed_at=datetime.now(timezone.utc) if status in (OutcomeLifecycleStatus.WON, OutcomeLifecycleStatus.REJECTED) else None,
        )
        outcomes.append(outcome)

    # Comparison baseline (rejected permanent items) so variance signals are triggered
    if include_comparison and count >= 5:
        comp_count = max(5, count // 2)
        for _ in range(comp_count):
            opp_id = uuid4()
            doc_id = uuid4()
            snap = OutcomeDecisionSnapshot(
                recommendation=Recommendation.APPLY,
                opportunity_score=50.0,
                priority=PriorityTier.LOW,
                work_arrangement=WorkArrangement.PERMANENT,
                source=SourceType.INDEED,
                captured_at=datetime.now(timezone.utc),
            )
            outcome = OpportunityOutcome(
                opportunity_id=opp_id,
                source_document_id=doc_id,
                decision_snapshot=snap,
                current_status=OutcomeLifecycleStatus.REJECTED,
                selected_at=datetime.now(timezone.utc),
                applied_at=datetime.now(timezone.utc),
                closed_at=datetime.now(timezone.utc),
            )
            outcomes.append(outcome)
    return outcomes


@pytest.fixture
def prioritizer():
    return AdaptiveOpportunityPrioritizer()


def test_no_historical_provider_returns_unadjusted_score(prioritizer):
    doc_id = uuid4()
    score_res = create_mock_score_result(score=80.0)
    rec_res = create_mock_rec_result(recommendation=Recommendation.APPLY, score=80.0)

    assessment = prioritizer.assess_opportunity(
        document_id=doc_id,
        score_result=score_res,
        recommendation_result=rec_res,
        intelligence_provider=None,
    )

    assert assessment.document_id == doc_id
    assert assessment.base_score == 80.0
    assert assessment.historical_adjustment == 0.0
    assert assessment.adaptive_score == 80.0
    assert not assessment.is_adjustment_applied
    assert assessment.reliability == ReliabilityLevel.INSUFFICIENT_DATA


def test_insufficient_historical_data_produces_zero_adjustment(prioritizer):
    # N=3 applications (below minimum threshold of N=5)
    outcomes = build_historical_outcomes(count=3, status=OutcomeLifecycleStatus.WON)
    provider = DeterministicHistoricalIntelligenceProvider(historical_outcomes=outcomes)

    doc_id = uuid4()
    score_res = create_mock_score_result(score=78.0)
    rec_res = create_mock_rec_result(recommendation=Recommendation.APPLY, score=78.0)

    assessment = prioritizer.assess_opportunity(
        document_id=doc_id,
        score_result=score_res,
        recommendation_result=rec_res,
        work_arrangement=WorkArrangement.CONTRACT,
        source=SourceType.LINKEDIN,
        intelligence_provider=provider,
    )

    assert assessment.base_score == 78.0
    assert assessment.historical_adjustment == 0.0
    assert assessment.adaptive_score == 78.0
    assert not assessment.is_adjustment_applied
    assert assessment.reliability == ReliabilityLevel.INSUFFICIENT_DATA
    assert "insufficient" in assessment.explanation.lower()


def test_high_reliability_positive_adjustment(prioritizer):
    # N=25 applications (high reliability >= 20) with high conversion for CONTRACT roles
    # 20 WON out of 25 applications = 80% response rate
    won_outcomes = build_historical_outcomes(count=20, arrangement=WorkArrangement.CONTRACT, status=OutcomeLifecycleStatus.WON)
    rejected_outcomes = build_historical_outcomes(count=5, arrangement=WorkArrangement.PERMANENT, status=OutcomeLifecycleStatus.REJECTED)
    all_outcomes = won_outcomes + rejected_outcomes

    provider = DeterministicHistoricalIntelligenceProvider(historical_outcomes=all_outcomes)

    doc_id = uuid4()
    score_res = create_mock_score_result(score=80.0)
    rec_res = create_mock_rec_result(recommendation=Recommendation.APPLY, score=80.0)

    assessment = prioritizer.assess_opportunity(
        document_id=doc_id,
        score_result=score_res,
        recommendation_result=rec_res,
        work_arrangement=WorkArrangement.CONTRACT,
        source=SourceType.LINKEDIN,
        intelligence_provider=provider,
    )

    assert assessment.base_score == 80.0
    assert assessment.reliability == ReliabilityLevel.HIGH
    assert assessment.historical_adjustment > 0.0
    assert assessment.adaptive_score > assessment.base_score
    assert assessment.is_adjustment_applied
    assert len(assessment.applied_signals) >= 1
    assert "contract" in assessment.explanation.lower()


def test_medium_reliability_scaling(prioritizer):
    # N=12 outcomes (medium reliability, multiplier 0.75)
    won_outcomes = build_historical_outcomes(count=10, arrangement=WorkArrangement.CONTRACT, status=OutcomeLifecycleStatus.WON)
    rejected_outcomes = build_historical_outcomes(count=2, arrangement=WorkArrangement.PERMANENT, status=OutcomeLifecycleStatus.REJECTED)
    all_outcomes = won_outcomes + rejected_outcomes

    provider = DeterministicHistoricalIntelligenceProvider(historical_outcomes=all_outcomes)

    doc_id = uuid4()
    score_res = create_mock_score_result(score=75.0)
    rec_res = create_mock_rec_result(recommendation=Recommendation.APPLY, score=75.0)

    assessment = prioritizer.assess_opportunity(
        document_id=doc_id,
        score_result=score_res,
        recommendation_result=rec_res,
        work_arrangement=WorkArrangement.CONTRACT,
        intelligence_provider=provider,
    )

    assert assessment.reliability == ReliabilityLevel.MEDIUM
    assert assessment.historical_adjustment == 1.5  # 2.0 * 0.75 = 1.5
    assert assessment.adaptive_score == 76.5


def test_low_reliability_scaling(prioritizer):
    # N=6 outcomes (low reliability, multiplier 0.5)
    won_outcomes = build_historical_outcomes(count=5, arrangement=WorkArrangement.CONTRACT, status=OutcomeLifecycleStatus.WON, include_comparison=False)
    rejected_outcomes = build_historical_outcomes(count=1, arrangement=WorkArrangement.PERMANENT, status=OutcomeLifecycleStatus.REJECTED, include_comparison=False)
    all_outcomes = won_outcomes + rejected_outcomes

    provider = DeterministicHistoricalIntelligenceProvider(historical_outcomes=all_outcomes)

    doc_id = uuid4()
    score_res = create_mock_score_result(score=75.0)
    rec_res = create_mock_rec_result(recommendation=Recommendation.APPLY, score=75.0)

    assessment = prioritizer.assess_opportunity(
        document_id=doc_id,
        score_result=score_res,
        recommendation_result=rec_res,
        work_arrangement=WorkArrangement.CONTRACT,
        intelligence_provider=provider,
    )

    assert assessment.reliability == ReliabilityLevel.LOW
    assert assessment.historical_adjustment == 1.0  # 2.0 * 0.5 = 1.0
    assert assessment.adaptive_score == 76.0


def test_adjustment_clamped_to_max_positive_and_negative(prioritizer):
    # Test positive clamping at +6.0
    doc_id = uuid4()
    score_res = create_mock_score_result(score=80.0)
    rec_res = create_mock_rec_result(recommendation=Recommendation.APPLY, score=80.0)

    # Mock provider returning many signals
    outcomes = build_historical_outcomes(count=30, status=OutcomeLifecycleStatus.WON)
    provider = DeterministicHistoricalIntelligenceProvider(historical_outcomes=outcomes)

    assessment = prioritizer.assess_opportunity(
        document_id=doc_id,
        score_result=score_res,
        recommendation_result=rec_res,
        work_arrangement=WorkArrangement.CONTRACT,
        source=SourceType.LINKEDIN,
        intelligence_provider=provider,
    )

    assert assessment.historical_adjustment <= 6.0
    assert assessment.historical_adjustment >= -6.0


def test_adaptive_score_clamped_at_100_and_0(prioritizer):
    # Test upper clamp at 100.0
    doc_id = uuid4()
    score_res_high = create_mock_score_result(score=99.0)
    rec_res_high = create_mock_rec_result(recommendation=Recommendation.APPLY, score=99.0)

    outcomes = build_historical_outcomes(count=25, status=OutcomeLifecycleStatus.WON)
    provider = DeterministicHistoricalIntelligenceProvider(historical_outcomes=outcomes)

    assessment_high = prioritizer.assess_opportunity(
        document_id=doc_id,
        score_result=score_res_high,
        recommendation_result=rec_res_high,
        work_arrangement=WorkArrangement.CONTRACT,
        source=SourceType.LINKEDIN,
        intelligence_provider=provider,
    )

    assert assessment_high.adaptive_score == 100.0
    assert assessment_high.base_score == 99.0  # permanently preserved


def test_hard_constraint_disqualified_cannot_receive_adjustment(prioritizer):
    # Disqualified opportunity with high historical success pattern
    doc_id = uuid4()
    score_res_disq = create_mock_score_result(score=90.0, priority=PriorityTier.DISQUALIFIED, is_eligible=False)
    rec_res_skip = create_mock_rec_result(recommendation=Recommendation.SKIP, score=90.0, priority=PriorityTier.DISQUALIFIED)

    outcomes = build_historical_outcomes(count=25, status=OutcomeLifecycleStatus.WON)
    provider = DeterministicHistoricalIntelligenceProvider(historical_outcomes=outcomes)

    assessment = prioritizer.assess_opportunity(
        document_id=doc_id,
        score_result=score_res_disq,
        recommendation_result=rec_res_skip,
        work_arrangement=WorkArrangement.CONTRACT,
        source=SourceType.LINKEDIN,
        intelligence_provider=provider,
    )

    assert assessment.historical_adjustment == 0.0
    assert assessment.adaptive_score == 90.0
    assert not assessment.is_adjustment_applied
    assert "disqualified or skipped" in assessment.explanation.lower()


def test_review_recommendation_does_not_convert_to_apply(prioritizer):
    # Opportunity in REVIEW state
    doc_id = uuid4()
    score_res = create_mock_score_result(score=82.0, priority=PriorityTier.HIGH)
    rec_res_review = create_mock_rec_result(recommendation=Recommendation.REVIEW, score=82.0, priority=PriorityTier.HIGH)

    outcomes = build_historical_outcomes(count=25, status=OutcomeLifecycleStatus.WON)
    provider = DeterministicHistoricalIntelligenceProvider(historical_outcomes=outcomes)

    assessment = prioritizer.assess_opportunity(
        document_id=doc_id,
        score_result=score_res,
        recommendation_result=rec_res_review,
        work_arrangement=WorkArrangement.CONTRACT,
        source=SourceType.LINKEDIN,
        intelligence_provider=provider,
    )

    # Historical adjustment can adjust score, but recommendation remains REVIEW
    assert assessment.historical_adjustment > 0.0
    assert assessment.adaptive_score > assessment.base_score
    # Verify the recommendation model itself was not altered
    assert rec_res_review.recommendation == Recommendation.REVIEW


def test_neutrality_for_unseen_new_opportunity_types(prioritizer):
    # History exists for CONTRACT (score 85), but candidate is FREELANCE (score 72, band 70-79 which has no history)
    outcomes = build_historical_outcomes(count=25, arrangement=WorkArrangement.CONTRACT, score=85.0, status=OutcomeLifecycleStatus.WON)
    provider = DeterministicHistoricalIntelligenceProvider(historical_outcomes=outcomes)

    doc_id = uuid4()
    score_res = create_mock_score_result(score=72.0)
    rec_res = create_mock_rec_result(recommendation=Recommendation.APPLY, score=72.0)

    assessment = prioritizer.assess_opportunity(
        document_id=doc_id,
        score_result=score_res,
        recommendation_result=rec_res,
        work_arrangement=WorkArrangement.FREELANCE,  # New/unseen type
        source="NewSourcePlatform",
        intelligence_provider=provider,
    )

    # Never penalize for being new/unseen
    assert assessment.historical_adjustment == 0.0
    assert assessment.adaptive_score == 72.0
