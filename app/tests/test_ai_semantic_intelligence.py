from uuid import uuid4

import pytest

from app.domain.ai_semantic_assessment import (
    AISemanticReport,
    SemanticAssessment,
    SemanticStatus,
)
from app.domain.application_scope import (
    ApplicationScope,
    LocationType,
    WorkArrangement,
)
from app.domain.evidence import Evidence, EvidenceCategory
from app.services.ai_semantic_intelligence import (
    AIProviderError,
    AISemanticIntelligenceService,
)
from app.services.application_scope_evaluator import (
    ConstraintEvaluation,
    ConstraintStatus,
    DeterministicApplicationScopeEvaluator,
    DeterministicEvaluationResult,
    EvaluationStatus,
)


class MockAIProvider:
    """Mock AI Provider for deterministic unit testing."""

    def __init__(self, assessments_to_return=None, should_raise=False):
        self.assessments_to_return = assessments_to_return or []
        self.should_raise = should_raise
        self.last_analyzed_criteria = None

    def analyze_criteria(
        self,
        scope,
        evidence,
        deterministic_result,
        unresolved_criteria,
    ):
        self.last_analyzed_criteria = list(unresolved_criteria)
        if self.should_raise:
            raise RuntimeError("AI model timeout")
        return self.assessments_to_return


# --- Semantic Assessment Domain Tests ---

def test_semantic_assessment_creation_and_immutability():
    ev_id = uuid4()
    assessment = SemanticAssessment(
        criterion="required_skills",
        status=SemanticStatus.CONFIRMED,
        confidence=0.95,
        interpretation="Python and FastAPI explicitly verified.",
        reasoning="Extracted technology evidence matches required backend stack.",
        supporting_evidence_ids=(ev_id,),
        is_inferred=False,
    )

    assert assessment.criterion == "required_skills"
    assert assessment.status == SemanticStatus.CONFIRMED
    assert assessment.confidence == 0.95
    assert assessment.is_inferred is False
    assert ev_id in assessment.supporting_evidence_ids

    with pytest.raises(Exception):
        assessment.confidence = 0.5  # type: ignore


def test_semantic_assessment_inferred_flag_auto_set():
    assessment = SemanticAssessment(
        criterion="experience",
        status=SemanticStatus.INFERRED,
        confidence=0.8,
        interpretation="5 years implied by senior title.",
        reasoning="Candidate title implies significant experience.",
    )
    assert assessment.is_inferred is True


def test_semantic_assessment_invalid_confidence():
    with pytest.raises(ValueError, match="confidence must be between 0.0 and 1.0"):
        SemanticAssessment(
            criterion="skill",
            status=SemanticStatus.CONFIRMED,
            confidence=1.5,
            interpretation="test",
            reasoning="test",
        )

    with pytest.raises(ValueError, match="confidence must be between 0.0 and 1.0"):
        SemanticAssessment(
            criterion="skill",
            status=SemanticStatus.CONFIRMED,
            confidence=-0.1,
            interpretation="test",
            reasoning="test",
        )


# --- AI Semantic Intelligence Service Tests ---

def test_ai_explicit_skill_match_returns_confirmed():
    doc_id = uuid4()
    ev_id = uuid4()
    scope = ApplicationScope(required_skills=("Python",))
    evidence = [
        Evidence(
            id=ev_id,
            category=EvidenceCategory.TECHNOLOGY,
            value="Python 3.13",
            supporting_text="Expert Python 3.13 required",
            source_document_id=doc_id,
        )
    ]

    mock_assessment = SemanticAssessment(
        criterion="required_skills",
        status=SemanticStatus.CONFIRMED,
        confidence=1.0,
        interpretation="Python 3.13 explicitly confirms Python requirement.",
        reasoning="Version specified matches required language.",
        supporting_evidence_ids=(ev_id,),
    )

    provider = MockAIProvider(assessments_to_return=[mock_assessment])
    service = AISemanticIntelligenceService(ai_provider=provider)

    report = service.assess(scope, evidence)
    assert isinstance(report, AISemanticReport)
    assert report.reconciled_status == EvaluationStatus.ELIGIBLE


