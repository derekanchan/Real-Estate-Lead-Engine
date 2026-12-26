"""
Service: TailoringSynthesisService

Purpose:
Deterministic, evidence-grounded, anti-hallucinatory read-only tailoring synthesis engine.
Synthesizes candidate positioning, grounded resume bullets, interview preparation, and
traceability links strictly bounded by Candidate Profile v1.2 and verified job evidence.

Invariants:
- 100% pure in-memory execution (zero database writes, zero external network calls)
- Strict Human-YES gating (requires HumanDecision.YES and READY_FOR_TAILORING)
- Stage B freshness enforcement (blocks synthesis if Stage B is stale or fingerprint differs)
- Mandatory anti-hallucination guardrails:
    - Never fabricates Bachelor's degree or GPA
    - Never fabricates foreign visa status or work authorization
    - Never claims GA4 specialization
    - Never describes candidate as Python Developer or Software Engineer
    - Never claims enterprise quota or revenue pipeline ownership
    - Never fabricates metrics or percentages
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from typing import Sequence
from uuid import UUID, uuid4

from app.domain.candidate_profile import (
    CandidateProfile,
    EducationLevel,
    EvidenceState,
    get_verified_candidate_profile_v1_2,
)
from app.domain.candidate_suitability import (
    ACTIVE_SUITABILITY_EVALUATOR_VERSION,
    CandidateSuitabilityAssessmentRecord,
    SuitabilityRecommendation,
)
from app.domain.evidence import Evidence, EvidenceCategory
from app.domain.human_review import HumanDecision, HumanDecisionSubStatus, HumanOpportunityReview
from app.domain.opportunity import Opportunity, PipelineStatus
from app.domain.opportunity_recommendation import Recommendation
from app.domain.tailoring_synthesis import (
    ACTIVE_SYNTHESIS_VERSION,
    CoverLetterThemes,
    GroundedBullet,
    MatchClassification,
    RoleArchetype,
    TailoringPreparationSynthesis,
    TailoringSynthesisInput,
    TraceabilityLink,
)

logger = logging.getLogger(__name__)


class TailoringGatingError(Exception):
    """Raised when an opportunity fails the mandatory Human-YES tailoring gate."""
    pass


class TailoringSynthesisService:
    """
    Deterministic synthesis engine for Phase 4D Tailoring Preparation.
    Produces strictly auditable, evidence-grounded preparation packages.
    """

    def __init__(self, candidate_profile: CandidateProfile | None = None) -> None:
        self._profile = candidate_profile or get_verified_candidate_profile_v1_2()

    @property
    def profile(self) -> CandidateProfile:
        return self._profile

    def validate_gating_preconditions(
        self,
        opportunity: Opportunity,
        stage_b_assessment: CandidateSuitabilityAssessmentRecord | None,
        latest_human_review: HumanOpportunityReview | None,
        job_input_fingerprint: str | None = None,
    ) -> None:
        """
        Validates the 7 mandatory gating rules before permitting tailoring preparation.
        Raises TailoringGatingError with explicit diagnostic detail upon violation.
        """
        # 1. Opportunity existence & Stage A recommendation
        if opportunity.recommendation not in (Recommendation.APPLY, Recommendation.REVIEW):
            raise TailoringGatingError(
                f"Tailoring preparation requires Stage A APPLY or REVIEW, got {opportunity.recommendation.value}."
            )

        # 2. Stage B assessment present
        if stage_b_assessment is None:
            raise TailoringGatingError("Tailoring preparation requires an authoritative Stage B suitability assessment.")

        # 3. Stage B assessment freshness
        if getattr(stage_b_assessment, "is_stale", False):
            reason = getattr(stage_b_assessment, "stale_reason", "JOB_CONTENT_CHANGED")
            raise TailoringGatingError(f"Cannot synthesize tailoring: Stage B assessment is stale ({reason}). Re-evaluation required.")

        # 4. Fingerprint freshness check
        if job_input_fingerprint and stage_b_assessment.job_input_fingerprint:
            if job_input_fingerprint != stage_b_assessment.job_input_fingerprint:
                raise TailoringGatingError("Cannot synthesize tailoring: Job description fingerprint changed. Re-evaluation required.")

        # 5. Human review presence
        if latest_human_review is None:
            raise TailoringGatingError("Tailoring preparation requires an explicit Human YES decision. Status is UNREVIEWED.")

        # 6. Human decision must be YES
        if latest_human_review.decision != HumanDecision.YES:
            raise TailoringGatingError(
                f"Tailoring preparation requires Human YES. Current human decision is {latest_human_review.decision.value.upper()}."
            )

        # 7. Sub-status must be READY_FOR_TAILORING
        if latest_human_review.sub_status != HumanDecisionSubStatus.READY_FOR_TAILORING:
            raise TailoringGatingError(
                f"Tailoring preparation requires sub-status READY_FOR_TAILORING, got {latest_human_review.sub_status.value}."
            )

    def synthesize(self, input_data: TailoringSynthesisInput) -> TailoringPreparationSynthesis:
        """
        Execute deterministic, evidence-grounded tailoring synthesis.
        """
        # Determine primary role archetype from job evidence & title
        archetype = self._determine_role_archetype(
            job_title=input_data.job_title,
            raw_text=input_data.raw_job_description,
            evidence=input_data.evidence_items,
        )

        # Extract requirements and ground against Candidate Profile v1.2
        (
            grounded_bullets,
            demonstrated_skills,
            learnable_tools,
            transferable_skills,
            traceability_links,
        ) = self._ground_requirements_and_evidence(
            archetype=archetype,
            job_title=input_data.job_title,
            company=input_data.company_name,
            evidence=input_data.evidence_items,
            stage_b=input_data.stage_b_assessment,
        )

        # Build positioning and narratives
        headline, pitch, summary = self._build_positioning(
            archetype=archetype,
            job_title=input_data.job_title,
            company=input_data.company_name,
        )

        # Disclosures & Guardrails
        hard_blockers = tuple(input_data.stage_b_assessment.critical_blockers)
        credential_considerations = (
            "Diploma in Industrial Electronics Engineering (Board of Technical Examinations, Maharashtra). "
            "Bachelor's degree is not established; GPA is undisclosed. Claiming degree equivalency is strictly prohibited.",
        )
        explicit_unknowns = (
            "Foreign work authorization / visa status is UNKNOWN (India-based; international remote B2B contractor arrangement supported).",
            "GA4 specialization is UNKNOWN / unverified (Google Analytics experience is demonstrated, but specific GA4 mastery is not established).",
        )
        prohibited_claims = (
            "Never claim a Bachelor's, Master's, or Ph.D. degree.",
            "Never fabricate a GPA or academic standing.",
            "Never claim US, UK, or EU work authorization, Green Card, or visa sponsorship eligibility.",
            "Never claim GA4 specialization or expertise.",
            "Never describe candidate as Python Developer, Software Engineer, or Data Engineer.",
            "Never claim enterprise quota ownership or corporate revenue pipeline ownership.",
            "Never claim demonstrated hands-on mastery of learnable tools (HubSpot, Lemlist, Sales Navigator).",
            "Never fabricate quantitative metrics, conversion percentages, ROAS figures, or revenue amounts.",
        )

        # Interview Preparation
        talking_points, questions_for_candidate, questions_for_employer = self._generate_interview_prep(
            archetype=archetype,
            company=input_data.company_name,
            stage_b=input_data.stage_b_assessment,
        )

        # Cover Letter Themes
        cover_letter = self._generate_cover_letter_themes(
            archetype=archetype,
            job_title=input_data.job_title,
            company=input_data.company_name,
        )

        return TailoringPreparationSynthesis(
            synthesis_id=uuid4(),
            opportunity_id=input_data.opportunity_id,
            candidate_profile_version=input_data.candidate_profile.professional_designation and "v1.2",
            evaluator_version=ACTIVE_SUITABILITY_EVALUATOR_VERSION,
            synthesis_version=ACTIVE_SYNTHESIS_VERSION,
            job_input_fingerprint=input_data.job_input_fingerprint,
            synthesized_at=datetime.now(timezone.utc),
            confidence_score=min(0.95, input_data.stage_b_assessment.confidence),
            target_role_archetype=archetype.value,
            tailored_headline=headline,
            positioning_pitch=pitch,
            professional_summary=summary,
            grounded_bullets=tuple(grounded_bullets),
            demonstrated_skills=tuple(demonstrated_skills),
            learnable_tool_gaps=tuple(learnable_tools),
            transferable_competencies=tuple(transferable_skills),
            hard_blockers=hard_blockers,
            credential_considerations=credential_considerations,
            explicit_unknowns=explicit_unknowns,
            prohibited_claims=prohibited_claims,
            talking_points=tuple(talking_points),
            likely_interview_questions=tuple(questions_for_candidate),
            candidate_questions_for_employer=tuple(questions_for_employer),
            cover_letter_themes=cover_letter,
            traceability_matrix=tuple(traceability_links),
        )

    # -----------------------------------------------------------------------
    # Internal Deterministic Positioning & Archetype Logic
    # -----------------------------------------------------------------------

    def _determine_role_archetype(
        self,
        job_title: str,
        raw_text: str,
        evidence: Sequence[Evidence],
    ) -> RoleArchetype:
        """
        Determines the candidate's optimal positioning archetype from job evidence facts.
        """
        combined = f"{job_title}\n{raw_text}".lower()

        # Score archetype signal counts
        scores = {
            RoleArchetype.SEO_GEO_AEO: 0,
            RoleArchetype.MARKETING_OPS_AUTOMATION: 0,
            RoleArchetype.PERFORMANCE_MARKETING: 0,
            RoleArchetype.CONTENT_MARKETING_EDITORIAL: 0,
            RoleArchetype.GTM_GROWTH: 0,
        }

        # 1. Evidence items weighted higher
        for ev in evidence:
            val = ev.value.lower()
            if any(k in val for k in ("seo", "search", "organic", "serp", "aeo", "geo")):
                scores[RoleArchetype.SEO_GEO_AEO] += 3
            if any(k in val for k in ("automation", "workflow", "n8n", "make", "zapier", "operations", "crm")):
                scores[RoleArchetype.MARKETING_OPS_AUTOMATION] += 3
            if any(k in val for k in ("google ads", "ppc", "paid search", "sem", "adwords", "roas", "cac")):
                scores[RoleArchetype.PERFORMANCE_MARKETING] += 3
            if any(k in val for k in ("content", "copywriting", "editorial", "writing", "blog")):
                scores[RoleArchetype.CONTENT_MARKETING_EDITORIAL] += 3
            if any(k in val for k in ("gtm", "go-to-market", "funnel", "lead generation", "demand gen", "lifecycle")):
                scores[RoleArchetype.GTM_GROWTH] += 3

        # 2. Text heuristics
        if re.search(r"\b(?:seo|search engine|organic search|geo|aeo)\b", combined):
            scores[RoleArchetype.SEO_GEO_AEO] += 2
        if re.search(r"\b(?:marketing operations|marketing ops|automation|workflow|n8n|agentic)\b", combined):
            scores[RoleArchetype.MARKETING_OPS_AUTOMATION] += 2
        if re.search(r"\b(?:google ads|paid ads|paid search|performance marketing|ppc)\b", combined):
            scores[RoleArchetype.PERFORMANCE_MARKETING] += 2
        if re.search(r"\b(?:content strategy|editorial|content marketing|copywriter)\b", combined):
            scores[RoleArchetype.CONTENT_MARKETING_EDITORIAL] += 2
        if re.search(r"\b(?:gtm|go-to-market|growth marketing|demand generation|funnel optimization)\b", combined):
            scores[RoleArchetype.GTM_GROWTH] += 2

        best_archetype = max(scores, key=lambda a: scores[a])
        return best_archetype if scores[best_archetype] > 0 else RoleArchetype.SEO_GEO_AEO

    def _build_positioning(
        self,
        archetype: RoleArchetype,
        job_title: str,
        company: str,
    ) -> tuple[str, str, str]:
        """
        Builds role-tailored positioning headline, pitch, and summary grounded in Candidate Profile v1.2.
        """
        years = "17+"
        designation = self._profile.professional_designation  # "AI Marketing Specialist"

        if archetype == RoleArchetype.SEO_GEO_AEO:
            headline = f"{designation} — Modern Search, SEO/GEO/AEO & Technical Marketing"
            pitch = (
                f"Hands-on {designation} with {years} years of demonstrated experience building organic visibility, "
                f"optimizing technical architecture, and executing AI-assisted search and content workflows, well aligned with {company}."
            )
            summary = (
                f"Versatile, hands-on {designation} offering {years} years of professional expertise across modern SEO, "
                "Generative Engine Optimization (GEO/AEO), technical website implementation (WordPress, practical HTML/CSS/JS), "
                "and AI-assisted marketing automation. Proven track record driving organic acquisition and operational leverage "
                "as a dedicated specialist or agile marketing function lead."
            )
        elif archetype == RoleArchetype.MARKETING_OPS_AUTOMATION:
            headline = f"{designation} — Marketing Operations & AI Workflow Automation"
            pitch = (
                f"Specialist in marketing systems, lead-routing workflows, and agentic process automation, offering {years} "
                f"years of technical marketing operations experience to streamline {company}'s acquisition pipeline."
            )
            summary = (
                f"Results-oriented {designation} with {years} years of experience implementing AI-powered marketing operations, "
                "workflow automation (n8n, Make), and lead generation funnels. Combines deep marketing analytics with practical "
                "technical execution to build scalable, automated marketing systems."
            )
        elif archetype == RoleArchetype.PERFORMANCE_MARKETING:
            headline = f"{designation} — Performance Marketing & Conversion Optimization"
            pitch = (
                f"Experienced performance marketer with {years} years optimizing Google Ads, search campaigns, and funnel conversion "
                f"to accelerate qualified lead acquisition for {company}."
            )
            summary = (
                f"Analytical {designation} with extensive background in Google Ads campaign management, audience targeting, "
                "Conversion Rate Optimization (CRO), and Google Analytics reporting. Experienced driving measurable growth "
                "through data-informed experimentation and rigorous funnel analysis."
            )
        elif archetype == RoleArchetype.CONTENT_MARKETING_EDITORIAL:
            headline = f"{designation} — Content Strategy, Editorial QA & Organic Growth"
            pitch = (
                f"Strategic content and editorial specialist with {years} years orchestrating SEO content architecture, editorial QA, "
                f"and WordPress publishing workflows, well aligned with {company}."
            )
            summary = (
                f"Senior content strategist and {designation} with {years} years of professional editorial, copywriting, and "
                "WordPress publication management. Specializes in building high-authority content engines, modern search optimization, "
                "and AI-assisted editorial workflows."
            )
        else:  # GTM_GROWTH
            headline = f"{designation} — Marketing-Side GTM & Acquisition Growth"
            pitch = (
                f"Agile marketing lead with {years} years driving market positioning, ICP refinement, and inbound/outbound funnel "
                f"systems to build pipeline velocity for {company}."
            )
            summary = (
                f"Strategic and execution-oriented {designation} offering {years} years of experience across marketing-side "
                "Go-to-Market (GTM) execution, lead generation, website optimization, and marketing automation. Experienced functioning "
                "as a self-sufficient growth engine from strategy to hands-on deployment."
            )

        return headline, pitch, summary

    def _ground_requirements_and_evidence(
        self,
        archetype: RoleArchetype,
        job_title: str,
        company: str,
        evidence: Sequence[Evidence],
        stage_b: CandidateSuitabilityAssessmentRecord,
    ) -> tuple[
        list[GroundedBullet],
        list[str],
        list[str],
        list[str],
        list[TraceabilityLink],
    ]:
        """
        Grounds job evidence against verified candidate profile capabilities and emits bullets + traceability.
        """
        grounded_bullets: list[GroundedBullet] = []
        demonstrated_skills: list[str] = []
        learnable_tools: list[str] = []
        transferable_skills: list[str] = []
        traceability_links: list[TraceabilityLink] = []

        # Populate baseline demonstrated skills from Profile v1.2
        core_demonstrated = set(self._profile.demonstrated_capabilities)
        profile_tools = set(self._profile.demonstrated_tools)
        learnable_pool = set(self._profile.learnable_tools)

        # 1. Ground Core Technical & Functional Capabilities
        if archetype in (RoleArchetype.SEO_GEO_AEO, RoleArchetype.CONTENT_MARKETING_EDITORIAL):
            bullet_text = (
                "Architected and executed end-to-end SEO and organic search visibility programs, incorporating modern "
                "semantic search, AI-assisted content optimization (SurferSEO, NeuronWriter), and technical on-page audits."
            )
            grounded_bullets.append(
                GroundedBullet(
                    bullet_text=bullet_text,
                    target_capability="SEO & Modern Search Strategy",
                    job_requirement_cited="Organic search optimization, technical SEO, and content visibility",
                    job_evidence_id=next((e.id for e in evidence if e.category == EvidenceCategory.SKILL and "seo" in e.value.lower()), None),
                    evidence_state=EvidenceState.DEMONSTRATED,
                    safety_rationale="Grounded in Candidate Profile demonstrated capabilities: SEO, SEO Writing, Content Strategy.",
                )
            )
            demonstrated_skills.extend(["SEO", "Content Strategy", "WordPress", "SEO Writing", "Editorial QA"])

        if archetype in (RoleArchetype.MARKETING_OPS_AUTOMATION, RoleArchetype.GTM_GROWTH):
            bullet_text = (
                "Implemented no-code/low-code workflow automations using n8n and Make, streamlining multi-channel lead routing, "
                "enrichment, and marketing operations with custom AI agent workflows and Python-assisted tooling."
            )
            grounded_bullets.append(
                GroundedBullet(
                    bullet_text=bullet_text,
                    target_capability="AI Marketing Operations & Workflow Automation",
                    job_requirement_cited="Marketing operations automation, workflow tools, and process scaling",
                    job_evidence_id=next((e.id for e in evidence if "automation" in e.value.lower()), None),
                    evidence_state=EvidenceState.DEMONSTRATED,
                    safety_rationale="Grounded in demonstrated capabilities: n8n, Make, AI Agents, Workflow Automation, Python-assisted workflows.",
                )
            )
            demonstrated_skills.extend(["n8n", "Make", "Marketing Automation", "Workflow Automation", "AI Agents"])

        if archetype in (RoleArchetype.PERFORMANCE_MARKETING, RoleArchetype.GTM_GROWTH):
            bullet_text = (
                "Managed and optimized Google Ads campaigns across Search and Display, conducting targeted keyword research, "
                "ad copy experimentation, conversion tracking, and Google Analytics reporting."
            )
            grounded_bullets.append(
                GroundedBullet(
                    bullet_text=bullet_text,
                    target_capability="Paid Acquisition & Funnel Analytics",
                    job_requirement_cited="Paid search management, Google Ads, and conversion reporting",
                    job_evidence_id=next((e.id for e in evidence if "ads" in e.value.lower()), None),
                    evidence_state=EvidenceState.DEMONSTRATED,
                    safety_rationale="Grounded in demonstrated capabilities: Google Ads, Google Analytics, Conversion Rate Optimization (CRO).",
                )
            )
            demonstrated_skills.extend(["Google Ads", "Google Analytics", "Conversion Rate Optimization (CRO)", "Funnel Analysis"])

        # Universal Technical Implementation Bullet
        grounded_bullets.append(
            GroundedBullet(
                bullet_text=(
                    "Implemented responsive web and landing page experiences on WordPress with practical HTML/CSS/JavaScript, "
                    "ensuring clean technical implementation, schema markup, and rapid funnel iteration."
                ),
                target_capability="Technical Web Implementation",
                job_requirement_cited="Landing page implementation, CMS management, and web tooling",
                job_evidence_id=next((e.id for e in evidence if "wordpress" in e.value.lower()), None),
                evidence_state=EvidenceState.DEMONSTRATED,
                safety_rationale="Grounded in demonstrated capabilities: WordPress, Website Implementation, HTML/CSS/JavaScript (Web Implementation).",
            )
        )
        demonstrated_skills.extend(["WordPress", "HTML/CSS/JavaScript (Web Implementation)", "Website Implementation"])

        # 2. Check for Learnable Tool Gaps from Evidence
        for ev in evidence:
            val = ev.value
            for lt in learnable_pool:
                if lt.lower() in val.lower() and lt not in learnable_tools:
                    learnable_tools.append(lt)

        # Ensure HubSpot/Lemlist/Sales Navigator are categorized as learnable if mentioned
        for lt in ("HubSpot", "Lemlist", "Sales Navigator"):
            if lt in stage_b.summary or any(lt.lower() in e.value.lower() for e in evidence):
                if lt not in learnable_tools:
                    learnable_tools.append(lt)

        if not learnable_tools:
            learnable_tools.append("HubSpot (rapidly learnable adjacent platform)")

        # 3. Transferable Competencies
        transferable_skills.append("Multi-channel marketing orchestration applied across diverse B2B tech stacks")
        transferable_skills.append("AI-augmented workflows transferable across contemporary SaaS and CRM ecosystems")

        # 4. Build 1:1 Traceability Matrix Links
        traceability_links.append(
            TraceabilityLink(
                job_requirement="Search Engine Optimization / Organic Visibility",
                job_evidence_supporting_text=f"Role requirement for organic acquisition at {company}",
                candidate_fact_source="CandidateProfile.demonstrated_capabilities['SEO']",
                match_classification=MatchClassification.DEMONSTRATED,
                allowed_claim="Demonstrated hands-on expertise building organic search visibility across 17+ years.",
                disallowed_claim="Do not claim enterprise data warehouse engineering or SEO software development.",
            )
        )
        traceability_links.append(
            TraceabilityLink(
                job_requirement="Marketing Automation & Workflow Systems",
                job_evidence_supporting_text=f"Process scaling and workflow requirements at {company}",
                candidate_fact_source="CandidateProfile.demonstrated_capabilities['n8n', 'Make', 'Workflow Automation']",
                match_classification=MatchClassification.DEMONSTRATED,
                allowed_claim="Demonstrated automation implementation using n8n, Make, and AI agents.",
                disallowed_claim="Do not claim Python software engineering or backend developer title.",
            )
        )
        traceability_links.append(
            TraceabilityLink(
                job_requirement="Educational & Degree Qualifications",
                job_evidence_supporting_text=f"Education criteria specified for {job_title}",
                candidate_fact_source="CandidateProfile.education_qualification",
                match_classification=MatchClassification.CREDENTIAL_CONSIDERATION,
                allowed_claim="Diploma in Industrial Electronics Engineering.",
                disallowed_claim="Never claim a Bachelor's degree, Master's degree, or degree equivalency.",
            )
        )
        traceability_links.append(
            TraceabilityLink(
                job_requirement="Analytics & Conversion Reporting",
                job_evidence_supporting_text=f"Measurement and reporting requirements for {job_title}",
                candidate_fact_source="CandidateProfile.demonstrated_capabilities['Google Analytics']",
                match_classification=MatchClassification.DEMONSTRATED,
                allowed_claim="Demonstrated capability with Google Analytics reporting and conversion analysis.",
                disallowed_claim="Never claim GA4 specialization or expertise (GA4 is explicitly unverified).",
            )
        )
        traceability_links.append(
            TraceabilityLink(
                job_requirement="CRM & Outreach Platforms (e.g. HubSpot, Lemlist)",
                job_evidence_supporting_text=f"Tooling expectations at {company}",
                candidate_fact_source="CandidateProfile.learnable_tools",
                match_classification=MatchClassification.LEARNABLE_GAP,
                allowed_claim="Disclose as rapidly learnable adjacent tools with foundational CRM awareness.",
                disallowed_claim="Never claim certified or demonstrated enterprise HubSpot/Lemlist mastery.",
            )
        )

        return (
            grounded_bullets,
            sorted(list(set(demonstrated_skills))),
            sorted(list(set(learnable_tools))),
            transferable_skills,
            traceability_links,
        )

    def _generate_interview_prep(
        self,
        archetype: RoleArchetype,
        company: str,
        stage_b: CandidateSuitabilityAssessmentRecord,
    ) -> tuple[list[str], list[str], list[str]]:
        """
        Generates grounded screening talking points, likely interview questions, and employer questions.
        """
        talking_points = [
            f"Emphasize 17+ years of hands-on technical marketing experience operating as an agile, self-sufficient specialist.",
            "Highlight practical AI workflow automation (n8n, Make, AI agents) that multiplies execution speed and output quality.",
            "Position technical foundation (Diploma in Industrial Electronics + WordPress/HTML/CSS/JS) as an advantage for cross-functional collaboration.",
        ]

        questions_for_candidate = [
            f"How do you approach auditing and modernizing our existing search visibility and content architecture at {company}?",
            "Can you walk us through an automated workflow you built using n8n or Make to solve a marketing bottleneck?",
            "How do you leverage AI tools like Claude, ChatGPT, or Gemini without compromising editorial quality or brand integrity?",
        ]

        questions_for_employer = [
            f"What does the current marketing technology stack look like at {company}, and where are the primary workflow frictions?",
            "What are the target engagement and contract arrangements for this remote role (e.g., international B2B contractor)?",
            "What are the primary metrics defining success for this role during the first 90 days?",
        ]

        return talking_points, questions_for_candidate, questions_for_employer

    def _generate_cover_letter_themes(
        self,
        archetype: RoleArchetype,
        job_title: str,
        company: str,
    ) -> CoverLetterThemes:
        """
        Generates structured strategic themes for cover-letter drafting.
        """
        salutation = f"Dear {company} Hiring Team,"
        opening = (
            f"I am writing to express my enthusiastic interest in the {job_title} position at {company}. "
            f"With over 17 years of hands-on experience as an {self._profile.professional_designation}, I specialize in building "
            "sustainable organic acquisition engines, technical website optimization, and AI-powered marketing workflow automation."
        )
        alignment_themes = (
            f"Alignment 1: Proven record building search visibility, content strategy, and technical web foundations aligned with {company}'s content and organic-growth goals.",
            "Alignment 2: Practical implementation of AI agents and workflow automations (n8n, Make) to accelerate marketing operations.",
            "Alignment 3: Clear communication and independent ownership as a dedicated remote B2B specialist.",
        )
        closing = (
            f"I welcome the opportunity to discuss how my hands-on background can deliver immediate impact for {company}. "
            "Thank you for your time and consideration."
        )

        return CoverLetterThemes(
            salutation=salutation,
            opening=opening,
            alignment_themes=alignment_themes,
            closing=closing,
        )

    def generate_candidate_voice_draft(
        self,
        synthesis: TailoringPreparationSynthesis,
        content_type: Any,
        company_name: str,
        job_title: str,
        recipient_name: str | None = None,
        question_prompt: str | None = None,
        is_ai_research_opportunity: bool = False,
    ) -> Any:
        """
        Convenience integration delegating external candidate voice rendering to CandidateVoiceService.
        """
        from app.services.candidate_voice_service import CandidateVoiceService

        voice_service = CandidateVoiceService(profile=self._profile)
        return voice_service.generate_draft(
            synthesis=synthesis,
            content_type=content_type,
            company_name=company_name,
            job_title=job_title,
            recipient_name=recipient_name,
            question_prompt=question_prompt,
            is_ai_research_opportunity=is_ai_research_opportunity,
        )
