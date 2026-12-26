from dataclasses import FrozenInstanceError
from uuid import uuid4

import pytest

from app.domain.ai_semantic_assessment import SemanticAssessment, SemanticStatus
from app.domain.application_scope import (
    ApplicationScope,
    CompensationConstraint,
    LocationType,
    PriorityStrategy,
    WorkArrangement,
)
from app.domain.evidence import Evidence, EvidenceCategory
from app.domain.opportunity_score import (
    OpportunityScoreResult,
    PriorityTier,
    ScoreFactorType,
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
from app.services.opportunity_scoring import OpportunityScoringService


@pytest.fixture
def scoring_service():
    return OpportunityScoringService()


@pytest.fixture
def evaluator():
    return DeterministicApplicationScopeEvaluator()


# --- Hard Constraint & Disqualification Tests ---

def test_confirmed_hard_failure_produces_disqualified(scoring_service):
    scope = ApplicationScope(accepted_locations=frozenset([LocationType.REMOTE]))
    det_result = DeterministicEvaluationResult(
        status=EvaluationStatus.DISQUALIFIED,
        hard_constraints=(
            ConstraintEvaluation(
                name="location",
                status=ConstraintStatus.FAIL,
                reason="On-site work required",
            ),
        ),
        preferences=(),
        disqualification_reasons=("On-site work required",),
        missing_evidence_reasons=(),
        preference_match_signals=(),
        evidence_count=1,
    )

    score_result = scoring_service.score(scope, det_result)

    assert score_result.overall_score == 0.0
    assert score_result.priority == PriorityTier.DISQUALIFIED
    assert score_result.is_eligible is False
    assert "disqualified" in score_result.explanation.lower()


def test_strong_positive_signals_cannot_override_disqualification(scoring_service):
    scope = ApplicationScope(
        accepted_locations=frozenset([LocationType.REMOTE]),
        preferred_skills=("Python", "FastAPI"),
    )
    det_result = DeterministicEvaluationResult(
        status=EvaluationStatus.DISQUALIFIED,
        hard_constraints=(
            ConstraintEvaluation(
                name="location",
                status=ConstraintStatus.FAIL,
                reason="On-site office work required",
            ),
        ),
        preferences=(
            PreferenceEvaluation(
                name="preferred_skills",
                status=PreferenceStatus.MATCH,
                reason="Python and FastAPI matched",
                matched_items=("Python", "FastAPI"),
            ),
        ),
        disqualification_reasons=("On-site office work required",),
        missing_evidence_reasons=(),
        preference_match_signals=("Python and FastAPI matched",),
        evidence_count=2,
    )

    # Even with an AI assessment claiming an exceptional match:
    ai_assessment = SemanticAssessment(
        criterion="required_skills",
        status=SemanticStatus.CONFIRMED,
        confidence=1.0,
        interpretation="Perfect match",
        reasoning="Top candidate match",
    )

    score_result = scoring_service.score(
        scope, det_result, semantic_assessments=[ai_assessment]
    )

    assert score_result.overall_score == 0.0
    assert score_result.priority == PriorityTier.DISQUALIFIED
    assert score_result.is_eligible is False


def test_unknown_hard_constraints_do_not_become_automatic_failures(scoring_service):
    scope = ApplicationScope(
        required_skills=("Python",),
        compensation=CompensationConstraint(min_salary=100000.0),
    )
    det_result = DeterministicEvaluationResult(
        status=EvaluationStatus.INSUFFICIENT_EVIDENCE,
        hard_constraints=(
            ConstraintEvaluation(
                name="required_skills",
                status=ConstraintStatus.PASS,
                reason="Python verified",
            ),
            ConstraintEvaluation(
                name="compensation",
                status=ConstraintStatus.UNKNOWN,
                reason="Compensation details not provided",
            ),
        ),
        preferences=(),
        disqualification_reasons=(),
        missing_evidence_reasons=("Compensation details not provided",),
        preference_match_signals=(),
        evidence_count=1,
    )

    score_result = scoring_service.score(scope, det_result)

    assert score_result.is_eligible is True
    assert score_result.overall_score > 0.0
    assert any(f.dimension == "compensation" for f in score_result.unknown_factors)


# --- Determinism & Range Tests ---

def test_eligible_opportunity_score_range_and_determinism(scoring_service, evaluator):
    doc_id = uuid4()
    scope = ApplicationScope(
        required_skills=("Python",),
        preferred_skills=("FastAPI",),
        accepted_arrangements=frozenset([WorkArrangement.FREELANCE]),
    )
    evidence = [
        Evidence(
            category=EvidenceCategory.TECHNOLOGY,
            value="Python",
            supporting_text="Python",
            source_document_id=doc_id,
        ),
        Evidence(
            category=EvidenceCategory.TECHNOLOGY,
            value="FastAPI",
            supporting_text="FastAPI",
            source_document_id=doc_id,
        ),
        Evidence(
            category=EvidenceCategory.EMPLOYMENT_TYPE,
            value="Freelance",
            supporting_text="Freelance",
            source_document_id=doc_id,
        ),
    ]

    det_result = evaluator.evaluate(scope, evidence)
    res1 = scoring_service.score(scope, det_result, evidence=evidence)
    res2 = scoring_service.score(scope, det_result, evidence=evidence)

    assert 0.0 <= res1.overall_score <= 100.0
    assert res1.overall_score == res2.overall_score
    assert res1.priority in (PriorityTier.HIGH, PriorityTier.MEDIUM, PriorityTier.LOW)


# --- Priority Strategies Weighting Tests ---

def test_priority_strategies_weighting_shifts(scoring_service, evaluator):
    doc_id = uuid4()
    evidence = [
        Evidence(
            category=EvidenceCategory.TECHNOLOGY,
            value="Python",
            supporting_text="Python",
            source_document_id=doc_id,
        ),
        Evidence(
            category=EvidenceCategory.EMPLOYMENT_TYPE,
            value="Freelance",
            supporting_text="Freelance",
            source_document_id=doc_id,
        ),
    ]

    scope_skill = ApplicationScope(
        required_skills=("Python",),
        priority_strategy=PriorityStrategy.STRONGEST_SKILL_MATCH,
    )
    det_skill = evaluator.evaluate(scope_skill, evidence)
    res_skill = scoring_service.score(scope_skill, det_skill)

    scope_income = ApplicationScope(
        required_skills=("Python",),
        priority_strategy=PriorityStrategy.FASTEST_INCOME,
    )
    det_income = evaluator.evaluate(scope_income, evidence)
    res_income = scoring_service.score(scope_income, det_income)

    skill_weight = next(ds.weight for ds in res_skill.dimension_scores if ds.dimension == "required_skills")
    income_arr_weight = next(ds.weight for ds in res_income.dimension_scores if ds.dimension == "work_arrangement")

    assert skill_weight == 0.40
    assert income_arr_weight == 0.35


# --- Flexible Work Arrangements First-Class Standing ---

def test_flexible_arrangements_score_highly(scoring_service, evaluator):
    doc_id = uuid4()
    arrangements = [
        ("Freelance", WorkArrangement.FREELANCE),
        ("Contract", WorkArrangement.CONTRACT),
        ("Project-based", WorkArrangement.PROJECT),
        ("Hourly", WorkArrangement.HOURLY),
    ]

    for label, arr_enum in arrangements:
        scope = ApplicationScope(
            accepted_arrangements=frozenset([arr_enum]),
            preferred_arrangements=frozenset([arr_enum]),
        )
        evidence = [
            Evidence(
                category=EvidenceCategory.EMPLOYMENT_TYPE,
                value=label,
                supporting_text=f"{label} position",
                source_document_id=doc_id,
            )
        ]
        det_result = evaluator.evaluate(scope, evidence)
        res = scoring_service.score(scope, det_result)

        arr_score = next(ds.score for ds in res.dimension_scores if ds.dimension == "work_arrangement")
        assert arr_score == 100.0


# --- AI Semantic Signals Tests ---

def test_ai_semantic_signals_contribution(scoring_service):
    scope = ApplicationScope(required_skills=("REST APIs",))
    ev_id = uuid4()

    det_result = DeterministicEvaluationResult(
        status=EvaluationStatus.INSUFFICIENT_EVIDENCE,
        hard_constraints=(
            ConstraintEvaluation(
                name="required_skills",
                status=ConstraintStatus.UNKNOWN,
                reason="Unconfirmed skill",
            ),
        ),
        preferences=(),
        disqualification_reasons=(),
        missing_evidence_reasons=(),
        preference_match_signals=(),
        evidence_count=1,
    )

    # Inferred match with 0.85 confidence
    inferred_assessment = SemanticAssessment(
        criterion="required_skills",
        status=SemanticStatus.INFERRED,
        confidence=0.85,
        interpretation="FastAPI experience implies REST capability",
        reasoning="Strong framework match",
        supporting_evidence_ids=(ev_id,),
    )

    res = scoring_service.score(scope, det_result, semantic_assessments=[inferred_assessment])

    req_score = next(ds.score for ds in res.dimension_scores if ds.dimension == "required_skills")
    assert req_score == 80.0 * 0.85
    assert any(f.factor_type == ScoreFactorType.POSITIVE for f in res.positive_factors)
    assert ev_id in res.positive_factors[0].evidence_ids


def test_ai_contradicted_signal_scores_zero(scoring_service):
    scope = ApplicationScope(required_skills=("React",))
    det_result = DeterministicEvaluationResult(
        status=EvaluationStatus.INSUFFICIENT_EVIDENCE,
        hard_constraints=(
            ConstraintEvaluation(
                name="required_skills",
                status=ConstraintStatus.UNKNOWN,
                reason="Unconfirmed",
            ),
        ),
        preferences=(),
        disqualification_reasons=(),
        missing_evidence_reasons=(),
        preference_match_signals=(),
        evidence_count=1,
    )

    contradicted_assessment = SemanticAssessment(
        criterion="required_skills",
        status=SemanticStatus.CONTRADICTED,
        confidence=1.0,
        interpretation="Role strictly forbids UI development",
        reasoning="Contradiction",
    )

    res = scoring_service.score(scope, det_result, semantic_assessments=[contradicted_assessment])

    req_score = next(ds.score for ds in res.dimension_scores if ds.dimension == "required_skills")
    assert req_score == 0.0
    assert any(f.factor_type == ScoreFactorType.NEGATIVE for f in res.negative_factors)


# --- Immutability & Safety Tests ---

def test_opportunity_score_result_immutability(scoring_service):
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

    res = scoring_service.score(scope, det_result)

    with pytest.raises(FrozenInstanceError):
        res.overall_score = 99.0  # type: ignore

    with pytest.raises(FrozenInstanceError):
        res.priority = PriorityTier.LOW  # type: ignore