def test_ai_interprets_unresolved_required_skills():
    doc_id = uuid4()
    ev_id = uuid4()
    scope = ApplicationScope(required_skills=("REST API Development",))
    evidence = [
        Evidence(
            id=ev_id,
            category=EvidenceCategory.TECHNOLOGY,
            value="FastAPI",
            supporting_text="Built production services using FastAPI.",
            source_document_id=doc_id,
        )
    ]

    mock_assessment = SemanticAssessment(
        criterion="required_skills",
        status=SemanticStatus.INFERRED,
        confidence=0.88,
        interpretation="FastAPI experience directly implies REST API Development capability.",
        reasoning="FastAPI is a leading Python REST framework.",
        supporting_evidence_ids=(ev_id,),
    )

    provider = MockAIProvider(assessments_to_return=[mock_assessment])
    service = AISemanticIntelligenceService(ai_provider=provider)

    report = service.assess(scope, evidence)

    assert isinstance(report, AISemanticReport)
    assert report.deterministic_result.status == EvaluationStatus.INSUFFICIENT_EVIDENCE
    assert len(report.assessments) == 1
    assert report.assessments[0].status == SemanticStatus.INFERRED
    assert report.assessments[0].confidence == 0.88
    assert report.hard_constraint_overridden is False
    assert provider.last_analyzed_criteria == ["required_skills"]


def test_ai_interprets_missing_information_as_unknown():
    doc_id = uuid4()
    scope = ApplicationScope(required_skills=("Distributed Systems",))
    evidence = [
        Evidence(
            category=EvidenceCategory.JOB_TITLE,
            value="Web Developer",
            supporting_text="Web Developer",
            source_document_id=doc_id,
        )
    ]

    mock_assessment = SemanticAssessment(
        criterion="required_skills",
        status=SemanticStatus.UNKNOWN,
        confidence=0.0,
        interpretation="No information regarding distributed systems capabilities in posting.",
        reasoning="Evidence lacks any reference to distributed computing.",
    )

    provider = MockAIProvider(assessments_to_return=[mock_assessment])
    service = AISemanticIntelligenceService(ai_provider=provider)

    report = service.assess(scope, evidence)

    assert report.reconciled_status == EvaluationStatus.INSUFFICIENT_EVIDENCE
    assert report.assessments[0].status == SemanticStatus.UNKNOWN


def test_ai_contradictory_evidence_disqualifies():
    doc_id = uuid4()
    ev_id = uuid4()
    scope = ApplicationScope(required_skills=("Frontend React",))
    evidence = [
        Evidence(
            id=ev_id,
            category=EvidenceCategory.JOB_TITLE,
            value="Pure Backend Systems Engineer - No UI/Frontend",
            supporting_text="Strictly backend kernel development, absolutely no UI or frontend work.",
            source_document_id=doc_id,
        )
    ]

    mock_assessment = SemanticAssessment(
        criterion="required_skills",
        status=SemanticStatus.CONTRADICTED,
        confidence=0.99,
        interpretation="Posting explicitly disclaims frontend or UI development.",
        reasoning="Direct contradiction with required React scope.",
        supporting_evidence_ids=(ev_id,),
    )

    provider = MockAIProvider(assessments_to_return=[mock_assessment])
    service = AISemanticIntelligenceService(ai_provider=provider)

    report = service.assess(scope, evidence)

    # When AI discovers an explicit contradiction on an unresolved hard criterion, status becomes DISQUALIFIED
    assert report.reconciled_status == EvaluationStatus.DISQUALIFIED
    assert report.assessments[0].status == SemanticStatus.CONTRADICTED


def test_hard_constraint_failure_cannot_be_overridden_by_ai():
    doc_id = uuid4()
    loc_ev_id = uuid4()
    scope = ApplicationScope(
        accepted_locations=frozenset([LocationType.REMOTE]),
        required_skills=("Python",),
    )
    evidence = [
        Evidence(
            id=loc_ev_id,
            category=EvidenceCategory.LOCATION,
            value="On-site in New York",
            supporting_text="Must be in office 5 days a week",
            source_document_id=doc_id,
        )
    ]

    # Even if AI finds positive semantic signals:
    mock_assessment = SemanticAssessment(
        criterion="required_skills",
        status=SemanticStatus.CONFIRMED,
        confidence=1.0,
        interpretation="Strong overall fit",
        reasoning="Good potential",
    )

    provider = MockAIProvider(assessments_to_return=[mock_assessment])
    service = AISemanticIntelligenceService(ai_provider=provider)

    report = service.assess(scope, evidence)

    # SAFETY CHECK: Deterministic status was DISQUALIFIED -> Reconciled status MUST remain DISQUALIFIED
    assert report.deterministic_result.status == EvaluationStatus.DISQUALIFIED
    assert report.reconciled_status == EvaluationStatus.DISQUALIFIED
    assert report.hard_constraint_overridden is False


def test_ai_safety_violation_triggers_error():
    det_result = DeterministicEvaluationResult(
        status=EvaluationStatus.DISQUALIFIED,
        hard_constraints=(),
        preferences=(),
        disqualification_reasons=("Location mismatch",),
        missing_evidence_reasons=(),
        preference_match_signals=(),
        evidence_count=1,
    )

    with pytest.raises(ValueError, match="Safety Violation: AI cannot override a deterministic DISQUALIFIED status"):
        AISemanticReport(
            deterministic_result=det_result,
            assessments=(),
            reconciled_status=EvaluationStatus.ELIGIBLE,
        )


