from __future__ import annotations

from typing import Protocol, Sequence
from uuid import UUID

from app.domain.ai_semantic_assessment import (
    AISemanticReport,
    SemanticAssessment,
    SemanticStatus,
)
from app.domain.application_scope import ApplicationScope
from app.domain.evidence import Evidence
from app.services.application_scope_evaluator import (
    ConstraintStatus,
    DeterministicApplicationScopeEvaluator,
    DeterministicEvaluationResult,
    EvaluationStatus,
    PreferenceStatus,
)


class AIProviderError(Exception):
    """Raised when an AI provider fails or returns malformed output."""

    pass


class AIProvider(Protocol):
    """Protocol defining the interface for an AI reasoning provider."""

    def analyze_criteria(
        self,
        scope: ApplicationScope,
        evidence: Sequence[Evidence],
        deterministic_result: DeterministicEvaluationResult,
        unresolved_criteria: Sequence[str],
    ) -> Sequence[SemanticAssessment]:
        """
        Analyze unresolved criteria against evidence and produce structured assessments.
        """
        ...


class AISemanticIntelligenceService:
    """
    Orchestrates deterministic evaluation followed by AI semantic reasoning on unresolved criteria.
    Guarantees that deterministic hard failures can NEVER be overridden.
    """

    def __init__(
        self,
        ai_provider: AIProvider,
        deterministic_evaluator: DeterministicApplicationScopeEvaluator | None = None,
    ) -> None:
        self._ai_provider = ai_provider
        self._evaluator = (
            deterministic_evaluator
            if deterministic_evaluator is not None
            else DeterministicApplicationScopeEvaluator()
        )

    def assess(
        self,
        scope: ApplicationScope,
        evidence: Sequence[Evidence],
        deterministic_result: DeterministicEvaluationResult | None = None,
    ) -> AISemanticReport:
        """
        Run semantic intelligence over evidence and scope.

        Evaluates deterministic constraints first, then passes unresolved items to the AI provider.
        Reconciles results while strictly enforcing hard constraint protection.
        """
        evidence_list = list(evidence)
        valid_evidence_ids = {e.id for e in evidence_list}

        # 1. Run deterministic evaluation if not supplied
        if deterministic_result is None:
            det_result = self._evaluator.evaluate(scope, evidence_list)
        else:
            det_result = deterministic_result

        # 2. Identify unresolved criteria (UNKNOWN hard constraints & configured non-matched preferences)
        unresolved_criteria: list[str] = [
            hc.name
            for hc in det_result.hard_constraints
            if hc.status == ConstraintStatus.UNKNOWN
        ]

        if scope.preferred_skills and any(
            p.name == "preferred_skills" and p.status != PreferenceStatus.MATCH
            for p in det_result.preferences
        ):
            unresolved_criteria.append("preferred_skills")

        if scope.preferred_arrangements and any(
            p.name == "preferred_arrangements" and p.status != PreferenceStatus.MATCH
            for p in det_result.preferences
        ):
            unresolved_criteria.append("preferred_arrangements")

        if scope.preferred_locations and any(
            p.name == "preferred_locations" and p.status != PreferenceStatus.MATCH
            for p in det_result.preferences
        ):
            unresolved_criteria.append("preferred_locations")

        if scope.preferred_industries and any(
            p.name == "preferred_industries" and p.status != PreferenceStatus.MATCH
            for p in det_result.preferences
        ):
            unresolved_criteria.append("preferred_industries")

        # 3. If there are unresolved criteria, invoke the AI provider
        raw_assessments: list[SemanticAssessment] = []
        if unresolved_criteria:
            try:
                assessments_seq = self._ai_provider.analyze_criteria(
                    scope=scope,
                    evidence=evidence_list,
                    deterministic_result=det_result,
                    unresolved_criteria=unresolved_criteria,
                )
                raw_assessments = list(assessments_seq)
            except Exception as exc:
                raise AIProviderError(f"AI provider execution failed: {exc}") from exc

        # 4. Validate all AI provider assessments (bounds, types, evidence ID traceability)
        validated_assessments: list[SemanticAssessment] = []
        for assessment in raw_assessments:
            self._validate_assessment(assessment, valid_evidence_ids)
            validated_assessments.append(assessment)

        # 5. Reconcile overall status strictly enforcing Hard Constraint Protection
        reconciled_status = self._reconcile_status(det_result, validated_assessments)

        return AISemanticReport(
            deterministic_result=det_result,
            assessments=tuple(validated_assessments),
            reconciled_status=reconciled_status,
            hard_constraint_overridden=False,
        )

    @staticmethod
    def _validate_assessment(
        assessment: SemanticAssessment,
        valid_evidence_ids: set[UUID],
    ) -> None:
        if not isinstance(assessment, SemanticAssessment):
            raise AIProviderError(f"Invalid assessment object type: {type(assessment)}")
        if not (0.0 <= assessment.confidence <= 1.0):
            raise AIProviderError(f"Confidence {assessment.confidence} out of range [0.0, 1.0]")
        for eid in assessment.supporting_evidence_ids:
            if eid not in valid_evidence_ids:
                raise AIProviderError(f"AI assessment referenced nonexistent evidence ID: {eid}")

    @staticmethod
    def _reconcile_status(
        det_result: DeterministicEvaluationResult,
        assessments: list[SemanticAssessment],
    ) -> EvaluationStatus:
        # Rule 1: If deterministic evaluation is DISQUALIFIED, it stays DISQUALIFIED no matter what.
        if det_result.status == EvaluationStatus.DISQUALIFIED:
            return EvaluationStatus.DISQUALIFIED

        # Rule 2: If deterministic evaluation is ELIGIBLE, it stays ELIGIBLE.
        if det_result.status == EvaluationStatus.ELIGIBLE:
            return EvaluationStatus.ELIGIBLE

        # Rule 3: Deterministic was INSUFFICIENT_EVIDENCE. Check if AI found a hard contradiction:
        for a in assessments:
            if a.status == SemanticStatus.CONTRADICTED:
                return EvaluationStatus.DISQUALIFIED

        return EvaluationStatus.INSUFFICIENT_EVIDENCE
