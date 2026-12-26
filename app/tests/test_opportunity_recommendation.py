from dataclasses import FrozenInstanceError
from uuid import uuid4

import pytest

from app.domain.ai_semantic_assessment import SemanticAssessment, SemanticStatus
from app.domain.application_scope import (
    ApplicationScope,
    CompensationConstraint,
    LocationType,
    WorkArrangement,
)
from app.domain.evidence import Evidence, EvidenceCategory
from app.domain.opportunity_recommendation import (
    OpportunityRecommendationResult,
    Recommendation,
)
from app.domain.opportunity_score import (
    OpportunityScoreResult,
    PriorityTier,
    ScoreFactor,
    ScoreFactorType,
)
from app.services.application_scope_evaluator import (
    ConstraintEvaluation,
    ConstraintStatus,
    DeterministicApplicationScopeEvaluator,
    DeterministicEvaluationResult,
    EvaluationStatus,
)
from app.services.opportunity_recommendation import OpportunityRecommendationService
from app.services.opportunity_scoring import OpportunityScoringService


@pytest.fixture
def recommendation_service():
    return OpportunityRecommendationService()


@pytest.fixture
def scoring_service():
    return OpportunityScoringService()


@pytest.fixture
def evaluator():
    return DeterministicApplicationScopeEvaluator()


# --- Hard Constraint & Disqualification Tests ---

def test_disqualified_always_produces_skip(recommendation_service, scoring_service):
    ev_id = uuid4()
    scope = ApplicationScope(accepted_locations=frozenset([LocationType.REMOTE]))
    det_result = DeterministicEvaluationResult(
        status=EvaluationStatus.DISQUALIFIED,
        hard_constraints=(
            ConstraintEvaluation(
                name="location",
                status=ConstraintStatus.FAIL,
                reason="On-site office work required",
                evidence_ids=(ev_id,),
            ),
        ),
        preferences=(),
        disqualification_reasons=("On-site office work required",),
        missing_evidence_reasons=(),
        preference_match_signals=(),
        evidence_count=1,
    )
    score_result = scoring_service.score(scope, det_result)

    rec_result = recommendation_service.recommend(scope, det_result, score_result)

    assert rec_result.recommendation == Recommendation.SKIP
    assert rec_result.priority == PriorityTier.DISQUALIFIED
    assert len(rec_result.blocking_factors) == 1
    assert rec_result.blocking_factors[0].criterion == "location"
    assert ev_id in rec_result.supporting_evidence_ids
    assert rec_result.confidence == 1.0


def test_high_score_cannot_override_disqualification(recommendation_service):
    scope = ApplicationScope(accepted_locations=frozenset([LocationType.REMOTE]))
    det_result = DeterministicEvaluationResult(
        status=EvaluationStatus.DISQUALIFIED,
        hard_constraints=(
            ConstraintEvaluation(
                name="location",
                status=ConstraintStatus.FAIL,
                reason="On-site required",
            ),
        ),
        preferences=(),
        disqualification_reasons=("On-site required",),
        missing_evidence_reasons=(),
        preference_match_signals=(),
        evidence_count=1,
    )
    # Synthetic disqualified score result
    score_result = OpportunityScoreResult(
        overall_score=0.0,
        priority=PriorityTier.DISQUALIFIED,
        is_eligible=False,
        dimension_scores=(),
        positive_factors=(),
        negative_factors=(),
        unknown_factors=(),
        daily_opportunity_target=10,
        priority_strategy=scope.priority_strategy,
        explanation="Disqualified",
    )

    rec_result = recommendation_service.recommend(scope, det_result, score_result)

    assert rec_result.recommendation == Recommendation.SKIP
    assert rec_result.eligibility_status == EvaluationStatus.DISQUALIFIED


# --- APPLY Criteria Tests ---

