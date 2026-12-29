from __future__ import annotations

from typing import Sequence
from uuid import UUID

from app.domain.ai_semantic_assessment import SemanticAssessment, SemanticStatus
from app.domain.application_scope import ApplicationScope, PriorityStrategy, WorkArrangement
from app.domain.capability_profile import (
    PRIMARY_CAPABILITIES,
    SECONDARY_CAPABILITIES,
    TECHNICAL_SUPPORT_CAPABILITIES,
    CapabilityMatchResult,
    RoleFitClassification,
    classify_role_and_capabilities,
)
from app.domain.evidence import Evidence
from app.domain.opportunity_score import (
    DimensionScore,
    OpportunityScoreResult,
    PriorityTier,
    ScoreFactor,
    ScoreFactorType,
)
from app.profiles.loader import load_market_profile
from app.profiles.scorer import ProfileLeadScorer
from app.services.application_scope_evaluator import (
    ConstraintStatus,
    DeterministicEvaluationResult,
    EvaluationStatus,
    PreferenceStatus,
)


class OpportunityScoringService:
    """
    Evaluates and calculates a transparent, normalized opportunity score (0-100)
    and priority tier based on ApplicationScope, deterministic evaluation, and AI semantic signals.
    """

    def score(
        self,
        scope: ApplicationScope,
        deterministic_result: DeterministicEvaluationResult,
        semantic_assessments: Sequence[SemanticAssessment] = (),
        evidence: Sequence[Evidence] = (),
    ) -> OpportunityScoreResult:
        evidence_list = list(evidence)
        assessments_map = {a.criterion: a for a in semantic_assessments}

        is_disqualified = deterministic_result.status == EvaluationStatus.DISQUALIFIED

        # 1. Calculate Dimension Scores & Factors
        dimension_scores: list[DimensionScore] = []
        positive_factors: list[ScoreFactor] = []
        negative_factors: list[ScoreFactor] = []
        unknown_factors: list[ScoreFactor] = []

        # Extract job title, content and skills from evidence
        title_val = ""
        content_val = ""
        skills_val: list[str] = []
        for ev in evidence_list:
            if ev.category.value == "job_title":
                title_val = ev.value
            elif ev.category.value in ("skill", "technology"):
                skills_val.append(ev.value)
            if ev.supporting_text:
                content_val += f" {ev.supporting_text}"

        cap_result = classify_role_and_capabilities(
            job_title=title_val,
            job_content=content_val,
            extracted_skills=skills_val,
            is_disqualified=is_disqualified,
        )

        weights = self._get_weights_for_strategy(scope.priority_strategy)

        # Dimension: Required Skills
        self._score_required_skills(
            scope,
            deterministic_result,
            assessments_map.get("required_skills"),
            weights.get("required_skills", 0.25),
            dimension_scores,
            positive_factors,
            negative_factors,
            unknown_factors,
        )

        # Dimension: Preferred Skills
        self._score_preferred_skills(
            scope,
            deterministic_result,
            assessments_map.get("preferred_skills"),
            weights.get("preferred_skills", 0.15),
            dimension_scores,
            positive_factors,
            negative_factors,
            unknown_factors,
            cap_result=cap_result,
        )

        # Dimension: Work Arrangement
        self._score_work_arrangement(
            scope,
            deterministic_result,
            assessments_map.get("work_arrangement"),
            weights.get("work_arrangement", 0.15),
            dimension_scores,
            positive_factors,
            negative_factors,
            unknown_factors,
        )

        # Dimension: Location
        self._score_location(
            scope,
            deterministic_result,
            assessments_map.get("location"),
            weights.get("location", 0.15),
            dimension_scores,
            positive_factors,
            negative_factors,
            unknown_factors,
        )

        # Dimension: Compensation
        self._score_compensation(
            scope,
            deterministic_result,
            assessments_map.get("compensation"),
            weights.get("compensation", 0.15),
            dimension_scores,
            positive_factors,
            negative_factors,
            unknown_factors,
        )

        # Dimension: Experience
        self._score_experience(
            scope,
            deterministic_result,
            assessments_map.get("experience"),
            weights.get("experience", 0.10),
            dimension_scores,
            positive_factors,
            negative_factors,
            unknown_factors,
        )

        # Dimension: Industry
        self._score_industry(
            scope,
            deterministic_result,
            assessments_map.get("preferred_industries"),
            weights.get("industry", 0.05),
            dimension_scores,
            positive_factors,
            negative_factors,
            unknown_factors,
        )

        # 2. Reconcile Final Score
        if not is_disqualified and self._is_real_estate_lead(scope, evidence_list):
            return self._score_real_estate_lead(scope, evidence_list)

        is_cap_profile = any(s in scope.preferred_skills for s in (PRIMARY_CAPABILITIES + SECONDARY_CAPABILITIES))
        if is_disqualified:
            overall_score = 0.0
            priority = PriorityTier.DISQUALIFIED
            is_eligible = False
            explanation = "Opportunity is disqualified due to confirmed hard constraint violations."
            if deterministic_result.disqualification_reasons:
                explanation += f" Reasons: {'; '.join(deterministic_result.disqualification_reasons)}"
        elif is_cap_profile and cap_result.role_fit == RoleFitClassification.LOW_FIT_TECHNICAL:
            # Enforce Role-Identity Gate: Technical engineering roles without marketing/SEO/automation context are capped < 60
            raw_score = sum(ds.weighted_score for ds in dimension_scores)
            overall_score = round(max(0.0, min(55.0, raw_score)), 2)
            priority = PriorityTier.LOW
            is_eligible = True
            explanation = (
                f"Opportunity classified as LOW_FIT_TECHNICAL ({title_val or 'Technical role'}). "
                f"Lacks core marketing/SEO/WordPress/automation identity. Score capped at {overall_score}/100."
            )
        elif is_cap_profile and cap_result.role_fit == RoleFitClassification.CORE_FIT:
            raw_score = sum(ds.weighted_score for ds in dimension_scores)
            overall_score = round(max(0.0, min(100.0, max(raw_score, cap_result.weighted_capability_score))), 2)
            priority = PriorityTier.HIGH if overall_score >= 80.0 else PriorityTier.MEDIUM
            is_eligible = True
            explanation = (
                f"Opportunity scored {overall_score}/100 with priority {priority.value.upper()} "
                f"under {scope.priority_strategy.value} strategy. {cap_result.explanation}"
            )
        elif is_cap_profile and cap_result.role_fit == RoleFitClassification.ADJACENT_FIT:
            raw_score = sum(ds.weighted_score for ds in dimension_scores)
            overall_score = round(max(0.0, min(88.0, max(raw_score, cap_result.weighted_capability_score))), 2)
            priority = PriorityTier.HIGH if overall_score >= 80.0 else PriorityTier.MEDIUM
            is_eligible = True
            explanation = (
                f"Opportunity scored {overall_score}/100 with priority {priority.value.upper()} "
                f"under {scope.priority_strategy.value} strategy. {cap_result.explanation}"
            )
        elif is_cap_profile and cap_result.role_fit == RoleFitClassification.SUPPORT_FIT:
            raw_score = sum(ds.weighted_score for ds in dimension_scores)
            if getattr(cap_result, "is_marketing_identity", False):
                # General Marketing role with sparse specialized evidence: approved range 65.0 - 72.0
                overall_score = round(max(65.0, min(72.0, max(raw_score, cap_result.weighted_capability_score))), 2)
                priority = PriorityTier.MEDIUM
                is_eligible = True
                explanation = (
                    f"Opportunity classified as General Marketing (SUPPORT_FIT) with sparse evidence ({title_val or 'Marketing role'}). "
                    f"Score dynamically capped at {overall_score}/100. Reviewable."
                )
            else:
                # Strict Non-Marketing SUPPORT_FIT Gate: Capped <= 60.0, Priority LOW
                overall_score = round(max(0.0, min(60.0, raw_score)), 2)
                priority = PriorityTier.LOW
                is_eligible = True
                explanation = (
                    f"Opportunity classified as SUPPORT_FIT ({title_val or 'Support/general role'}). "
                    f"Lacks core marketing/SEO/growth alignment. Score capped at {overall_score}/100."
                )
        else:
            raw_score = sum(ds.weighted_score for ds in dimension_scores)
            overall_score = round(max(0.0, min(100.0, raw_score)), 2)
            is_eligible = True

            if overall_score >= 80.0:
                priority = PriorityTier.HIGH
            elif overall_score >= 60.0:
                priority = PriorityTier.MEDIUM
            else:
                priority = PriorityTier.LOW

            explanation = (
                f"Opportunity scored {overall_score}/100 with priority {priority.value.upper()} "
                f"under {scope.priority_strategy.value} strategy."
            )

        return OpportunityScoreResult(
            overall_score=overall_score,
            priority=priority,
            is_eligible=is_eligible,
            dimension_scores=tuple(dimension_scores),
            positive_factors=tuple(positive_factors),
            negative_factors=tuple(negative_factors),
            unknown_factors=tuple(unknown_factors),
            daily_opportunity_target=scope.daily_opportunity_target,
            priority_strategy=scope.priority_strategy,
            explanation=explanation,
        )

    def _get_weights_for_strategy(self, strategy: PriorityStrategy) -> dict[str, float]:
        if strategy == PriorityStrategy.STRONGEST_SKILL_MATCH:
            return {
                "required_skills": 0.40,
                "preferred_skills": 0.25,
                "work_arrangement": 0.10,
                "location": 0.10,
                "compensation": 0.05,
                "experience": 0.05,
                "industry": 0.05,
            }
        elif strategy == PriorityStrategy.HIGHEST_REMUNERATION:
            return {
                "compensation": 0.40,
                "work_arrangement": 0.15,
                "required_skills": 0.15,
                "location": 0.10,
                "preferred_skills": 0.10,
                "experience": 0.05,
                "industry": 0.05,
            }
        elif strategy == PriorityStrategy.FASTEST_INCOME:
            return {
                "work_arrangement": 0.35,
                "compensation": 0.25,
                "required_skills": 0.15,
                "location": 0.10,
                "preferred_skills": 0.10,
                "experience": 0.025,
                "industry": 0.025,
            }
        else:  # BALANCED
            return {
                "required_skills": 0.25,
                "preferred_skills": 0.15,
                "work_arrangement": 0.15,
                "location": 0.15,
                "compensation": 0.15,
                "experience": 0.10,
                "industry": 0.05,
            }

    @staticmethod
    def _is_real_estate_lead(
        scope: ApplicationScope,
        evidence_list: Sequence[Evidence],
    ) -> bool:
        """Detect whether the scope or extracted evidence represents a real-estate lead."""
        if any("real estate" in ind.lower() for ind in scope.preferred_industries):
            return True

        title_text = " ".join(e.value for e in evidence_list if e.category.value == "job_title").lower()
        if any(tok in title_text for tok in ("real estate", "property advisor", "leasing director", "brokerage")):
            return True

        re_markers = {
            "commercial real estate",
            "residential",
            "mixed-use",
            "development plots",
            "off-market",
            "maharera",
            "k-rera",
            "up-rera",
            "hrera",
            "ts-rera",
            "rera",
            "deal structuring",
            "loi",
            "building permit",
            "multifamily",
            "grade a office",
            "commercial lease",
            "carpet area",
            "cap rate",
            "noi",
        }
        skills_lower = {e.value.lower() for e in evidence_list if e.category.value in ("skill", "technology")}
        return len(skills_lower & re_markers) >= 2

    @staticmethod
    def _select_market_profile_name(combined_text: str) -> str | None:
        """Infer india_real_estate vs us_real_estate when regional markers are unambiguous."""
        lowered = combined_text.lower()
        india_markers = (
            "maharera",
            "k-rera",
            "up-rera",
            "hrera",
            "ts-rera",
            "rera",
            "mumbai",
            "thane",
            "mira road",
            "kanakia",
            "beverly park",
            "shanti park",
            "hatkesh",
            "ghodbunder",
            "bengaluru",
            "whitefield",
            "pune",
            "hyderabad",
            "gurugram",
            "noida",
            "chennai",
            "ahmedabad",
            "lakhs",
            "crores",
            "carpet area",
            "bhk",
        )
        if any(m in lowered for m in india_markers):
            return "india_real_estate"
        us_markers = (
            "building permit",
            "zip code",
            "cap rate",
            "austin",
            "miami",
            "dallas",
            "phoenix",
            "charlotte",
            "denver",
            "atlanta",
            "nashville",
            "tampa",
            "houston",
            "chicago",
            "new york",
            "brickell",
            "triple net",
            "broker of record",
            "multifamily",
        )
        if any(m in lowered for m in us_markers):
            return "us_real_estate"
        return None

    def _score_real_estate_lead(
        self,
        scope: ApplicationScope,
        evidence_list: Sequence[Evidence],
    ) -> OpportunityScoreResult:
        """Score a real-estate lead directly via ProfileLeadScorer without marketing caps."""
        title_val = next((e.value for e in evidence_list if e.category.value == "job_title"), "")
        loc_vals = [e.value for e in evidence_list if e.category.value == "location"]
        skill_vals = [e.value for e in evidence_list if e.category.value in ("skill", "technology")]
        salary_vals = [e.value for e in evidence_list if e.category.value == "salary"]
        support_texts = list(dict.fromkeys(e.supporting_text for e in evidence_list if e.supporting_text))

        combined_text = " ".join([title_val, *loc_vals, *skill_vals, *salary_vals, *support_texts])
        profile_name = self._select_market_profile_name(combined_text)
        profile = load_market_profile(profile_name)
        scorer = ProfileLeadScorer(profile)

        skills_lower = {s.lower() for s in skill_vals}
        property_type = next(
            (
                pt
                for pt in ("Commercial Real Estate", "Mixed-Use", "Residential", "Development Plots", "Multifamily", "Grade A Office")
                if pt.lower() in skills_lower
            ),
            None,
        )
        rera_authority = next(
            (auth for auth in ("MahaRERA", "K-RERA", "UP-RERA", "HRERA", "TS-RERA") if auth.lower() in skills_lower),
            None,
        )

        record = {
            "id": str(evidence_list[0].source_document_id) if evidence_list else "lead",
            "title": title_val or "Real Estate Lead",
            "location": ", ".join(dict.fromkeys(loc_vals)),
            "property_type": property_type,
            "rera_authority": rera_authority,
            "raw_content": combined_text,
        }
        re_score = scorer.score_record(record)

        weights = profile.scoring_weights
        dimension_scores = tuple(
            DimensionScore(
                dimension=dim_name,
                score=round((pts / (weights[dim_name] * 100.0)) * 100.0, 2) if weights.get(dim_name) else 0.0,
                weight=float(weights.get(dim_name, 0.0)),
                weighted_score=round(float(pts), 2),
                explanation=f"Market profile '{profile.market}' score for {dim_name}.",
                is_unknown=(pts == 0.0),
            )
            for dim_name, pts in re_score.dimension_scores.items()
        )

        if re_score.disqualified:
            priority = PriorityTier.DISQUALIFIED
        elif re_score.priority_tier == "high":
            priority = PriorityTier.HIGH
        elif re_score.priority_tier == "medium":
            priority = PriorityTier.MEDIUM
        else:
            priority = PriorityTier.LOW

        positive_factors = tuple(
            ScoreFactor(
                dimension=dim_name,
                factor_type=ScoreFactorType.POSITIVE,
                contribution=round(float(pts), 2),
                explanation=f"{dim_name} contributed {pts:.2f} points under {profile.market} profile.",
            )
            for dim_name, pts in re_score.dimension_scores.items()
            if pts > 0.0
        )

        explanation = (
            f"Real Estate Lead ({profile.market.upper()} profile): scored {re_score.total_score}/100 "
            f"with priority {priority.value.upper()}. "
            f"Matched keywords: {', '.join(re_score.matched_keywords) or 'none'}; "
            f"locations: {', '.join(re_score.matched_locations) or 'none'}."
        )

        return OpportunityScoreResult(
            overall_score=re_score.total_score,
            priority=priority,
            is_eligible=not re_score.disqualified,
            dimension_scores=dimension_scores,
            positive_factors=positive_factors,
            negative_factors=(),
            unknown_factors=(),
            daily_opportunity_target=scope.daily_opportunity_target,
            priority_strategy=scope.priority_strategy,
            explanation=explanation,
        )

    # --- Dimension Scoring Methods ---

    def _score_required_skills(
        self,
        scope: ApplicationScope,
        det_result: DeterministicEvaluationResult,
        ai_assessment: SemanticAssessment | None,
        weight: float,
        dimension_scores: list[DimensionScore],
        positive_factors: list[ScoreFactor],
        negative_factors: list[ScoreFactor],
        unknown_factors: list[ScoreFactor],
    ) -> None:
        det_eval = next((c for c in det_result.hard_constraints if c.name == "required_skills"), None)
        ev_ids = det_eval.evidence_ids if det_eval else ()

        if not scope.required_skills:
            score = 100.0
            explanation = "No mandatory skills specified in scope."
        elif det_eval and det_eval.status == ConstraintStatus.PASS:
            score = 100.0
            explanation = f"All required skills verified: {', '.join(scope.required_skills)}."
            positive_factors.append(
                ScoreFactor(
                    dimension="required_skills",
                    factor_type=ScoreFactorType.POSITIVE,
                    contribution=score * weight,
                    explanation=explanation,
                    evidence_ids=ev_ids,
                )
            )
        elif ai_assessment:
            if ai_assessment.status == SemanticStatus.CONFIRMED:
                score = 100.0 * ai_assessment.confidence
                explanation = f"AI confirmed required skills match: {ai_assessment.interpretation}."
                positive_factors.append(
                    ScoreFactor(
                        dimension="required_skills",
                        factor_type=ScoreFactorType.POSITIVE,
                        contribution=score * weight,
                        explanation=explanation,
                        evidence_ids=ai_assessment.supporting_evidence_ids,
                    )
                )
            elif ai_assessment.status == SemanticStatus.INFERRED:
                score = 80.0 * ai_assessment.confidence
                explanation = f"AI inferred required skills match: {ai_assessment.interpretation}."
                positive_factors.append(
                    ScoreFactor(
                        dimension="required_skills",
                        factor_type=ScoreFactorType.POSITIVE,
                        contribution=score * weight,
                        explanation=explanation,
                        evidence_ids=ai_assessment.supporting_evidence_ids,
                    )
                )
            elif ai_assessment.status == SemanticStatus.CONTRADICTED:
                score = 0.0
                explanation = f"Required skills contradicted: {ai_assessment.interpretation}."
                negative_factors.append(
                    ScoreFactor(
                        dimension="required_skills",
                        factor_type=ScoreFactorType.NEGATIVE,
                        contribution=-20.0,
                        explanation=explanation,
                        evidence_ids=ai_assessment.supporting_evidence_ids,
                    )
                )
            else:
                score = 50.0
                explanation = "Required skills unconfirmed in job posting."
                unknown_factors.append(
                    ScoreFactor(
                        dimension="required_skills",
                        factor_type=ScoreFactorType.UNKNOWN,
                        contribution=0.0,
                        explanation=explanation,
                    )
                )
        else:
            score = 50.0
            explanation = "Required skills presence is unconfirmed."
            unknown_factors.append(
                ScoreFactor(
                    dimension="required_skills",
                    factor_type=ScoreFactorType.UNKNOWN,
                    contribution=0.0,
                    explanation=explanation,
                )
            )

        dimension_scores.append(
            DimensionScore(
                dimension="required_skills",
                score=score,
                weight=weight,
                weighted_score=round(score * weight, 2),
                explanation=explanation,
                is_unknown=score == 50.0 and bool(scope.required_skills),
            )
        )

    def _score_preferred_skills(
        self,
        scope: ApplicationScope,
        det_result: DeterministicEvaluationResult,
        ai_assessment: SemanticAssessment | None,
        weight: float,
        dimension_scores: list[DimensionScore],
        positive_factors: list[ScoreFactor],
        negative_factors: list[ScoreFactor],
        unknown_factors: list[ScoreFactor],
        cap_result: CapabilityMatchResult | None = None,
    ) -> None:
        if not scope.preferred_skills:
            dimension_scores.append(
                DimensionScore(
                    dimension="preferred_skills",
                    score=100.0,
                    weight=weight,
                    weighted_score=round(100.0 * weight, 2),
                    explanation="No preferred skills configured.",
                )
            )
            return

        # Check if capability profile matching applies
        is_cap_profile = any(s in scope.preferred_skills for s in (PRIMARY_CAPABILITIES + SECONDARY_CAPABILITIES))
        if cap_result and (is_cap_profile or cap_result.role_fit == RoleFitClassification.LOW_FIT_TECHNICAL):
            score = cap_result.weighted_capability_score
            explanation = cap_result.explanation

            if score >= 70.0:
                positive_factors.append(
                    ScoreFactor(
                        dimension="preferred_skills",
                        factor_type=ScoreFactorType.POSITIVE,
                        contribution=score * weight,
                        explanation=explanation,
                    )
                )
            elif score >= 50.0:
                positive_factors.append(
                    ScoreFactor(
                        dimension="preferred_skills",
                        factor_type=ScoreFactorType.POSITIVE,
                        contribution=score * weight,
                        explanation=explanation,
                    )
                )
            else:
                negative_factors.append(
                    ScoreFactor(
                        dimension="preferred_skills",
                        factor_type=ScoreFactorType.NEGATIVE,
                        contribution=-5.0,
                        explanation=explanation,
                    )
                )

            dimension_scores.append(
                DimensionScore(
                    dimension="preferred_skills",
                    score=score,
                    weight=weight,
                    weighted_score=round(score * weight, 2),
                    explanation=explanation,
                )
            )
            return

        pref_eval = next((p for p in det_result.preferences if p.name == "preferred_skills"), None)
        matched_count = len(pref_eval.matched_items) if pref_eval else 0
        total_pref = len(scope.preferred_skills)

        if matched_count > 0:
            score = round((matched_count / total_pref) * 100.0, 2)
            explanation = f"Matched {matched_count}/{total_pref} preferred skills: {', '.join(pref_eval.matched_items)}."
            positive_factors.append(
                ScoreFactor(
                    dimension="preferred_skills",
                    factor_type=ScoreFactorType.POSITIVE,
                    contribution=score * weight,
                    explanation=explanation,
                    evidence_ids=pref_eval.evidence_ids if pref_eval else (),
                )
            )
        elif ai_assessment and ai_assessment.status == SemanticStatus.INFERRED:
            score = round(70.0 * ai_assessment.confidence, 2)
            explanation = f"AI inferred preferred skill alignment: {ai_assessment.interpretation}."
            positive_factors.append(
                ScoreFactor(
                    dimension="preferred_skills",
                    factor_type=ScoreFactorType.POSITIVE,
                    contribution=score * weight,
                    explanation=explanation,
                    evidence_ids=ai_assessment.supporting_evidence_ids,
                )
            )
        else:
            score = 30.0
            explanation = "None of the preferred skills were identified."
            negative_factors.append(
                ScoreFactor(
                    dimension="preferred_skills",
                    factor_type=ScoreFactorType.NEGATIVE,
                    contribution=-10.0,
                    explanation=explanation,
                )
            )

        dimension_scores.append(
            DimensionScore(
                dimension="preferred_skills",
                score=score,
                weight=weight,
                weighted_score=round(score * weight, 2),
                explanation=explanation,
            )
        )

    def _score_work_arrangement(
        self,
        scope: ApplicationScope,
        det_result: DeterministicEvaluationResult,
        ai_assessment: SemanticAssessment | None,
        weight: float,
        dimension_scores: list[DimensionScore],
        positive_factors: list[ScoreFactor],
        negative_factors: list[ScoreFactor],
        unknown_factors: list[ScoreFactor],
    ) -> None:
        det_eval = next((c for c in det_result.hard_constraints if c.name == "work_arrangement"), None)
        pref_eval = next((p for p in det_result.preferences if p.name == "preferred_arrangements"), None)

        if pref_eval and pref_eval.status == PreferenceStatus.MATCH:
            score = 100.0
            explanation = f"Matches preferred work arrangement ({', '.join(pref_eval.matched_items)})."
            positive_factors.append(
                ScoreFactor(
                    dimension="work_arrangement",
                    factor_type=ScoreFactorType.POSITIVE,
                    contribution=score * weight,
                    explanation=explanation,
                    evidence_ids=pref_eval.evidence_ids,
                )
            )
        elif det_eval and det_eval.status == ConstraintStatus.PASS:
            # Special bonus for flexible arrangements in FASTEST_INCOME mode
            if scope.priority_strategy == PriorityStrategy.FASTEST_INCOME:
                score = 90.0
            else:
                score = 80.0
            explanation = det_eval.reason
            positive_factors.append(
                ScoreFactor(
                    dimension="work_arrangement",
                    factor_type=ScoreFactorType.POSITIVE,
                    contribution=score * weight,
                    explanation=explanation,
                    evidence_ids=det_eval.evidence_ids,
                )
            )
        elif det_eval and det_eval.status == ConstraintStatus.UNKNOWN:
            score = 50.0
            explanation = "Work arrangement not explicitly stated in document."
            unknown_factors.append(
                ScoreFactor(
                    dimension="work_arrangement",
                    factor_type=ScoreFactorType.UNKNOWN,
                    contribution=0.0,
                    explanation=explanation,
                )
            )
        else:
            score = 0.0
            explanation = "Work arrangement is not accepted in application scope."
            negative_factors.append(
                ScoreFactor(
                    dimension="work_arrangement",
                    factor_type=ScoreFactorType.NEGATIVE,
                    contribution=-20.0,
                    explanation=explanation,
                )
            )

        dimension_scores.append(
            DimensionScore(
                dimension="work_arrangement",
                score=score,
                weight=weight,
                weighted_score=round(score * weight, 2),
                explanation=explanation,
                is_unknown=score == 50.0,
            )
        )

    def _score_location(
        self,
        scope: ApplicationScope,
        det_result: DeterministicEvaluationResult,
        ai_assessment: SemanticAssessment | None,
        weight: float,
        dimension_scores: list[DimensionScore],
        positive_factors: list[ScoreFactor],
        negative_factors: list[ScoreFactor],
        unknown_factors: list[ScoreFactor],
    ) -> None:
        pref_eval = next((p for p in det_result.preferences if p.name == "preferred_locations"), None)
        det_eval = next((c for c in det_result.hard_constraints if c.name == "location"), None)

        if pref_eval and pref_eval.status == PreferenceStatus.MATCH:
            score = 100.0
            explanation = f"Matches preferred location setup ({', '.join(pref_eval.matched_items)})."
            positive_factors.append(
                ScoreFactor(
                    dimension="location",
                    factor_type=ScoreFactorType.POSITIVE,
                    contribution=score * weight,
                    explanation=explanation,
                    evidence_ids=pref_eval.evidence_ids,
                )
            )
        elif det_eval and det_eval.status == ConstraintStatus.PASS:
            score = 80.0
            explanation = det_eval.reason
            positive_factors.append(
                ScoreFactor(
                    dimension="location",
                    factor_type=ScoreFactorType.POSITIVE,
                    contribution=score * weight,
                    explanation=explanation,
                    evidence_ids=det_eval.evidence_ids,
                )
            )
        elif det_eval and det_eval.status == ConstraintStatus.UNKNOWN:
            score = 50.0
            explanation = "Location/remote policy unconfirmed."
            unknown_factors.append(
                ScoreFactor(
                    dimension="location",
                    factor_type=ScoreFactorType.UNKNOWN,
                    contribution=0.0,
                    explanation=explanation,
                )
            )
        else:
            score = 0.0
            explanation = "Location setup is not accepted in application scope."
            negative_factors.append(
                ScoreFactor(
                    dimension="location",
                    factor_type=ScoreFactorType.NEGATIVE,
                    contribution=-20.0,
                    explanation=explanation,
                )
            )

        dimension_scores.append(
            DimensionScore(
                dimension="location",
                score=score,
                weight=weight,
                weighted_score=round(score * weight, 2),
                explanation=explanation,
                is_unknown=score == 50.0,
            )
        )

    def _score_compensation(
        self,
        scope: ApplicationScope,
        det_result: DeterministicEvaluationResult,
        ai_assessment: SemanticAssessment | None,
        weight: float,
        dimension_scores: list[DimensionScore],
        positive_factors: list[ScoreFactor],
        negative_factors: list[ScoreFactor],
        unknown_factors: list[ScoreFactor],
    ) -> None:
        det_eval = next((c for c in det_result.hard_constraints if c.name == "compensation"), None)

        if not scope.compensation or (
            scope.compensation.min_salary is None
            and scope.compensation.min_hourly_rate is None
            and scope.compensation.min_project_budget is None
        ):
            score = 100.0
            explanation = "No minimum compensation constraint specified."
        elif det_eval and det_eval.status == ConstraintStatus.PASS:
            score = 100.0
            explanation = det_eval.reason
            positive_factors.append(
                ScoreFactor(
                    dimension="compensation",
                    factor_type=ScoreFactorType.POSITIVE,
                    contribution=score * weight,
                    explanation=explanation,
                    evidence_ids=det_eval.evidence_ids,
                )
            )
        elif det_eval and det_eval.status == ConstraintStatus.UNKNOWN:
            score = 50.0
            explanation = "Compensation details not provided in job posting."
            unknown_factors.append(
                ScoreFactor(
                    dimension="compensation",
                    factor_type=ScoreFactorType.UNKNOWN,
                    contribution=0.0,
                    explanation=explanation,
                )
            )
        else:
            score = 0.0
            explanation = "Offered compensation is below minimum threshold."
            negative_factors.append(
                ScoreFactor(
                    dimension="compensation",
                    factor_type=ScoreFactorType.NEGATIVE,
                    contribution=-30.0,
                    explanation=explanation,
                )
            )

        dimension_scores.append(
            DimensionScore(
                dimension="compensation",
                score=score,
                weight=weight,
                weighted_score=round(score * weight, 2),
                explanation=explanation,
                is_unknown=score == 50.0,
            )
        )

    def _score_experience(
        self,
        scope: ApplicationScope,
        det_result: DeterministicEvaluationResult,
        ai_assessment: SemanticAssessment | None,
        weight: float,
        dimension_scores: list[DimensionScore],
        positive_factors: list[ScoreFactor],
        negative_factors: list[ScoreFactor],
        unknown_factors: list[ScoreFactor],
    ) -> None:
        det_eval = next((c for c in det_result.hard_constraints if c.name == "experience"), None)

        if scope.min_years_experience is None:
            score = 100.0
            explanation = "No minimum experience constraint specified."
        elif det_eval and det_eval.status == ConstraintStatus.PASS:
            score = 100.0
            explanation = det_eval.reason
            positive_factors.append(
                ScoreFactor(
                    dimension="experience",
                    factor_type=ScoreFactorType.POSITIVE,
                    contribution=score * weight,
                    explanation=explanation,
                    evidence_ids=det_eval.evidence_ids,
                )
            )
        elif det_eval and det_eval.status == ConstraintStatus.UNKNOWN:
            score = 50.0
            explanation = "Experience requirement not stated."
            unknown_factors.append(
                ScoreFactor(
                    dimension="experience",
                    factor_type=ScoreFactorType.UNKNOWN,
                    contribution=0.0,
                    explanation=explanation,
                )
            )
        else:
            score = 0.0
            explanation = "Experience requirement below threshold."
            negative_factors.append(
                ScoreFactor(
                    dimension="experience",
                    factor_type=ScoreFactorType.NEGATIVE,
                    contribution=-20.0,
                    explanation=explanation,
                )
            )

        dimension_scores.append(
            DimensionScore(
                dimension="experience",
                score=score,
                weight=weight,
                weighted_score=round(score * weight, 2),
                explanation=explanation,
                is_unknown=score == 50.0,
            )
        )

    def _score_industry(
        self,
        scope: ApplicationScope,
        det_result: DeterministicEvaluationResult,
        ai_assessment: SemanticAssessment | None,
        weight: float,
        dimension_scores: list[DimensionScore],
        positive_factors: list[ScoreFactor],
        negative_factors: list[ScoreFactor],
        unknown_factors: list[ScoreFactor],
    ) -> None:
        pref_eval = next((p for p in det_result.preferences if p.name == "preferred_industries"), None)

        if not scope.preferred_industries:
            dimension_scores.append(
                DimensionScore(
                    dimension="industry",
                    score=100.0,
                    weight=weight,
                    weighted_score=round(100.0 * weight, 2),
                    explanation="No preferred industries specified.",
                )
            )
            return

        if pref_eval and pref_eval.status == PreferenceStatus.MATCH:
            score = 100.0
            explanation = f"Matches preferred industry ({', '.join(pref_eval.matched_items)})."
            positive_factors.append(
                ScoreFactor(
                    dimension="industry",
                    factor_type=ScoreFactorType.POSITIVE,
                    contribution=score * weight,
                    explanation=explanation,
                    evidence_ids=pref_eval.evidence_ids,
                )
            )
        else:
            score = 40.0
            explanation = "Preferred industry not identified."
            negative_factors.append(
                ScoreFactor(
                    dimension="industry",
                    factor_type=ScoreFactorType.NEGATIVE,
                    contribution=-5.0,
                    explanation=explanation,
                )
            )

        dimension_scores.append(
            DimensionScore(
                dimension="industry",
                score=score,
                weight=weight,
                weighted_score=round(score * weight, 2),
                explanation=explanation,
            )
        )
