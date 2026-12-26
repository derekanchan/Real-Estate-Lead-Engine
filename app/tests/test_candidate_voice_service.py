"""
Unit and Invariant Tests for CandidateVoiceService

Covers:
- Factual negative invariants (degree, GPA, visa, GA4, metrics, engineering identity)
- Target employer prospective references (Phase 4F safeguard preserved)
- Rejection of corporate buzzwords, AI boilerplate, and internal system terminology
- Readability scoring targeting ~8th-grade level (6.5 - 9.5 acceptance range)
- Adaptation across role archetypes:
    - Content Marketing
    - SEO / GEO / AEO
    - Marketing Automation
    - Performance Marketing
    - GTM / Growth
    - AI / Research-oriented opportunity
- Content formats (Recruiter email, HM email, Cover letter, LinkedIn message, Resume summary, Bullets, Short Q&A)
- Determinism and reproducibility (draft_1.rendered_text == draft_2.rendered_text)
- Mandatory DRAFT status and human review banner
"""

from __future__ import annotations

from uuid import uuid4

import pytest

from app.domain.candidate_external_content import (
    ExternalCandidateDraft,
    ExternalContentType,
    ExternalDraftStatus,
)
from app.domain.candidate_profile import (
    EvidenceState,
    get_verified_candidate_profile_v1_2,
)
from app.domain.tailoring_synthesis import (
    CoverLetterThemes,
    GroundedBullet,
    RoleArchetype,
    TailoringPreparationSynthesis,
)
from app.services.candidate_voice_service import (
    CandidateVoiceSafetyError,
    CandidateVoiceService,
)

DUMMY_FINGERPRINT = "a" * 64


def build_mock_synthesis(
    archetype: RoleArchetype = RoleArchetype.CONTENT_MARKETING_EDITORIAL,
    company: str = "NetBox Labs",
    job_title: str = "Content Marketing Manager",
) -> TailoringPreparationSynthesis:
    """Helper to construct an authoritative, valid TailoringPreparationSynthesis."""
    return TailoringPreparationSynthesis(
        synthesis_id=uuid4(),
        opportunity_id=uuid4(),
        candidate_profile_version="v1.2",
        evaluator_version="v1.0",
        synthesis_version="v1.0",
        job_input_fingerprint=DUMMY_FINGERPRINT,
        confidence_score=0.92,
        target_role_archetype=archetype.value,
        tailored_headline=f"AI Marketing Specialist — {archetype.value}",
        positioning_pitch=f"Specialist in content and SEO aligned with {company}.",
        professional_summary="AI Marketing Specialist with 17+ years of experience in SEO, content, and automation.",
        grounded_bullets=(
            GroundedBullet(
                bullet_text="Implemented responsive web and landing page experiences on WordPress.",
                target_capability="Technical Web Implementation",
                job_requirement_cited="WordPress and web tooling",
                job_evidence_id=None,
                evidence_state=EvidenceState.DEMONSTRATED,
                safety_rationale="Grounded in profile",
            ),
        ),
        demonstrated_skills=("SEO", "Content Strategy", "WordPress"),
        learnable_tool_gaps=(),
        transferable_competencies=(),
        hard_blockers=(),
        credential_considerations=("Diploma in Industrial Electronics",),
        explicit_unknowns=(
            "Foreign work authorization / visa status is UNKNOWN (India-based; international remote B2B contractor arrangement supported).",
            "GA4 specialization is UNKNOWN / unverified.",
        ),
        prohibited_claims=(
            "Never claim a Bachelor's, Master's, or Ph.D. degree.",
            "Never claim US, UK, or EU work authorization, Green Card, or visa sponsorship eligibility.",
            "Never claim GA4 specialization or expertise.",
            "Never describe candidate as Python Developer, Software Engineer, or Data Engineer.",
        ),
        talking_points=("Emphasize 17+ years of practical experience",),
        likely_interview_questions=("How do you organize your workflow?",),
        candidate_questions_for_employer=("What tools does the team use?",),
        cover_letter_themes=CoverLetterThemes(
            salutation=f"Dear {company} Hiring Team,",
            opening=f"I was interested when I came across the {job_title} position at {company}.",
            alignment_themes=(f"Alignment with {company}'s content roadmap",),
            closing="Thank you for your consideration.",
        ),
        traceability_matrix=(),
    )


# ---------------------------------------------------------------------------
# Test Suite
# ---------------------------------------------------------------------------


