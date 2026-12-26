from __future__ import annotations

import re
from typing import Any, Mapping, Sequence
from uuid import UUID

from app.domain.candidate_profile import (
    CandidateProfile,
    EvidenceState,
    get_verified_candidate_profile_v1_2,
)
from app.domain.candidate_suitability import (
    CandidateSuitabilityAssessment,
    SuitabilityDimensionResult,
    SuitabilityRecommendation,
)
from app.domain.evidence import Evidence, EvidenceCategory
from app.domain.opportunity import Opportunity
from app.domain.raw_document import RawDocument


class CandidateSuitabilityEvaluator:
    """
    Pure, deterministic evaluator implementing Stage B Candidate Suitability Engine v1.0.
    Evaluates an opportunity strictly FOR THE CANDIDATE based on Candidate Profile v1.2.
    Strictly decoupled from Stage A and side-effect free (zero database writes).
    """

    def __init__(self, profile: CandidateProfile | None = None) -> None:
        self._profile = profile or get_verified_candidate_profile_v1_2()

    @property
    def profile(self) -> CandidateProfile:
        return self._profile

    def evaluate(
        self,
        opportunity: Opportunity | Mapping[str, Any],
        raw_document: RawDocument | Mapping[str, Any],
        evidence_items: Sequence[Evidence] | Sequence[Mapping[str, Any]] = (),
    ) -> CandidateSuitabilityAssessment:
        """
        Evaluates the opportunity across all 12 suitability dimensions and
        produces an explainable CandidateSuitabilityAssessment.
        """
        title, content, location, remote_policy, employment_type = self._extract_document_fields(raw_document)

        # Extract structured text tokens and requirements from evidence if provided
        skills, technologies, requirements, caveats = self._extract_evidence_text(evidence_items)

        # Build full text representation for contextual inspection
        full_text = f"{title}\n{content}\n{' '.join(requirements)}\n{' '.join(caveats)}"
        full_text_lower = full_text.lower()
        title_lower = title.lower()

        # -------------------------------------------------------------
        # DIM-11: Deal-Breaker / Disqualification Gating Check First
        # -------------------------------------------------------------
        dim_11_result, blocker = self._evaluate_dim_11_deal_breakers(
            title_lower=title_lower,
            full_text_lower=full_text_lower,
            location=location,
        )
        if blocker:
            return CandidateSuitabilityAssessment(
                suitability_score=0.0,
                recommendation=SuitabilityRecommendation.DISQUALIFIED,
                confidence=1.0,
                dimensions=(dim_11_result,),
                badges=(f"DISQUALIFIED: {blocker}",),
                critical_blockers=(blocker,),
                review_reasons=(),
                positive_highlights=(),
                summary=f"Opportunity is disqualified due to explicit deal-breaker: {blocker}",
            )

        # -------------------------------------------------------------
        # Evaluate Remaining 11 Dimensions Deterministically
        # -------------------------------------------------------------
        dim_01 = self._evaluate_dim_01_core_capabilities(title_lower, full_text_lower, skills)
        dim_02 = self._evaluate_dim_02_experience_tenure(title_lower, full_text_lower, requirements)
        dim_03 = self._evaluate_dim_03_seniority_responsibility(title_lower, full_text_lower)
        dim_04 = self._evaluate_dim_04_responsibility_model(title_lower, full_text_lower)
        dim_05 = self._evaluate_dim_05_technical_scope(title_lower, full_text_lower, technologies)
        dim_06 = self._evaluate_dim_06_tool_gaps(title_lower, full_text_lower, technologies)
        dim_07 = self._evaluate_dim_07_geography_international(title_lower, full_text_lower, location, caveats)
        dim_08 = self._evaluate_dim_08_engagement_model(title_lower, full_text_lower, employment_type, remote_policy)
        dim_09 = self._evaluate_dim_09_company_environment(title_lower, full_text_lower)
        dim_10 = self._evaluate_dim_10_role_preference(title_lower, full_text_lower)
        dim_12 = self._evaluate_dim_12_degree_credentials(title_lower, full_text_lower, requirements)

        dimensions = (
            dim_01,
            dim_02,
            dim_03,
            dim_04,
            dim_05,
            dim_06,
            dim_07,
            dim_08,
            dim_09,
            dim_10,
            dim_11_result,
            dim_12,
        )

        # -------------------------------------------------------------
        # Compute Weighted Suitability Score
        # -------------------------------------------------------------
        weighted_score = sum(dim.score * dim.weight for dim in dimensions)
        suitability_score = round(max(0.0, min(100.0, weighted_score)), 2)

        # -------------------------------------------------------------
        # Collect Explainability Badges and Reasons
        # -------------------------------------------------------------
        badges: list[str] = []
        review_reasons: list[str] = []
        positive_highlights: list[str] = []

        for dim in dimensions:
            positive_highlights.extend(dim.positive_signals)
            review_reasons.extend(dim.negative_signals)
            review_reasons.extend(dim.learnable_gaps)

        # Determine Badges
        if "AI Agents / Automation" in dim_05.positive_signals or "n8n / Workflow Automation" in dim_05.positive_signals:
            badges.append("STRONG_FIT: AI_AGENTS_AND_AUTOMATION")
        if "Hands-on Function Owner" in dim_03.positive_signals or "Solo Marketer Scope" in dim_04.positive_signals:
            badges.append("STRONG_FIT: SOLO_MARKETER_OWNERSHIP")
        if "SEO & Modern Search" in dim_01.positive_signals or "Content Strategy & Copywriting" in dim_01.positive_signals:
            badges.append("STRONG_FIT: SEO_AND_CONTENT_STRATEGY")

        # Review Condition Badges
        if dim_12.learnable_gaps or "Bachelor's Degree / GPA Requirement" in dim_12.negative_signals:
            badges.append("REVIEW: CREDENTIAL_GATE")
        if dim_06.learnable_gaps:
            tools_str = ", ".join(dim_06.learnable_gaps)
            badges.append(f"REVIEW: TOOL_GAP ({tools_str} learnable)")
        if dim_07.negative_signals or any("Regional Target Review" in u for u in dim_07.unknowns):
            badges.append("REVIEW: ENGAGEMENT_CHECK")
        if any("Seniority Stretch" in s for s in dim_03.negative_signals):
            badges.append("REVIEW: SENIORITY_STRETCH")
        if any("People-Management Heavy" in s for s in dim_03.negative_signals):
            badges.append("REVIEW: PEOPLE_MANAGEMENT_INTENSITY")
        if "Consumer Subscription LTV Modeling" in dim_01.negative_signals or "Enterprise ABM Architecture" in dim_01.negative_signals:
            badges.append("REVIEW: SCOPE_STRETCH")

        # -------------------------------------------------------------
        # Determine Recommendation Tier
        # -------------------------------------------------------------
        recommendation: SuitabilityRecommendation
        has_credential_gate = any("CREDENTIAL_GATE" in b for b in badges)
        has_seniority_stretch = any("SENIORITY_STRETCH" in b for b in badges)
        has_scope_stretch = any("SCOPE_STRETCH" in b for b in badges)
        has_tool_gap = any("TOOL_GAP" in b for b in badges)
        has_engagement_check = any("ENGAGEMENT_CHECK" in b for b in badges)

        if suitability_score >= 90.0:
            if has_credential_gate or has_seniority_stretch or has_scope_stretch:
                recommendation = SuitabilityRecommendation.REVIEW
            elif has_tool_gap and has_engagement_check:
                recommendation = SuitabilityRecommendation.REVIEW
            elif has_tool_gap or has_engagement_check:
                recommendation = SuitabilityRecommendation.GOOD_FIT
            else:
                recommendation = SuitabilityRecommendation.STRONG_FIT
        elif suitability_score >= 75.0:
            if has_credential_gate or has_seniority_stretch or has_scope_stretch or (has_tool_gap and has_engagement_check):
                recommendation = SuitabilityRecommendation.REVIEW
            else:
                recommendation = SuitabilityRecommendation.GOOD_FIT
        elif suitability_score >= 60.0:
            recommendation = SuitabilityRecommendation.REVIEW
        else:
            recommendation = SuitabilityRecommendation.LOW_FIT

        confidence = 0.90 if len(requirements) > 0 else 0.75

        summary = (
            f"Stage B Suitability: {recommendation.value.upper()} (Score: {suitability_score}). "
            f"{len(positive_highlights)} positive signals, {len(review_reasons)} review considerations."
        )

        return CandidateSuitabilityAssessment(
            suitability_score=suitability_score,
            recommendation=recommendation,
            confidence=confidence,
            dimensions=dimensions,
            badges=tuple(badges),
            critical_blockers=(),
            review_reasons=tuple(review_reasons),
            positive_highlights=tuple(positive_highlights),
            summary=summary,
        )

    # -----------------------------------------------------------------
    # DIMENSIONAL EVALUATORS
    # -----------------------------------------------------------------

    def _evaluate_dim_01_core_capabilities(
        self, title_lower: str, full_text_lower: str, skills: Sequence[str]
    ) -> SuitabilityDimensionResult:
        weight = 0.20
        positives: list[str] = []
        negatives: list[str] = []

        # Check Core Demonstrated Stack in text
        if any(k in full_text_lower for k in ["seo", "search engine optimization", "ahrefs", "keyword research", "on-page"]):
            positives.append("SEO & Modern Search")
        if any(k in full_text_lower for k in ["content marketing", "content strategy", "copywriting", "copywriter", "editorial"]):
            positives.append("Content Strategy & Copywriting")
        if any(k in full_text_lower for k in ["google ads", "paid search", "google adwords", "ppc", "performance marketing"]):
            positives.append("Google Ads & Paid Search")
        if any(k in full_text_lower for k in ["google analytics", "analytics reporting", "traffic analysis", "web analytics"]):
            positives.append("Google Analytics & Measurement")
        if any(k in full_text_lower for k in ["cro", "conversion rate", "landing page", "funnel", "a/b test"]):
            positives.append("CRO & Funnel Optimization")
        if any(k in full_text_lower for k in ["marketing operations", "marketing ops", "gtm ops", "gtm operations"]):
            positives.append("Marketing & GTM Operations")
        if any(k in full_text_lower for k in ["marketing automation", "workflow automation", "n8n", "make.com", "zapier"]):
            positives.append("Marketing Automation")
        if any(k in full_text_lower for k in ["lead generation", "demand generation", "lead gen", "user acquisition"]):
            positives.append("Lead Generation")
        if "wordpress" in full_text_lower:
            positives.append("WordPress & CMS")

        # Also incorporate extracted structured skills
        for s in skills:
            s_lower = s.lower()
            if "seo" in s_lower and "SEO & Modern Search" not in positives:
                positives.append("SEO & Modern Search")
            elif "marketing automation" in s_lower and "Marketing Automation" not in positives:
                positives.append("Marketing Automation")
            elif "wordpress" in s_lower and "WordPress & CMS" not in positives:
                positives.append("WordPress & CMS")
            elif any(k in s_lower for k in ["content", "copywriting"]) and "Content Strategy & Copywriting" not in positives:
                positives.append("Content Strategy & Copywriting")
            elif any(k in s_lower for k in ["google ads", "paid search"]) and "Google Ads & Paid Search" not in positives:
                positives.append("Google Ads & Paid Search")

        # Check specialized scope stretches
        if "subscription" in title_lower and any(k in full_text_lower for k in ["ltv", "payback", "churn", "subscriber growth"]):
            negatives.append("Consumer Subscription LTV Modeling")
        if any(k in full_text_lower for k in ["abm", "account-based marketing"]) and "built the plays" in full_text_lower:
            negatives.append("Enterprise ABM Architecture")
        if "partner marketing" in title_lower or "ecosystem marketing" in title_lower:
            negatives.append("Partner Ecosystem Co-Marketing Specialization")

        # Score calculation
        match_count = len(positives)
        if match_count >= 3 and not negatives:
            score = 95.0
            state = EvidenceState.DEMONSTRATED
        elif match_count >= 2:
            score = 90.0 if not negatives else 78.0
            state = EvidenceState.DEMONSTRATED
        elif match_count >= 1:
            score = 80.0 if not negatives else 70.0
            state = EvidenceState.SOME_EXPERIENCE
        else:
            score = 55.0
            state = EvidenceState.TRANSFERABLE

        return SuitabilityDimensionResult(
            dimension_code="DIM-01",
            dimension_name="Core Capability Fit",
            score=score,
            weight=weight,
            evidence_state=state,
            positive_signals=tuple(positives),
            negative_signals=tuple(negatives),
            summary=f"Matched {match_count} demonstrated capabilities." + (f" Identified scope stretch: {', '.join(negatives)}." if negatives else ""),
        )

    def _evaluate_dim_02_experience_tenure(
        self, title_lower: str, full_text_lower: str, requirements: Sequence[str]
    ) -> SuitabilityDimensionResult:
        weight = 0.10
        positives: list[str] = []
        negatives: list[str] = []

        # Search for years of experience required
        years_matches = re.findall(r"(\d+)\+?\s*(?:years?|yrs?)(?:\s+of)?(?:\s+experience)?", full_text_lower)
        req_years = [int(m) for m in years_matches if int(m) <= 25]

        max_req = max(req_years) if req_years else None

        if max_req is None:
            score = 88.0
            state = EvidenceState.UNKNOWN
            positives.append("Experience tenure open/unstated (Candidate has 17y 5m)")
        elif max_req <= 8:
            score = 95.0
            state = EvidenceState.DEMONSTRATED
            positives.append(f"Candidate tenure (17y 5m) comfortably satisfies requirement ({max_req}+ years)")
        elif max_req <= 15:
            score = 92.0
            state = EvidenceState.DEMONSTRATED
            positives.append(f"Candidate tenure (17y 5m) satisfies senior requirement ({max_req}+ years)")
        else:
            score = 75.0
            state = EvidenceState.SOME_EXPERIENCE
            negatives.append(f"High specialized tenure requirement ({max_req}+ years)")

        if any(k in title_lower for k in ["junior", "jr.", "jr ", "coordinator", "entry"]):
            positives.append("Qualifies easily on experience for entry/junior role (Tenure surplus)")

        return SuitabilityDimensionResult(
            dimension_code="DIM-02",
            dimension_name="Experience Tenure Fit",
            score=score,
            weight=weight,
            evidence_state=state,
            positive_signals=tuple(positives),
            negative_signals=tuple(negatives),
            summary=f"Relational evaluation against candidate's 17y 5m cumulative experience.",
        )

    def _evaluate_dim_03_seniority_responsibility(
        self, title_lower: str, full_text_lower: str
    ) -> SuitabilityDimensionResult:
        weight = 0.10
        positives: list[str] = []
        negatives: list[str] = []

        # Determine baseline from title and contextual alignment
        if "principal" in title_lower:
            # Principal is a senior individual contributor (IC) role.
            # Evaluate based on domain alignment and technical scope.
            is_marketing_aligned = any(
                k in title_lower or k in full_text_lower
                for k in ["seo", "content", "growth", "marketing automation", "digital marketing", "web"]
            )
            is_excessive_tech_pmm = any(
                k in title_lower or k in full_text_lower
                for k in ["product marketing manager", "technical product", "data pipelines", "developer marketing", "competitive intelligence"]
            )
            if is_excessive_tech_pmm:
                score = 65.0
                state = EvidenceState.SOME_EXPERIENCE
                negatives.append("Principal Seniority Stretch (Technical PMM Specialization Gap)")
            elif is_marketing_aligned and any(k in full_text_lower for k in ["hands-on", "individual contributor", "builder", "execute", "solo", "audit"]):
                score = 88.0
                state = EvidenceState.DEMONSTRATED
                positives.append("Hands-on Principal IC Scope (Functionally Aligned)")
            else:
                score = 75.0
                state = EvidenceState.TRANSFERABLE
                positives.append("Principal Senior IC Scope")

        elif any(k in title_lower for k in ["director", "vp", "vice president"]):
            # Director / VP is generally avoided unless unusually hands-on and aligned
            if any(k in full_text_lower for k in ["hands-on", "individual contributor", "solo", "player-coach", "execute campaigns"]):
                score = 78.0
                state = EvidenceState.TRANSFERABLE
                positives.append("Hands-on Director/VP Scope (Aligned Execution)")
            else:
                score = 55.0
                state = EvidenceState.SOME_EXPERIENCE
                negatives.append("Director/VP Seniority Stretch")

        elif "head of" in title_lower:
            # Case-by-case: Check if hands-on marketing function owner vs executive hierarchy
            is_hands_on = any(k in full_text_lower for k in ["ai agent", "automation", "hands-on", "builder", "solo", "wordpress", "execute", "roll up your sleeves"])
            is_exec_hierarchy = any(k in full_text_lower for k in ["managing people managers", "executive leadership", "board reporting", "manage a department"])
            if is_hands_on and not is_exec_hierarchy:
                score = 92.0
                state = EvidenceState.DEMONSTRATED
                positives.append("Hands-on Function Owner (Head of Marketing)")
            elif is_exec_hierarchy:
                score = 60.0
                state = EvidenceState.SOME_EXPERIENCE
                negatives.append("Head of Marketing Executive Hierarchy Scope")
            else:
                score = 78.0
                state = EvidenceState.SOME_EXPERIENCE
                positives.append("Head of Marketing (Functional Leadership)")

        elif any(k in title_lower for k in ["lead", "growth lead"]):
            score = 94.0
            state = EvidenceState.DEMONSTRATED
            positives.append("Hands-on Lead Role (Solo Operator Pattern)")

        elif any(k in title_lower for k in ["manager", "marketing manager"]):
            score = 92.0
            state = EvidenceState.DEMONSTRATED
            positives.append("Manager / Consultant Tier (Secondary Target)")

        elif any(k in title_lower for k in ["specialist", "strategist", "analyst", "copywriter"]):
            score = 95.0
            state = EvidenceState.DEMONSTRATED
            positives.append("Specialist / Mid-Level Tier (Primary Target)")

        else:
            score = 85.0
            state = EvidenceState.TRANSFERABLE
            positives.append("Standard Professional Seniority")

        # Contextual People Management Intensity Check (across all roles)
        team_size_matches = re.findall(r"manage\s+(?:a\s+)?team\s+of\s+(\d+)", full_text_lower)
        large_team = any(int(s) >= 5 for s in team_size_matches)
        heavy_mgmt_keywords = any(
            k in full_text_lower
            for k in [
                "managing people managers",
                "manage a large team",
                "direct reports across multiple departments",
                "hire, train, and manage a team of",
                "oversee a department of",
                "performance reviews, compensation, and career pathing for a team",
            ]
        )
        if large_team or heavy_mgmt_keywords:
            score = max(35.0, score - 25.0)
            negatives.append("People-Management Heavy Bureaucracy")

        return SuitabilityDimensionResult(
            dimension_code="DIM-03",
            dimension_name="Seniority / Responsibility Fit",
            score=score,
            weight=weight,
            evidence_state=state,
            positive_signals=tuple(positives),
            negative_signals=tuple(negatives),
            summary="Evaluated seniority hierarchy and functional ownership vs people management bureaucracy.",
        )

    def _evaluate_dim_04_responsibility_model(
        self, title_lower: str, full_text_lower: str
    ) -> SuitabilityDimensionResult:
        weight = 0.10
        positives: list[str] = []
        negatives: list[str] = []

        if any(k in full_text_lower for k in ["hands-on", "builder mindset", "standing up", "roll up your sleeves", "doer", "solo"]):
            positives.append("Solo Marketer Scope (Direct Execution)")
        if any(k in full_text_lower for k in ["own the", "responsible for generating", "manage campaigns", "optimize funnels"]):
            positives.append("Functional Marketing Ownership")

        if any(k in full_text_lower for k in ["executive oversight", "board reporting", "managing people managers"]):
            negatives.append("Executive Corporate Administration")

        score = 95.0 if positives and not negatives else (85.0 if not negatives else 65.0)
        state = EvidenceState.DEMONSTRATED if positives else EvidenceState.TRANSFERABLE

        return SuitabilityDimensionResult(
            dimension_code="DIM-04",
            dimension_name="Responsibility Model Fit",
            score=score,
            weight=weight,
            evidence_state=state,
            positive_signals=tuple(positives),
            negative_signals=tuple(negatives),
            summary="Evaluated day-to-day execution model (builder/operator vs corporate administration).",
        )

    def _evaluate_dim_05_technical_scope(
        self, title_lower: str, full_text_lower: str, technologies: Sequence[str]
    ) -> SuitabilityDimensionResult:
        weight = 0.10
        positives: list[str] = []
        negatives: list[str] = []

        if any(k in full_text_lower for k in ["n8n", "make.com", "automation", "zapier"]):
            positives.append("n8n / Workflow Automation")
        if any(k in full_text_lower for k in ["ai agent", "ai workflow", "prompt", "llm", "chatgpt", "claude"]):
            positives.append("AI Agents / Automation")
        if any(k in full_text_lower for k in ["wordpress", "gutenberg", "cms"]):
            positives.append("WordPress / Web Implementation")
        if any(k in full_text_lower for k in ["html", "css", "javascript", "api", "webhook"]):
            positives.append("Marketing Technology & Web Implementation")

        # Heavy engineering check
        if any(k in title_lower for k in ["software engineer", "backend engineer", "python developer", "devops"]):
            negatives.append("Specialist Engineering Role (Outside Marketing Scope)")
            score = 30.0
            state = EvidenceState.SOME_EXPERIENCE
        else:
            score = 95.0 if positives else 85.0
            state = EvidenceState.DEMONSTRATED if positives else EvidenceState.TRANSFERABLE

        return SuitabilityDimensionResult(
            dimension_code="DIM-05",
            dimension_name="Technical Scope Fit",
            score=score,
            weight=weight,
            evidence_state=state,
            positive_signals=tuple(positives),
            negative_signals=tuple(negatives),
            summary="Assessed technical alignment (marketing tech/AI workflows vs pure software engineering).",
        )

    def _evaluate_dim_06_tool_gaps(
        self, title_lower: str, full_text_lower: str, technologies: Sequence[str]
    ) -> SuitabilityDimensionResult:
        weight = 0.08
        positives: list[str] = []
        learnables: list[str] = []
        unknowns: list[str] = []

        # Demonstrated tools
        for tool in ["Google Ads", "Google Analytics", "WordPress", "n8n", "Make"]:
            if tool.lower() in full_text_lower:
                positives.append(f"Demonstrated: {tool}")

        # Learnable tools
        if "hubspot" in full_text_lower:
            learnables.append("HubSpot")
        if "lemlist" in full_text_lower:
            learnables.append("Lemlist")
        if "sales navigator" in full_text_lower:
            learnables.append("Sales Navigator")

        # Critical Epistemic Boundary: GA4
        if "ga4" in full_text_lower or "google analytics 4" in full_text_lower:
            unknowns.append("GA4 specific expertise unverified (Google Analytics is demonstrated)")

        # Scoring
        if positives and not learnables:
            score = 95.0
            state = EvidenceState.DEMONSTRATED
        elif positives and learnables:
            score = 84.0
            state = EvidenceState.LEARNABLE
        elif learnables:
            score = 78.0
            state = EvidenceState.LEARNABLE
        else:
            score = 85.0
            state = EvidenceState.TRANSFERABLE

        return SuitabilityDimensionResult(
            dimension_code="DIM-06",
            dimension_name="Tool Gaps Fit",
            score=score,
            weight=weight,
            evidence_state=state,
            positive_signals=tuple(positives),
            unknowns=tuple(unknowns),
            learnable_gaps=tuple(learnables),
            summary=f"Tools evaluated: {len(positives)} demonstrated, {len(learnables)} learnable gaps.",
        )

    def _evaluate_dim_07_geography_international(
        self, title_lower: str, full_text_lower: str, location: str, caveats: Sequence[str]
    ) -> SuitabilityDimensionResult:
        weight = 0.08
        positives: list[str] = []
        negatives: list[str] = []
        unknowns: list[str] = []

        # Positive international delivery
        positives.append("International B2B remote delivery from India supported")

        # Check for explicit physical residency or in-person requirements
        if any(k in full_text_lower for k in ["must reside in germany", "must be located in germany", "german residency required"]):
            negatives.append("Explicit Germany Residency Mandated")
        elif any(k in full_text_lower for k in ["must reside in the us", "us citizenship required", "security clearance required"]):
            negatives.append("Explicit Domestic Citizenship/Residency Mandated")
        elif any("germany" in c.lower() for c in caveats):
            unknowns.append("Regional Target Review (Germany targeting noted)")
        elif any(any(k in c.lower() for k in ["latam", "brazil", "paris"]) for c in caveats):
            unknowns.append("Regional Target Review (Check remote contractor viability)")

        if negatives:
            score = 40.0
            state = EvidenceState.SOME_EXPERIENCE
        elif unknowns:
            score = 78.0
            state = EvidenceState.UNKNOWN
        else:
            score = 95.0
            state = EvidenceState.DEMONSTRATED

        return SuitabilityDimensionResult(
            dimension_code="DIM-07",
            dimension_name="Geography / International Engagement Fit",
            score=score,
            weight=weight,
            evidence_state=state,
            positive_signals=tuple(positives),
            negative_signals=tuple(negatives),
            unknowns=tuple(unknowns),
            summary="Evaluated international remote delivery vs explicit local residency mandates.",
        )

    def _evaluate_dim_08_engagement_model(
        self, title_lower: str, full_text_lower: str, employment_type: str, remote_policy: str
    ) -> SuitabilityDimensionResult:
        weight = 0.06
        positives: list[str] = []

        if any(k in employment_type.lower() for k in ["contract", "freelance"]) or "freelance" in title_lower:
            score = 98.0
            state = EvidenceState.DEMONSTRATED
            positives.append("Freelance / B2B Contractor (#1 Preferred Engagement)")
        elif "part-time" in employment_type.lower() or "part time" in title_lower:
            score = 85.0
            state = EvidenceState.DEMONSTRATED
            positives.append("Part-Time Engagement (Acceptable)")
        else:
            score = 90.0
            state = EvidenceState.DEMONSTRATED
            positives.append("Full-Time Remote (Acceptable via B2B/EOR)")

        return SuitabilityDimensionResult(
            dimension_code="DIM-08",
            dimension_name="International Engagement Model Fit",
            score=score,
            weight=weight,
            evidence_state=state,
            positive_signals=tuple(positives),
            summary="Evaluated contract structure against candidate's ranked preferences.",
        )

    def _evaluate_dim_09_company_environment(
        self, title_lower: str, full_text_lower: str
    ) -> SuitabilityDimensionResult:
        weight = 0.05
        positives: list[str] = []

        if any(k in full_text_lower for k in ["startup", "seed", "series a", "fast-growing", "early-stage"]):
            score = 95.0
            positives.append("Startup / High-Growth Environment (Rank 1 Preference)")
        elif any(k in full_text_lower for k in ["agency", "client accounts", "multi-client"]):
            score = 92.0
            positives.append("Agency Environment (Demonstrated Experience)")
        elif any(k in full_text_lower for k in ["small team", "small business", "boutique"]):
            score = 95.0
            positives.append("Small Team / Business (Rank 2-3 Preference)")
        elif any(k in full_text_lower for k in ["enterprise", "fortune 500", "global corporation"]):
            score = 75.0
            positives.append("Large Enterprise (Viable if scope remains hands-on)")
        else:
            score = 88.0
            positives.append("Standard Professional Environment")

        return SuitabilityDimensionResult(
            dimension_code="DIM-09",
            dimension_name="Company Environment Fit",
            score=score,
            weight=weight,
            evidence_state=EvidenceState.DEMONSTRATED,
            positive_signals=tuple(positives),
            summary="Evaluated company size/type against candidate environment preferences.",
        )

    def _evaluate_dim_10_role_preference(
        self, title_lower: str, full_text_lower: str
    ) -> SuitabilityDimensionResult:
        weight = 0.08
        positives: list[str] = []

        if any(k in title_lower for k in ["ai", "automation", "operations", "ops", "marketing ops"]):
            score = 98.0
            positives.append("AI Marketing Operations / Automation (Top Target Direction)")
        elif any(k in title_lower for k in ["growth", "growth lead", "growth marketing"]):
            score = 95.0
            positives.append("Growth Marketing (Strong Direction)")
        elif any(k in title_lower for k in ["content", "seo", "copywriter"]):
            score = 95.0
            positives.append("Content Strategy & SEO (Core Demonstrated Foundation)")
        elif any(k in title_lower for k in ["digital marketing", "performance marketing", "events"]):
            score = 90.0
            positives.append("General Digital Marketing")
        else:
            score = 80.0
            positives.append("Adjacent Marketing Target")

        return SuitabilityDimensionResult(
            dimension_code="DIM-10",
            dimension_name="Role Preference Fit",
            score=score,
            weight=weight,
            evidence_state=EvidenceState.DEMONSTRATED,
            positive_signals=tuple(positives),
            summary="Evaluated role alignment with candidate's short-term target career direction.",
        )

    def _evaluate_dim_11_deal_breakers(
        self, title_lower: str, full_text_lower: str, location: str
    ) -> tuple[SuitabilityDimensionResult, str | None]:
        weight = 0.0  # Acts as gating override

        # 1. Digital PR as core job
        if any(k in title_lower for k in ["public relations", "pr specialist", "media relations", "pr manager", "digital media public relations"]):
            blocker = "Digital PR / Traditional PR Focus (Explicit Deal-Breaker)"
            result = SuitabilityDimensionResult(
                dimension_code="DIM-11",
                dimension_name="Deal-Breaker Check",
                score=0.0,
                weight=weight,
                evidence_state=EvidenceState.DEMONSTRATED,
                negative_signals=(blocker,),
                summary="Explicit deal-breaker triggered: Digital PR.",
            )
            return result, blocker

        # 2. Cold-calling heavy sales
        if any(k in full_text_lower for k in ["cold call", "cold-calling 50+", "dialer", "outbound calling volume"]):
            blocker = "Cold-Calling Heavy Sales (Explicit Deal-Breaker)"
            result = SuitabilityDimensionResult(
                dimension_code="DIM-11",
                dimension_name="Deal-Breaker Check",
                score=0.0,
                weight=weight,
                evidence_state=EvidenceState.DEMONSTRATED,
                negative_signals=(blocker,),
                summary="Explicit deal-breaker triggered: Cold calling.",
            )
            return result, blocker

        # 3. Pure software engineering / Python dev
        if any(k in title_lower for k in ["software engineer", "python developer", "backend engineer", "devops", "systems engineer"]):
            blocker = "Pure Software / Systems Engineering (Explicit Non-Target)"
            result = SuitabilityDimensionResult(
                dimension_code="DIM-11",
                dimension_name="Deal-Breaker Check",
                score=0.0,
                weight=weight,
                evidence_state=EvidenceState.DEMONSTRATED,
                negative_signals=(blocker,),
                summary="Explicit deal-breaker triggered: Software engineering.",
            )
            return result, blocker

        # 4. Prohibited geography: Pakistan
        if "pakistan" in location.lower() or "pakistan" in full_text_lower:
            blocker = "Pakistan Geographic Exclusion"
            result = SuitabilityDimensionResult(
                dimension_code="DIM-11",
                dimension_name="Deal-Breaker Check",
                score=0.0,
                weight=weight,
                evidence_state=EvidenceState.DEMONSTRATED,
                negative_signals=(blocker,),
                summary="Explicit deal-breaker triggered: Pakistan location.",
            )
            return result, blocker

        # No deal-breakers found
        result = SuitabilityDimensionResult(
            dimension_code="DIM-11",
            dimension_name="Deal-Breaker Check",
            score=100.0,
            weight=weight,
            evidence_state=EvidenceState.DEMONSTRATED,
            positive_signals=("Zero deal-breakers detected",),
            summary="Zero deal-breakers detected. Passed gating check.",
        )
        return result, None

    def _evaluate_dim_12_degree_credentials(
        self, title_lower: str, full_text_lower: str, requirements: Sequence[str]
    ) -> SuitabilityDimensionResult:
        weight = 0.05
        positives: list[str] = []
        negatives: list[str] = []
        learnables: list[str] = []

        # Check for explicit degree requirements in requirements or text
        has_degree_req = any("bachelor" in r.lower() or "degree" in r.lower() for r in requirements) or "bachelor's degree" in full_text_lower
        has_gpa_req = any("gpa" in r.lower() for r in requirements) or "gpa:" in full_text_lower or "gpa " in full_text_lower

        if has_degree_req and has_gpa_req:
            score = 65.0
            state = EvidenceState.SOME_EXPERIENCE
            negatives.append("Bachelor's Degree / GPA Requirement")
            learnables.append("Bachelor's Degree & GPA Required (Candidate holds Technical Diploma)")
        elif has_degree_req:
            score = 75.0
            state = EvidenceState.SOME_EXPERIENCE
            negatives.append("Bachelor's Degree Required (Candidate holds Technical Diploma with 17+ years experience)")
        else:
            score = 95.0
            state = EvidenceState.DEMONSTRATED
            positives.append("No rigid degree gates detected (Technical Engineering Diploma fully sufficient)")

        return SuitabilityDimensionResult(
            dimension_code="DIM-12",
            dimension_name="Degree / Credential Requirements Fit",
            score=score,
            weight=weight,
            evidence_state=state,
            positive_signals=tuple(positives),
            negative_signals=tuple(negatives),
            learnable_gaps=tuple(learnables),
            summary="Evaluated candidate's Technical Engineering Diploma against job educational mandates.",
        )

    # -----------------------------------------------------------------
    # HELPERS
    # -----------------------------------------------------------------

    @staticmethod
    def _extract_document_fields(
        raw_document: Any,
    ) -> tuple[str, str, str, str, str]:
        title = ""
        content = ""
        location = ""
        remote_policy = ""
        employment_type = ""

        if isinstance(raw_document, Mapping):
            title = str(raw_document.get("title", ""))
            content = str(raw_document.get("content", "")) or str(raw_document.get("raw_content", ""))
            location = str(raw_document.get("location", ""))
            remote_policy = str(raw_document.get("remote_policy", ""))
            employment_type = str(raw_document.get("employment_type", ""))
        else:
            title = getattr(raw_document, "title", "")
            content = getattr(raw_document, "content", "")
            location = getattr(raw_document, "location", "")
            remote_policy = getattr(raw_document, "remote_policy", "")
            employment_type = getattr(raw_document, "employment_type", "")

            raw_content = getattr(raw_document, "raw_content", None)
            if raw_content:
                if not content:
                    content = str(raw_content)
                if isinstance(raw_content, str) and (raw_content.startswith("{") or raw_content.startswith("[")):
                    try:
                        import json
                        parsed = json.loads(raw_content)
                        if isinstance(parsed, dict):
                            title = title or str(parsed.get("title", ""))
                            content = content if content != raw_content else str(parsed.get("content", "") or parsed.get("description", "") or raw_content)
                            location = location or str(parsed.get("location", ""))
                            remote_policy = remote_policy or str(parsed.get("remote_policy", ""))
                            employment_type = employment_type or str(parsed.get("employment_type", ""))
                    except Exception:
                        pass
        return str(title), str(content), str(location), str(remote_policy), str(employment_type)

    @staticmethod
    def _get_str(obj: Any, key: str, default: str = "") -> str:
        if isinstance(obj, Mapping):
            val = obj.get(key, default)
        else:
            val = getattr(obj, key, default)
        return str(val) if val is not None else default

    @staticmethod
    def _extract_evidence_text(
        evidence_items: Sequence[Evidence] | Sequence[Mapping[str, Any]]
    ) -> tuple[list[str], list[str], list[str], list[str]]:
        skills: list[str] = []
        technologies: list[str] = []
        requirements: list[str] = []
        caveats: list[str] = []

        for item in evidence_items:
            if isinstance(item, Mapping):
                cat = item.get("category")
                content = str(item.get("content", "") or item.get("value", "") or item.get("supporting_text", ""))
            else:
                cat = getattr(item, "category", None)
                content = str(getattr(item, "content", "") or getattr(item, "value", "") or getattr(item, "supporting_text", ""))

            cat_val = getattr(cat, "value", str(cat)).lower() if cat else ""

            if cat_val in ["skills", "skill"]:
                skills.append(content)
            elif cat_val in ["technologies", "technology"]:
                technologies.append(content)
            elif cat_val in ["requirements", "requirement", "experience"]:
                requirements.append(content)
            elif cat_val in ["caveats", "caveat", "location"]:
                caveats.append(content)

        return skills, technologies, requirements, caveats