def test_strong_eligible_opportunity_produces_apply(recommendation_service, scoring_service, evaluator):
    doc_id = uuid4()
    ev_tech = uuid4()
    ev_arr = uuid4()
    ev_sal = uuid4()

    scope = ApplicationScope(
        required_skills=("Python", "FastAPI"),
        accepted_arrangements=frozenset([WorkArrangement.FREELANCE]),
        accepted_locations=frozenset([LocationType.REMOTE]),
        compensation=CompensationConstraint(min_hourly_rate=50.0),
        minimum_match_score=70.0,
    )
    evidence = [
        Evidence(
            id=ev_tech,
            category=EvidenceCategory.TECHNOLOGY,
            value="Python FastAPI",
            supporting_text="Python and FastAPI expert needed",
            source_document_id=doc_id,
        ),
        Evidence(
            id=ev_arr,
            category=EvidenceCategory.EMPLOYMENT_TYPE,
            value="Freelance",
            supporting_text="Freelance engagement",
            source_document_id=doc_id,
        ),
        Evidence(
            category=EvidenceCategory.REMOTE_POLICY,
            value="Remote",
            supporting_text="100% remote",
            source_document_id=doc_id,
        ),
        Evidence(
            id=ev_sal,
            category=EvidenceCategory.SALARY,
            value="$75/hr",
            supporting_text="$75 per hour",
            source_document_id=doc_id,
        ),
    ]

    det_result = evaluator.evaluate(scope, evidence)
    score_result = scoring_service.score(scope, det_result, evidence=evidence)
    rec_result = recommendation_service.recommend(scope, det_result, score_result, evidence=evidence)

    assert rec_result.recommendation == Recommendation.APPLY
    assert rec_result.opportunity_score >= 70.0
    assert rec_result.confidence >= 0.8
    assert ev_tech in rec_result.supporting_evidence_ids


# --- REVIEW Criteria Tests ---

def test_critical_unknown_produces_review(recommendation_service, scoring_service, evaluator):
    doc_id = uuid4()
    scope = ApplicationScope(
        required_skills=("Python",),
        compensation=CompensationConstraint(min_salary=100000.0),
    )
    evidence = [
        Evidence(
            category=EvidenceCategory.TECHNOLOGY,
            value="Python",
            supporting_text="Python engineer",
            source_document_id=doc_id,
        ),
        # Salary is NOT provided
    ]

    det_result = evaluator.evaluate(scope, evidence)
    score_result = scoring_service.score(scope, det_result, evidence=evidence)
    rec_result = recommendation_service.recommend(scope, det_result, score_result, evidence=evidence)

    assert rec_result.recommendation == Recommendation.REVIEW
    assert any(rf.criterion == "compensation" for rf in rec_result.review_factors)
    assert "compensation" in rec_result.summary_reason.lower()


def test_inferred_semantic_evidence_produces_review(recommendation_service, scoring_service, evaluator):
    doc_id = uuid4()
    ev_id = uuid4()
    scope = ApplicationScope(required_skills=("REST API Development",))
    evidence = [
        Evidence(
            id=ev_id,
            category=EvidenceCategory.TECHNOLOGY,
            value="FastAPI",
            supporting_text="FastAPI backend",
            source_document_id=doc_id,
        )
    ]

    ai_assessment = SemanticAssessment(
        criterion="required_skills",
        status=SemanticStatus.INFERRED,
        confidence=0.85,
        interpretation="FastAPI implies REST API Development",
        reasoning="Framework match",
        supporting_evidence_ids=(ev_id,),
    )

    det_result = evaluator.evaluate(scope, evidence)
    score_result = scoring_service.score(
        scope, det_result, semantic_assessments=[ai_assessment], evidence=evidence
    )
    rec_result = recommendation_service.recommend(
        scope,
        det_result,
        score_result,
        semantic_assessments=[ai_assessment],
        evidence=evidence,
    )

    assert rec_result.recommendation == Recommendation.REVIEW
    assert any("inferred" in rf.reason.lower() for rf in rec_result.review_factors)


# --- SKIP Criteria Tests ---

def test_weak_fit_score_produces_skip(recommendation_service):
    scope = ApplicationScope(minimum_match_score=70.0)
    det_result = DeterministicEvaluationResult(
        status=EvaluationStatus.ELIGIBLE,
        hard_constraints=(),
        preferences=(),
        disqualification_reasons=(),
        missing_evidence_reasons=(),
        preference_match_signals=(),
        evidence_count=0,
    )
    # Opportunity score below 55.0
    score_result = OpportunityScoreResult(
        overall_score=42.0,
        priority=PriorityTier.LOW,
        is_eligible=True,
        dimension_scores=(),
        positive_factors=(),
        negative_factors=(),
        unknown_factors=(),
        daily_opportunity_target=10,
        priority_strategy=scope.priority_strategy,
        explanation="Low match score",
    )

    rec_result = recommendation_service.recommend(scope, det_result, score_result)

    assert rec_result.recommendation == Recommendation.SKIP
    assert "too low" in rec_result.summary_reason.lower()