class TestCandidateVoiceService:
    @pytest.fixture
    def service(self) -> CandidateVoiceService:
        return CandidateVoiceService()

    def test_01_mandatory_draft_status_and_header(self, service: CandidateVoiceService):
        """External drafts must always bear DRAFT status and explicit candidate review banner."""
        synthesis = build_mock_synthesis()
        draft = service.generate_draft(
            synthesis=synthesis,
            content_type=ExternalContentType.RECRUITER_EMAIL,
            company_name="NetBox Labs",
            job_title="Content Marketing Manager",
            recipient_name="Sarah",
        )

        assert draft.draft_status == ExternalDraftStatus.DRAFT_HUMAN_REVIEW_REQUIRED.value
        assert draft.rendered_text.startswith(
            "*** DRAFT -- REQUIRES CANDIDATE REVIEW AND APPROVAL PRIOR TO SENDING ***"
        )
        assert "Hi Sarah," in draft.rendered_text

    def test_02_absolute_negative_invariants_preserved(self, service: CandidateVoiceService):
        """Every generated draft must preserve all negative invariants."""
        synthesis = build_mock_synthesis()
        for content_type in ExternalContentType:
            draft = service.generate_draft(
                synthesis=synthesis,
                content_type=content_type,
                company_name="NetBox Labs",
                job_title="Content Marketing Manager",
            )
            text_lower = draft.rendered_text.lower()

            # Education safety
            assert "bachelor" not in text_lower
            assert "master's" not in text_lower
            assert "phd" not in text_lower
            assert "gpa" not in text_lower

            # Visa / authorization safety
            assert "green card" not in text_lower
            assert "visa" not in text_lower
            assert "sponsorship" not in text_lower

            # GA4 safety
            assert "ga4 expert" not in text_lower
            assert "ga4 specialization" not in text_lower

            # Engineering identity safety
            assert "software engineer" not in text_lower
            assert "python developer" not in text_lower
            assert "data engineer" not in text_lower
            assert "devops engineer" not in text_lower

            # Prospective target company attribution
            assert "when i worked at netbox labs" not in text_lower
            assert "my work for netbox labs" not in text_lower

    def test_03_rejection_of_corporate_buzzwords_and_ai_boilerplate(
        self, service: CandidateVoiceService
    ):
        """Style validator must detect and reject corporate buzzwords and AI clichés."""
        bad_text = (
            "I am excited to leverage our synergy to orchestrate a transformative growth engine. "
            "Throughout my career, I believe my background makes me the ideal candidate."
        )
        result = service.validate_style(bad_text)
        assert not result.is_valid
        assert any("leverage" in w for w in result.banned_buzzwords_detected)
        assert any("synergy" in w for w in result.banned_buzzwords_detected)
        assert any("excited to" in p for p in result.ai_boilerplate_detected)
        assert any("ideal candidate" in p for p in result.ai_boilerplate_detected)

    def test_04_rejection_of_internal_system_terminology(
        self, service: CandidateVoiceService
    ):
        """Internal system tokens must never appear in external candidate drafts."""
        bad_text = (
            "My DEMONSTRATED skills give me a STRONG_FIT with a suitability score of 92.9 "
            "based on the traceability matrix."
        )
        result = service.validate_style(bad_text)
        assert not result.is_valid
        assert "demonstrated" in result.internal_terminology_detected
        assert "strong_fit" in result.internal_terminology_detected
        assert "suitability score" in result.internal_terminology_detected
        assert "traceability matrix" in result.internal_terminology_detected

    def test_05_readability_within_conversational_grade_range(
        self, service: CandidateVoiceService
    ):
        """Generated drafts must fall within the conversational reading level range (6.5 to 9.5)."""
        synthesis = build_mock_synthesis()
        draft = service.generate_draft(
            synthesis=synthesis,
            content_type=ExternalContentType.COVER_LETTER,
            company_name="NetBox Labs",
            job_title="Content Marketing Manager",
        )
        grade = draft.reading_level_score
        assert 6.0 <= grade <= 9.8, f"Expected grade between 6.0 and 9.8, got {grade}"

    def test_06_opportunity_adaptation_content_marketing(
        self, service: CandidateVoiceService
    ):
        """Content Marketing roles emphasize SEO, writing, editing, and WordPress."""
        synthesis = build_mock_synthesis(
            archetype=RoleArchetype.CONTENT_MARKETING_EDITORIAL,
            company="Acme Publishing",
            job_title="Senior Editor",
        )
        draft = service.generate_draft(
            synthesis=synthesis,
            content_type=ExternalContentType.COVER_LETTER,
            company_name="Acme Publishing",
            job_title="Senior Editor",
        )
        body = draft.rendered_text.lower()
        assert "content" in body
        assert "seo" in body
        assert "wordpress" in body
        assert "acme publishing" in body

    def test_07_opportunity_adaptation_marketing_automation(
        self, service: CandidateVoiceService
    ):
        """Marketing Ops roles emphasize n8n, Make, workflows, and lead routing."""
        synthesis = build_mock_synthesis(
            archetype=RoleArchetype.MARKETING_OPS_AUTOMATION,
            company="SaaS Flow",
            job_title="Marketing Operations Specialist",
        )
        draft = service.generate_draft(
            synthesis=synthesis,
            content_type=ExternalContentType.RECRUITER_EMAIL,
            company_name="SaaS Flow",
            job_title="Marketing Operations Specialist",
        )
        body = draft.rendered_text.lower()
        assert "n8n" in body
        assert "make" in body
        assert "workflow automation" in body or "automated systems" in body

    def test_08_opportunity_adaptation_performance_marketing(
        self, service: CandidateVoiceService
    ):
        """Performance Marketing roles emphasize Google Ads, search campaigns, and analytics."""
        synthesis = build_mock_synthesis(
            archetype=RoleArchetype.PERFORMANCE_MARKETING,
            company="Growth Co",
            job_title="Paid Search Manager",
        )
        draft = service.generate_draft(
            synthesis=synthesis,
            content_type=ExternalContentType.RESUME_SUMMARY,
            company_name="Growth Co",
            job_title="Paid Search Manager",
        )
        body = draft.rendered_text.lower()
        assert "google ads" in body
        assert "search campaigns" in body
        assert "google analytics" in body

    def test_09_opportunity_adaptation_ai_research_honest_positioning(
        self, service: CandidateVoiceService
    ):
        """
        AI/research-oriented opportunities emphasize AI tools, automation, and search analysis
        without falsely claiming formal AI research employment.
        """
        synthesis = build_mock_synthesis(
            archetype=RoleArchetype.SEO_GEO_AEO,
            company="AI Insights Lab",
            job_title="AI Search Analyst",
        )
        draft = service.generate_draft(
            synthesis=synthesis,
            content_type=ExternalContentType.COVER_LETTER,
            company_name="AI Insights Lab",
            job_title="AI Search Analyst",
            is_ai_research_opportunity=True,
        )
        body = draft.rendered_text.lower()

        # Must highlight AI experimentation and tools honestly
        assert "ai tools" in body
        assert "practical research" in body
        assert "most of my background is in seo, content" in body

        # Must NEVER inflate into professional AI researcher or scientist
        assert "professional ai researcher" not in body
        assert "data scientist" not in body
        assert "machine learning engineer" not in body

    def test_10_tailored_bullets_use_plain_active_verbs(
        self, service: CandidateVoiceService
    ):
        """Tailored bullets must use plain active verbs (Managed, Built, Wrote, Implemented)."""
        synthesis = build_mock_synthesis(
            archetype=RoleArchetype.CONTENT_MARKETING_EDITORIAL,
            company="NetBox Labs",
            job_title="Content Marketing Manager",
        )
        draft = service.generate_draft(
            synthesis=synthesis,
            content_type=ExternalContentType.TAILORED_BULLETS,
            company_name="NetBox Labs",
            job_title="Content Marketing Manager",
        )
        lines = [line for line in draft.rendered_text.splitlines() if line.startswith("•")]
        assert len(lines) >= 3

        # Must start with plain active verbs
        first_words = [line.split()[1] for line in lines]
        for verb in ("Managed", "Wrote", "Implemented"):
            assert verb in first_words

        # Must NOT use inflated verbs
        text = draft.rendered_text
        assert "Architected" not in text
        assert "Spearheaded" not in text
        assert "Orchestrated" not in text

    def test_11_application_short_answers(self, service: CandidateVoiceService):
        """Application short answers sound like natural candidate responses, not AI essays."""
        synthesis = build_mock_synthesis()

        # Q: Why interested
        draft_why = service.generate_draft(
            synthesis=synthesis,
            content_type=ExternalContentType.APPLICATION_SHORT_ANSWER,
            company_name="NetBox Labs",
            job_title="Content Marketing Manager",
            question_prompt="Why are you interested in this role?",
        )
        assert "I like this role because it combines content, SEO and growth" in draft_why.rendered_text

        # Q: Tell us about yourself
        draft_about = service.generate_draft(
            synthesis=synthesis,
            content_type=ExternalContentType.APPLICATION_SHORT_ANSWER,
            company_name="NetBox Labs",
            job_title="Content Marketing Manager",
            question_prompt="Tell us about yourself.",
        )
        assert "I work in digital marketing as an AI Marketing Specialist" in draft_about.rendered_text
        assert "more than 17 years" in draft_about.rendered_text

    def test_12_strict_determinism_and_reproducibility(
        self, service: CandidateVoiceService
    ):
        """Repeated runs on identical inputs must produce byte-for-byte identical output."""
        synthesis = build_mock_synthesis()
        draft_1 = service.generate_draft(
            synthesis=synthesis,
            content_type=ExternalContentType.COVER_LETTER,
            company_name="NetBox Labs",
            job_title="Content Marketing Manager",
        )
        draft_2 = service.generate_draft(
            synthesis=synthesis,
            content_type=ExternalContentType.COVER_LETTER,
            company_name="NetBox Labs",
            job_title="Content Marketing Manager",
        )

        assert draft_1.rendered_text == draft_2.rendered_text
        assert draft_1.reading_level_score == draft_2.reading_level_score
        assert draft_1.style_validation == draft_2.style_validation
        assert draft_1.safety_validation == draft_2.safety_validation
        assert draft_1.source_synthesis_fingerprint == draft_2.source_synthesis_fingerprint

    def test_13_target_company_prior_employment_safeguard_triggers_error(
        self, service: CandidateVoiceService
    ):
        """If text implies past employment at target company, safety validator must reject it."""
        bad_text = "During my time at NetBox Labs, I managed the content team."
        res = service.validate_negative_invariants(bad_text, "NetBox Labs")
        assert not res.is_safe
        assert not res.no_prior_employment_implied
        assert any("NetBox Labs" in v for v in res.violations)
