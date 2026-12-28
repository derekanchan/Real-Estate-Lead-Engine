from __future__ import annotations

from typing import Sequence
from uuid import UUID

from app.domain.ai_semantic_assessment import SemanticAssessment, SemanticStatus
from app.domain.application_scope import ApplicationScope, LocationType, WorkArrangement
from app.domain.capability_profile import (
    PRIMARY_CAPABILITIES,
    SECONDARY_CAPABILITIES,
    RoleFitClassification,
    classify_role_and_capabilities,
)
from app.domain.evidence import Evidence
from app.domain.opportunity_recommendation import (
    OpportunityRecommendationResult,
    Recommendation,
    RecommendationFactor,
)
from app.domain.opportunity_score import OpportunityScoreResult, PriorityTier
from app.services.application_scope_evaluator import (
    ConstraintStatus,
    DeterministicEvaluationResult,
    EvaluationStatus,
    PreferenceStatus,
)


class OpportunityRecommendationService:
    """
    Transforms deterministic evaluation, AI semantic intelligence, and opportunity scoring
    into an actionable, explainable recommendation: APPLY, REVIEW, or SKIP.
    """

    def recommend(
        self,
        scope: ApplicationScope,
        deterministic_result: DeterministicEvaluationResult,
        score_result: OpportunityScoreResult,
        semantic_assessments: Sequence[SemanticAssessment] = (),
        evidence: Sequence[Evidence] = (),
    ) -> OpportunityRecommendationResult:
        # Consistency verification
        if (
            deterministic_result.status == EvaluationStatus.DISQUALIFIED
            and score_result.is_eligible
        ):
            raise ValueError(
                "Inconsistent evaluation state: deterministic status is DISQUALIFIED but score indicates eligible."
            )

        assessments_map = {a.criterion: a for a in semantic_assessments}
        supporting_evidence_ids: list[UUID] = []

        blocking_factors: list[RecommendationFactor] = []
        review_factors: list[RecommendationFactor] = []
        positive_factors: list[RecommendationFactor] = []
        unknown_factors: list[RecommendationFactor] = []

        # 1. HARD-CONSTRAINT GATE
        if deterministic_result.status == EvaluationStatus.DISQUALIFIED:
            for hc in deterministic_result.hard_constraints:
                if hc.status == ConstraintStatus.FAIL:
                    blocking_factors.append(
                        RecommendationFactor(
                            criterion=hc.name,
                            reason=hc.reason,
                            is_critical=True,
                            evidence_ids=hc.evidence_ids,
                        )
                    )
                    supporting_evidence_ids.extend(hc.evidence_ids)

            summary = "Opportunity is disqualified due to confirmed hard constraint failure."
            if blocking_factors:
                summary += f" Blocking: {blocking_factors[0].reason}"

            return OpportunityRecommendationResult(
                recommendation=Recommendation.SKIP,
                opportunity_score=score_result.overall_score,
                priority=PriorityTier.DISQUALIFIED,
                eligibility_status=EvaluationStatus.DISQUALIFIED,
                confidence=1.0,  # Authoritative deterministic refusal
                summary_reason=summary,
                blocking_factors=tuple(blocking_factors),
                review_factors=(),
                positive_factors=(),
                unknown_factors=(),
                supporting_evidence_ids=tuple(dict.fromkeys(supporting_evidence_ids)),
            )

        # 2. IDENTIFY POSITIVE FACTORS
        for pf in score_result.positive_factors:
            positive_factors.append(
                RecommendationFactor(
                    criterion=pf.dimension,
                    reason=pf.explanation,
                    evidence_ids=pf.evidence_ids,
                )
            )
            supporting_evidence_ids.extend(pf.evidence_ids)

        # 3. IDENTIFY UNKNOWNS AND CRITICAL REVIEW ITEMS
        has_critical_unknown = False
        inferred_count = 0
        unknown_count = 0

        # Check Required Skills
        if scope.required_skills:
            req_eval = next(
                (c for c in deterministic_result.hard_constraints if c.name == "required_skills"),
                None,
            )
            ai_req = assessments_map.get("required_skills")
            if req_eval and req_eval.status == ConstraintStatus.UNKNOWN:
                if ai_req and ai_req.status == SemanticStatus.INFERRED:
                    inferred_count += 1
                    review_factors.append(
                        RecommendationFactor(
                            criterion="required_skills",
                            reason=f"Required skills inferred by AI: {ai_req.interpretation}",
                            is_critical=True,
                            evidence_ids=ai_req.supporting_evidence_ids,
                        )
                    )
                    supporting_evidence_ids.extend(ai_req.supporting_evidence_ids)
                elif ai_req and ai_req.status == SemanticStatus.CONFIRMED:
                    supporting_evidence_ids.extend(ai_req.supporting_evidence_ids)
                else:
                    has_critical_unknown = True
                    unknown_count += 1
                    review_factors.append(
                        RecommendationFactor(
                            criterion="required_skills",
                            reason="Required skills unconfirmed in job posting.",
                            is_critical=True,
                        )
                    )
                    unknown_factors.append(
                        RecommendationFactor(
                            criterion="required_skills",
                            reason="Required skills presence unknown.",
                            is_critical=True,
                        )
                    )

        # Check Compensation
        if scope.compensation and (
            scope.compensation.min_salary is not None
            or scope.compensation.min_hourly_rate is not None
            or scope.compensation.min_project_budget is not None
        ):
            comp_eval = next(
                (c for c in deterministic_result.hard_constraints if c.name == "compensation"),
                None,
            )
            if comp_eval and comp_eval.status == ConstraintStatus.UNKNOWN:
                has_critical_unknown = True
                unknown_count += 1
                review_factors.append(
                    RecommendationFactor(
                        criterion="compensation",
                        reason="Compensation details not stated in posting; requires manual verification.",
                        is_critical=True,
                        evidence_ids=comp_eval.evidence_ids,
                    )
                )
                unknown_factors.append(
                    RecommendationFactor(
                        criterion="compensation",
                        reason="Compensation unknown.",
                        is_critical=True,
                    )
                )

        # Check Work Arrangement (Critical if restricted)
        if len(scope.accepted_arrangements) < len(WorkArrangement):
            arr_eval = next(
                (c for c in deterministic_result.hard_constraints if c.name == "work_arrangement"),
                None,
            )
            if arr_eval and arr_eval.status == ConstraintStatus.UNKNOWN:
                has_critical_unknown = True
                unknown_count += 1
                review_factors.append(
                    RecommendationFactor(
                        criterion="work_arrangement",
                        reason="Work arrangement is unconfirmed in posting.",
                        is_critical=True,
                    )
                )
                unknown_factors.append(
                    RecommendationFactor(
                        criterion="work_arrangement",
                        reason="Work arrangement unknown.",
                        is_critical=True,
                    )
                )

        # Check Location (Critical if restricted)
        if len(scope.accepted_locations) < len(LocationType):
            loc_eval = next(
                (c for c in deterministic_result.hard_constraints if c.name == "location"),
                None,
            )
            if loc_eval and loc_eval.status == ConstraintStatus.UNKNOWN:
                has_critical_unknown = True
                unknown_count += 1
                review_factors.append(
                    RecommendationFactor(
                        criterion="location",
                        reason="Location / remote policy unconfirmed in posting.",
                        is_critical=True,
                    )
                )
                unknown_factors.append(
                    RecommendationFactor(
                        criterion="location",
                        reason="Location unknown.",
                        is_critical=True,
                    )
                )

        # Check Inferred Preferences
        for a in semantic_assessments:
            if a.status == SemanticStatus.INFERRED and a.criterion != "required_skills":
                inferred_count += 1
                review_factors.append(
                    RecommendationFactor(
                        criterion=a.criterion,
                        reason=f"Semantic preference inferred: {a.interpretation}",
                        is_critical=False,
                        evidence_ids=a.supporting_evidence_ids,
                    )
                )
                supporting_evidence_ids.extend(a.supporting_evidence_ids)

        # Non-critical unknown: Preferred Industry
        if scope.preferred_industries:
            ind_eval = next(
                (p for p in deterministic_result.preferences if p.name == "preferred_industries"),
                None,
            )
            if ind_eval and ind_eval.status != PreferenceStatus.MATCH:
                unknown_factors.append(
                    RecommendationFactor(
                        criterion="industry",
                        reason="Preferred industry not identified in job posting.",
                        is_critical=False,
                    )
                )
                unknown_count += 1

        # Non-critical unknowns from score breakdown
        for uf in score_result.unknown_factors:
            if not any(f.criterion in (uf.dimension, f"preferred_{uf.dimension}") for f in (review_factors + unknown_factors)):
                unknown_factors.append(
                    RecommendationFactor(
                        criterion=uf.dimension,
                        reason=uf.explanation,
                        is_critical=False,
                    )
                )
                unknown_count += 1

        # 4. RECOMMENDATION CONFIDENCE CALCULATION
        confidence = 1.0 - (unknown_count * 0.10) - (inferred_count * 0.05)
        if has_critical_unknown:
            confidence -= 0.15
        confidence = round(max(0.20, min(1.0, confidence)), 2)

        # 5. DECISION HIERARCHY
        min_threshold = max(75.0, scope.minimum_match_score)

        # Check if opportunity is CORE_FIT when evaluated against personalized capability profile
        is_cap_profile = any(s in scope.preferred_skills for s in (PRIMARY_CAPABILITIES + SECONDARY_CAPABILITIES))
        is_core_role = True
        if score_result.explanation.lower().startswith("real estate lead"):
            is_core_role = True
        elif is_cap_profile:
            exp_lower = score_result.explanation.lower()
            if "adjacent fit:" in exp_lower or "support fit:" in exp_lower or "low_fit_technical" in exp_lower:
                is_core_role = False
            elif "core fit:" in exp_lower:
                is_core_role = True
            else:
                title_val = next((e.value for e in evidence if e.category.value == "job_title"), "")
                content_val = " ".join(e.supporting_text for e in evidence if e.supporting_text)
                skills_val = [e.value for e in evidence if e.category.value in ("skill", "technology")]
                if title_val or skills_val:
                    cap_res = classify_role_and_capabilities(
                        job_title=title_val,
                        job_content=content_val,
                        extracted_skills=skills_val,
                        is_disqualified=(deterministic_result.status == EvaluationStatus.DISQUALIFIED),
                    )
                    is_core_role = (cap_res.role_fit == RoleFitClassification.CORE_FIT)
                else:
                    is_core_role = False

        if score_result.overall_score <= 55.0 or score_result.priority == PriorityTier.LOW:
            recommendation = Recommendation.SKIP
            summary = (
                f"Opportunity fit score ({score_result.overall_score}/100) or priority ({score_result.priority.value.upper()}) "
                f"is too low to warrant application effort."
            )
        elif has_critical_unknown or review_factors:
            recommendation = Recommendation.REVIEW
            reasons_text = "; ".join(rf.reason for rf in review_factors[:2])
            summary = (
                f"Opportunity fit is promising ({score_result.overall_score}/100), "
                f"but requires human review before applying. Needs verification: {reasons_text}."
            )
        elif not is_core_role:
            recommendation = Recommendation.REVIEW
            summary = (
                f"Opportunity match ({score_result.overall_score}/100) is strong but role is not CORE_FIT; "
                f"requires human review before applying."
            )
        elif confidence < 0.80:
            recommendation = Recommendation.REVIEW
            summary = (
                f"Opportunity fit ({score_result.overall_score}/100) is high but confidence ({confidence:.2f}) "
                f"is below 0.80 threshold; requires human review."
            )
        elif score_result.overall_score >= min_threshold:
            recommendation = Recommendation.APPLY
            summary = (
                f"Strong opportunity match ({score_result.overall_score}/100) "
                f"with high confidence and all critical requirements verified."
            )
        else:
            # Score between 55.0 and min_threshold
            recommendation = Recommendation.REVIEW
            summary = (
                f"Opportunity match ({score_result.overall_score}/100) is moderate; "
                f"recommended for review under {scope.priority_strategy.value} strategy."
            )

        return OpportunityRecommendationResult(
            recommendation=recommendation,
            opportunity_score=score_result.overall_score,
            priority=score_result.priority,
            eligibility_status=deterministic_result.status,
            confidence=confidence,
            summary_reason=summary,
            blocking_factors=tuple(blocking_factors),
            review_factors=tuple(review_factors),
            positive_factors=tuple(positive_factors),
            unknown_factors=tuple(unknown_factors),
            supporting_evidence_ids=tuple(dict.fromkeys(supporting_evidence_ids)),
        )