# --- Unknown Handling & Non-Critical Isolation ---

def test_non_critical_unknown_does_not_force_review_when_score_strong(
    recommendation_service, scoring_service, evaluator
):
    doc_id = uuid4()
    scope = ApplicationScope(
        required_skills=("Python",),
        preferred_industries=("FinTech",),  # Non-critical preference
        minimum_match_score=70.0,
    )
    evidence = [
        Evidence(
            category=EvidenceCategory.TECHNOLOGY,
            value="Python",
            supporting_text="Python",
            source_document_id=doc_id,
        )
        # Industry not mentioned
    ]

    det_result = evaluator.evaluate(scope, evidence)
    score_result = scoring_service.score(scope, det_result, evidence=evidence)
    rec_result = recommendation_service.recommend(scope, det_result, score_result, evidence=evidence)

    # Required skills are verified, no critical constraints unknown -> APPLY
    assert rec_result.recommendation == Recommendation.APPLY
    assert any(uf.criterion == "industry" for uf in rec_result.unknown_factors)


# --- Inconsistent State Detection ---

def test_inconsistent_evaluation_state_raises_error(recommendation_service):
    scope = ApplicationScope()
    det_result = DeterministicEvaluationResult(
        status=EvaluationStatus.DISQUALIFIED,
        hard_constraints=(),
        preferences=(),
        disqualification_reasons=("Location",),
        missing_evidence_reasons=(),
        preference_match_signals=(),
        evidence_count=0,
    )
    # Contradictory score result saying eligible=True
    score_result = OpportunityScoreResult(
        overall_score=85.0,
        priority=PriorityTier.HIGH,
        is_eligible=True,
        dimension_scores=(),
        positive_factors=(),
        negative_factors=(),
        unknown_factors=(),
        daily_opportunity_target=10,
        priority_strategy=scope.priority_strategy,
        explanation="Inconsistent",
    )

    with pytest.raises(ValueError, match="Inconsistent evaluation state"):
        recommendation_service.recommend(scope, det_result, score_result)


# --- Confidence vs Score Distinction ---

def test_confidence_distinct_from_score(recommendation_service, scoring_service, evaluator):
    doc_id = uuid4()
    scope = ApplicationScope(
        required_skills=("Python",),
        compensation=CompensationConstraint(min_salary=80000.0),
    )
    evidence = [
        Evidence(
            category=EvidenceCategory.TECHNOLOGY,
            value="Python",
            supporting_text="Python",
            source_document_id=doc_id,
        )
    ]

    det_result = evaluator.evaluate(scope, evidence)
    score_result = scoring_service.score(scope, det_result, evidence=evidence)
    rec_result = recommendation_service.recommend(scope, det_result, score_result, evidence=evidence)

    # Score is high because Python passed, but confidence is lowered due to unknown salary
    assert rec_result.opportunity_score > 60.0
    assert rec_result.confidence < 1.0


# --- Immutability & Safety ---

def test_opportunity_recommendation_result_immutability(recommendation_service):
    scope = ApplicationScope()
    det_result = DeterministicEvaluationResult(
        status=EvaluationStatus.ELIGIBLE,
        hard_constraints=(),
        preferences=(),
        disqualification_reasons=(),
        missing_evidence_reasons=(),
        preference_match_signals=(),
        evidence_count=0,
    )
    score_result = OpportunityScoreResult(
        overall_score=80.0,
        priority=PriorityTier.HIGH,
        is_eligible=True,
        dimension_scores=(),
        positive_factors=(),
        negative_factors=(),
        unknown_factors=(),
        daily_opportunity_target=10,
        priority_strategy=scope.priority_strategy,
        explanation="OK",
    )

    res = recommendation_service.recommend(scope, det_result, score_result)

    with pytest.raises(FrozenInstanceError):
        res.recommendation = Recommendation.SKIP  # type: ignore

    with pytest.raises(FrozenInstanceError):
        res.confidence = 0.5  # type: ignore