def test_ai_provider_nonexistent_evidence_id_rejected():
    doc_id = uuid4()
    real_ev_id = uuid4()
    fake_ev_id = uuid4()

    scope = ApplicationScope(required_skills=("Python",))
    evidence = [
        Evidence(
            id=real_ev_id,
            category=EvidenceCategory.JOB_TITLE,
            value="Software Developer",
            supporting_text="Software Developer",
            source_document_id=doc_id,
        )
    ]

    # AI fabricates a non-existent evidence ID
    fabricated_assessment = SemanticAssessment(
        criterion="required_skills",
        status=SemanticStatus.CONFIRMED,
        confidence=0.9,
        interpretation="Found in imaginary text",
        reasoning="Fabrication test",
        supporting_evidence_ids=(fake_ev_id,),
    )

    provider = MockAIProvider(assessments_to_return=[fabricated_assessment])
    service = AISemanticIntelligenceService(ai_provider=provider)

    with pytest.raises(AIProviderError, match="referenced nonexistent evidence ID"):
        service.assess(scope, evidence)


def test_ai_provider_malformed_object_rejected():
    doc_id = uuid4()
    scope = ApplicationScope(required_skills=("Python",))
    evidence = [
        Evidence(
            category=EvidenceCategory.JOB_TITLE,
            value="Developer",
            supporting_text="Developer",
            source_document_id=doc_id,
        )
    ]

    # Provider returns an invalid dictionary instead of SemanticAssessment object
    provider = MockAIProvider(assessments_to_return=[{"invalid": "structure"}])  # type: ignore
    service = AISemanticIntelligenceService(ai_provider=provider)

    with pytest.raises(AIProviderError, match="Invalid assessment object type"):
        service.assess(scope, evidence)


def test_ai_provider_failure_handled_safely():
    doc_id = uuid4()
    scope = ApplicationScope(required_skills=("Python",))
    evidence = [
        Evidence(
            category=EvidenceCategory.JOB_TITLE,
            value="Developer",
            supporting_text="Developer",
            source_document_id=doc_id,
        )
    ]

    provider = MockAIProvider(should_raise=True)
    service = AISemanticIntelligenceService(ai_provider=provider)

    with pytest.raises(AIProviderError, match="AI provider execution failed"):
        service.assess(scope, evidence)


def test_ai_semantic_preference_interpretation():
    doc_id = uuid4()
    ev_id = uuid4()
    scope = ApplicationScope(preferred_skills=("Workflow Automation",))
    evidence = [
        Evidence(
            id=ev_id,
            category=EvidenceCategory.TECHNOLOGY,
            value="n8n",
            supporting_text="Experienced with n8n node development",
            source_document_id=doc_id,
        )
    ]

    mock_pref_assessment = SemanticAssessment(
        criterion="preferred_skills",
        status=SemanticStatus.INFERRED,
        confidence=0.92,
        interpretation="n8n is a leading Workflow Automation platform.",
        reasoning="Evidence demonstrates strong alignment with preferred workflow automation skillset.",
        supporting_evidence_ids=(ev_id,),
    )

    provider = MockAIProvider(assessments_to_return=[mock_pref_assessment])
    service = AISemanticIntelligenceService(ai_provider=provider)

    report = service.assess(scope, evidence)

    assert report.reconciled_status == EvaluationStatus.ELIGIBLE
    assert len(report.assessments) == 1
    assert report.assessments[0].status == SemanticStatus.INFERRED
    assert report.assessments[0].confidence == 0.92


def test_ai_semantic_preference_never_disqualifies():
    doc_id = uuid4()
    scope = ApplicationScope(preferred_skills=("Rust",))
    evidence = [
        Evidence(
            category=EvidenceCategory.TECHNOLOGY,
            value="Python",
            supporting_text="Python",
            source_document_id=doc_id,
        )
    ]

    mock_pref_assessment = SemanticAssessment(
        criterion="preferred_skills",
        status=SemanticStatus.UNKNOWN,
        confidence=0.0,
        interpretation="No Rust skill found.",
        reasoning="Preference was not met.",
    )

    provider = MockAIProvider(assessments_to_return=[mock_pref_assessment])
    service = AISemanticIntelligenceService(ai_provider=provider)

    report = service.assess(scope, evidence)

    # Opportunity remains ELIGIBLE because preferences do not fail
    assert report.reconciled_status == EvaluationStatus.ELIGIBLE
