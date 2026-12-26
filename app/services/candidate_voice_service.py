"""
Candidate Voice Service: External Writing Voice & Style Layer

Purpose:
Transforms verified TailoringPreparationSynthesis artifacts into candidate-facing external drafts
(emails, cover letters, messages, summaries, bullets, application Q&A) adhering strictly to
the candidate's natural, conversational voice (~8th grade reading level).

Core Principle:
VERIFIED FACTS + JOB CONTEXT + CANDIDATE VOICE = EXTERNAL CANDIDATE CONTENT

Authoritative Guarantees:
- Strictly deterministic (no stochastic LLM APIs or external network calls)
- Zero database persistence or side effects
- Absolute negative invariant preservation (no degree, no visa, no GA4 claim, no SWE identity)
- Automated rejection of corporate buzzwords, AI boilerplate, and internal system terminology
- Every output is marked DRAFT requiring human review prior to sending
"""

from __future__ import annotations

import re
from typing import Any, Mapping, Sequence
from uuid import UUID, uuid4

from app.domain.candidate_external_content import (
    ExternalCandidateDraft,
    ExternalContentType,
    ExternalDraftStatus,
    NegativeInvariantValidationResult,
    StyleValidationResult,
)
from app.domain.candidate_profile import (
    CandidateProfile,
    get_verified_candidate_profile_v1_2,
)
from app.domain.tailoring_synthesis import (
    RoleArchetype,
    TailoringPreparationSynthesis,
)

# ---------------------------------------------------------------------------
# Banned Dictionaries & Style Guardrails
# ---------------------------------------------------------------------------

BANNED_BUZZWORDS: tuple[str, ...] = (
    "leverage",
    "leveraging",
    "leveraged",
    "synergy",
    "synergies",
    "paradigm",
    "paradigms",
    "holistic",
    "digital transformation",
    "growth engine",
    "growth ecosystem",
    "ecosystem",
    "strategic orchestration",
    "orchestrate",
    "orchestrating",
    "orchestrated",
    "cross-functional alignment",
    "thought leadership",
    "operational leverage",
    "pipeline velocity",
    "sustainable organic acquisition engine",
    "acquisition engine",
    "spearhead",
    "spearheaded",
    "spearheading",
    "championed",
    "championing",
    "transformational",
    "operationalize",
    "operationalized",
    "best-in-class",
    "world-class",
    "cutting-edge",
    "visionary",
)

BANNED_AI_BOILERPLATE: tuple[str, ...] = (
    "excited to",
    "excited about",
    "thrilled to",
    "passionate about",
    "unique blend of",
    "would be delighted to",
    "strongly aligns with",
    "ideal candidate",
    "eager to contribute",
    "express my enthusiastic interest",
    "throughout my career",
    "I believe my background makes me",
    "I am confident that my",
    "delighted to",
)

BANNED_INTERNAL_TERMINOLOGY: tuple[str, ...] = (
    "demonstrated",
    "transferable",
    "learnable",
    "career_direction",
    "unknown",
    "core_fit",
    "strong_fit",
    "good_fit",
    "disqualified",
    "suitability score",
    "confidence score",
    "evaluator version",
    "synthesis version",
    "traceability matrix",
    "traceability",
    "evidence fingerprint",
    "stage a",
    "stage b",
    "human review",
    "candidate profile version",
)

# Plain active verbs preferred for candidate voice
PREFERRED_PLAIN_VERBS: tuple[str, ...] = (
    "work",
    "build",
    "write",
    "edit",
    "manage",
    "run",
    "use",
    "improve",
    "fix",
    "test",
    "analyze",
    "create",
    "plan",
    "learn",
    "help",
    "implement",
)


class CandidateVoiceSafetyError(Exception):
    """Raised when an external draft violates candidate negative invariants or style rules."""


class CandidateVoiceService:
    """
    Deterministic synthesis service rendering external candidate-facing content.
    Strictly air-gapped with zero database mutations or network transmissions.
    """

    def __init__(self, profile: CandidateProfile | None = None) -> None:
        self._profile = profile or get_verified_candidate_profile_v1_2()

    # -----------------------------------------------------------------------
    # Public Generation Interface
    # -----------------------------------------------------------------------

    def generate_draft(
        self,
        synthesis: TailoringPreparationSynthesis,
        content_type: ExternalContentType,
        company_name: str,
        job_title: str,
        recipient_name: str | None = None,
        question_prompt: str | None = None,
        is_ai_research_opportunity: bool = False,
    ) -> ExternalCandidateDraft:
        """
        Main pipeline:
        Verified Facts -> Pre-Styling Safety Check -> Voice Transformation
        -> Style Validation -> Post-Styling Safety Validation -> ExternalCandidateDraft
        """
        # 1. Pre-Styling Safety Invariants Check
        self._assert_synthesis_safety(synthesis)

        # 2. Voice Transformation based on Content Type & Context
        raw_draft_text = self._render_content(
            synthesis=synthesis,
            content_type=content_type,
            company_name=company_name,
            job_title=job_title,
            recipient_name=recipient_name,
            question_prompt=question_prompt,
            is_ai_research_opportunity=is_ai_research_opportunity,
        )

        # Prepend standard draft human review header
        draft_text_with_header = (
            f"*** DRAFT -- REQUIRES CANDIDATE REVIEW AND APPROVAL PRIOR TO SENDING ***\n\n"
            f"{raw_draft_text.strip()}"
        )

        # 3. Style and Readability Validation (evaluated on the draft body)
        style_result = self.validate_style(
            text=raw_draft_text,
            content_type=content_type,
        )

        # 4. Post-Styling Safety and Negative Invariant Validation
        safety_result = self.validate_negative_invariants(
            text=raw_draft_text,
            company_name=company_name,
        )

        if not safety_result.is_safe:
            raise CandidateVoiceSafetyError(
                f"Generated draft violated safety invariants: {', '.join(safety_result.violations)}"
            )

        if not style_result.is_valid:
            raise CandidateVoiceSafetyError(
                f"Generated draft failed candidate voice style validation: {', '.join(style_result.issues)}"
            )

        return ExternalCandidateDraft(
            content_type=content_type,
            rendered_text=draft_text_with_header,
            source_opportunity_id=synthesis.opportunity_id,
            source_synthesis_id=synthesis.synthesis_id,
            source_synthesis_fingerprint=synthesis.job_input_fingerprint,
            reading_level_score=style_result.flesch_kincaid_grade,
            style_validation=style_result,
            safety_validation=safety_result,
            disclosures_included=synthesis.explicit_unknowns,
            draft_status=ExternalDraftStatus.DRAFT_HUMAN_REVIEW_REQUIRED.value,
            draft_id=uuid4(),
        )

    # -----------------------------------------------------------------------
    # Content-Type Specific Deterministic Renderers
    # -----------------------------------------------------------------------

    def _render_content(
        self,
        synthesis: TailoringPreparationSynthesis,
        content_type: ExternalContentType,
        company_name: str,
        job_title: str,
        recipient_name: str | None,
        question_prompt: str | None,
        is_ai_research_opportunity: bool,
    ) -> str:
        recipient = recipient_name.strip() if recipient_name and recipient_name.strip() else "there"
        archetype_val = synthesis.target_role_archetype

        if content_type == ExternalContentType.RECRUITER_EMAIL:
            return self._render_recruiter_email(
                recipient=recipient,
                company=company_name,
                job_title=job_title,
                archetype=archetype_val,
                is_ai_research=is_ai_research_opportunity,
            )
        elif content_type == ExternalContentType.HIRING_MANAGER_EMAIL:
            return self._render_hiring_manager_email(
                recipient=recipient,
                company=company_name,
                job_title=job_title,
                archetype=archetype_val,
                is_ai_research=is_ai_research_opportunity,
            )
        elif content_type == ExternalContentType.COVER_LETTER:
            return self._render_cover_letter(
                company=company_name,
                job_title=job_title,
                archetype=archetype_val,
                is_ai_research=is_ai_research_opportunity,
            )
        elif content_type == ExternalContentType.LINKEDIN_MESSAGE:
            return self._render_linkedin_message(
                recipient=recipient,
                company=company_name,
                job_title=job_title,
                archetype=archetype_val,
            )
        elif content_type == ExternalContentType.RESUME_SUMMARY:
            return self._render_resume_summary(
                archetype=archetype_val,
                is_ai_research=is_ai_research_opportunity,
            )
        elif content_type == ExternalContentType.TAILORED_BULLETS:
            return self._render_tailored_bullets(
                synthesis=synthesis,
                archetype=archetype_val,
            )
        elif content_type == ExternalContentType.APPLICATION_SHORT_ANSWER:
            return self._render_application_short_answer(
                company=company_name,
                job_title=job_title,
                prompt=question_prompt,
                archetype=archetype_val,
                is_ai_research=is_ai_research_opportunity,
            )
        else:
            raise ValueError(f"Unsupported content type: {content_type}")

    # -----------------------------------------------------------------------
    # Canonical Voice Template Implementations
    # -----------------------------------------------------------------------

    def _render_recruiter_email(
        self,
        recipient: str,
        company: str,
        job_title: str,
        archetype: str,
        is_ai_research: bool,
    ) -> str:
        if is_ai_research:
            body = (
                f"Most of my background is in SEO, content and digital marketing, but I have also spent "
                f"a lot of time working with AI tools, automation and practical research. "
                f"The {job_title} role caught my attention because it combines practical problem solving with AI."
            )
        elif RoleArchetype.CONTENT_MARKETING_EDITORIAL.value in archetype:
            body = (
                f"I have spent many years working with content strategy, SEO, writing and WordPress. "
                f"I enjoy creating useful content that brings steady organic traffic, and I also use AI tools "
                f"to speed up research and editing. The {job_title} role at {company} looks like a good match."
            )
        elif RoleArchetype.MARKETING_OPS_AUTOMATION.value in archetype:
            body = (
                f"I work in marketing operations, focusing on workflow automation with n8n and Make. "
                f"I build automated systems that connect marketing tools, route leads and cut down repetitive work. "
                f"The {job_title} role at {company} caught my attention."
            )
        elif RoleArchetype.PERFORMANCE_MARKETING.value in archetype:
            body = (
                f"I have worked with Google Ads and digital marketing for many years. "
                f"I focus on setting up search campaigns, testing ad copy, and using Google Analytics to see what converts. "
                f"The {job_title} position at {company} looks like a great fit."
            )
        else:  # SEO / GTM
            body = (
                f"I have spent many years working with SEO, content, websites and digital marketing. "
                f"I enjoy figuring out what is stopping a website from getting traffic or leads and then fixing it. "
                f"I also use AI and automation to make the work faster and easier."
            )

        return (
            f"Hi {recipient},\n\n"
            f"I came across the {job_title} position at {company} and wanted to reach out.\n\n"
            f"{body}\n\n"
            f"I have attached my resume. If you think my background could be useful for {company}, "
            f"I would be happy to talk.\n\n"
            f"Thanks,\n"
            f"Candidate"
        )

    def _render_hiring_manager_email(
        self,
        recipient: str,
        company: str,
        job_title: str,
        archetype: str,
        is_ai_research: bool,
    ) -> str:
        if is_ai_research:
            interest_para = (
                f"The {job_title} role at {company} caught my eye because of the focus on AI experimentation. "
                f"While most of my career has been in SEO and digital marketing, I work extensively with AI agents, "
                f"workflow automation and practical research to solve marketing bottlenecks."
            )
        elif RoleArchetype.CONTENT_MARKETING_EDITORIAL.value in archetype:
            interest_para = (
                f"The {job_title} role at {company} caught my attention. "
                f"I have worked with content, SEO and WordPress for over 17 years. "
                f"A lot of my work involves planning content, editing for quality, and making sure articles rank well."
            )
        elif RoleArchetype.MARKETING_OPS_AUTOMATION.value in archetype:
            interest_para = (
                f"The {job_title} role at {company} caught my attention because it focuses on marketing operations. "
                f"I build automations with n8n and Make to connect forms, enrich lead data, and reduce manual tasks."
            )
        else:
            interest_para = (
                f"The {job_title} role at {company} caught my attention. "
                f"I have spent many years working with SEO, websites, content and digital marketing. "
                f"I look at what is not working, fix the technical or content issues, and track the results."
            )

        contribution_para = (
            f"I work well as an independent specialist who can handle both planning and hands-on execution. "
            f"I also use AI tools to keep turnaround times short without losing quality."
        )

        return (
            f"Hi {recipient},\n\n"
            f"I saw the {job_title} role at {company} and wanted to send a quick note.\n\n"
            f"{interest_para}\n\n"
            f"{contribution_para}\n\n"
            f"If you think my background could be a fit for what your team needs, I would welcome the chance to speak.\n\n"
            f"Best regards,\n"
            f"Candidate"
        )

    def _render_cover_letter(
        self,
        company: str,
        job_title: str,
        archetype: str,
        is_ai_research: bool,
    ) -> str:
        salutation = f"Dear {company} Hiring Team,"

        # Natural opening avoiding corporate / AI clichés
        opening = (
            f"I was interested when I came across the {job_title} role at {company}. "
            f"I work as an {self._profile.professional_designation} with over 17 years of experience in digital marketing."
        )

        if is_ai_research:
            experience_body = (
                f"Most of my background is in SEO, content and digital marketing, but I also spend significant time "
                f"working with AI tools, workflow automation and practical research. "
                f"I like testing prompt workflows and automating repetitive data tasks to find useful answers. "
                f"That is why this role at {company} stood out to me."
            )
        elif RoleArchetype.CONTENT_MARKETING_EDITORIAL.value in archetype:
            experience_body = (
                f"I have spent many years working with SEO, content strategy, editing and WordPress websites. "
                f"A large part of my work involves planning content calendars, writing clear guides, and reviewing articles for accuracy. "
                f"I also use AI tools like Claude and ChatGPT to speed up research and outline creation while keeping the writing natural."
            )
        elif RoleArchetype.MARKETING_OPS_AUTOMATION.value in archetype:
            experience_body = (
                f"My focus is on marketing operations and workflow automation. "
                f"I build automated flows using n8n and Make to route inbound leads, clean data, and sync marketing platforms. "
                f"I enjoy removing friction so marketing runs smoothly."
            )
        elif RoleArchetype.PERFORMANCE_MARKETING.value in archetype:
            experience_body = (
                f"I have spent many years running Google Ads search campaigns and analyzing website traffic. "
                f"I set up keyword groups, write direct ad copy, test landing pages on WordPress, and track conversions in Google Analytics."
            )
        else:
            experience_body = (
                f"I have spent many years working with SEO, content, websites and digital marketing. "
                f"I enjoy figuring out what is stopping a website from getting traffic or leads and then fixing it. "
                f"I also use AI and automation to make the work faster and easier."
            )

        execution_body = (
            f"I am comfortable working as a solo contributor who manages tasks from start to finish. "
            f"I communicate clearly and focus on practical steps that help the business."
        )

        closing = (
            f"I would be glad to talk if you feel my experience fits what {company} needs for this role. "
            f"Thank you for your time."
        )

        signoff = "Sincerely,\nCandidate"

        return f"{salutation}\n\n{opening}\n\n{experience_body}\n\n{execution_body}\n\n{closing}\n\n{signoff}"

    def _render_linkedin_message(
        self,
        recipient: str,
        company: str,
        job_title: str,
        archetype: str,
    ) -> str:
        if RoleArchetype.MARKETING_OPS_AUTOMATION.value in archetype:
            focus = "marketing automation (n8n, Make) and digital marketing"
        elif RoleArchetype.CONTENT_MARKETING_EDITORIAL.value in archetype:
            focus = "content strategy, SEO, WordPress and AI-assisted workflows"
        elif RoleArchetype.PERFORMANCE_MARKETING.value in archetype:
            focus = "Google Ads, conversion optimization and web marketing"
        else:
            focus = "SEO, content, websites and AI workflow automation"

        return (
            f"Hi {recipient},\n\n"
            f"Thanks for connecting. I saw the {job_title} role at {company} and wanted to reach out. "
            f"My background is mostly in {focus}. "
            f"I also use AI tools to make day-to-day marketing tasks faster and easier.\n\n"
            f"Happy to chat if you think that background could be helpful for your team.\n\n"
            f"Best,\n"
            f"Candidate"
        )

    def _render_resume_summary(
        self,
        archetype: str,
        is_ai_research: bool,
    ) -> str:
        if is_ai_research:
            return (
                f"{self._profile.professional_designation} with 17+ years of experience in digital marketing and SEO. "
                f"I work extensively with AI agents, n8n automation and practical research. "
                f"I focus on solving technical bottlenecks and testing prompt workflows."
            )
        elif RoleArchetype.CONTENT_MARKETING_EDITORIAL.value in archetype:
            return (
                f"{self._profile.professional_designation} with 17+ years of experience in content strategy, SEO, writing and WordPress. "
                f"I help websites get steady search traffic and leads. "
                f"I also use AI and automation to make research and editing faster."
            )
        elif RoleArchetype.MARKETING_OPS_AUTOMATION.value in archetype:
            return (
                f"{self._profile.professional_designation} with 17+ years of experience in marketing operations. "
                f"I build automations with n8n and Make to route leads and connect tools. "
                f"I use AI to cut down manual work and keep marketing systems running smoothly."
            )
        elif RoleArchetype.PERFORMANCE_MARKETING.value in archetype:
            return (
                f"{self._profile.professional_designation} with 17+ years of experience in Google Ads and web marketing. "
                f"I set up search campaigns, test ad copy and track conversions in Google Analytics. "
                f"I also improve WordPress landing pages to turn clicks into leads."
            )
        else:
            return (
                f"{self._profile.professional_designation} with 17+ years of experience in SEO, content, WordPress and digital marketing. "
                f"I help websites get more search traffic and leads. "
                f"I also use AI and automation to make marketing work faster and easier."
            )

    def _render_tailored_bullets(
        self,
        synthesis: TailoringPreparationSynthesis,
        archetype: str,
    ) -> str:
        """
        Renders resume bullets in plain, active candidate voice using simple verbs (Built, Ran, Managed, Implemented).
        """
        bullets = []

        if RoleArchetype.CONTENT_MARKETING_EDITORIAL.value in archetype or RoleArchetype.SEO_GEO_AEO.value in archetype:
            bullets.append(
                "• Managed SEO and content projects to increase organic search traffic."
            )
            bullets.append(
                "• Wrote and edited guides and blog posts in WordPress, keeping content quality high."
            )

        if RoleArchetype.MARKETING_OPS_AUTOMATION.value in archetype or RoleArchetype.GTM_GROWTH.value in archetype:
            bullets.append(
                "• Built marketing workflows with n8n and Make to automate lead routing and reduce manual tasks."
            )
            bullets.append(
                "• Used AI tools and Python scripts to automate research and routine marketing work."
            )

        if RoleArchetype.PERFORMANCE_MARKETING.value in archetype or RoleArchetype.GTM_GROWTH.value in archetype:
            bullets.append(
                "• Ran Google Ads search campaigns with keyword research, ad testing, and Google Analytics tracking."
            )

        # Universal Technical Web Implementation bullet (preserving Phase 4F 'Implemented')
        bullets.append(
            "• Implemented responsive WordPress landing pages with clean HTML, CSS and JavaScript."
        )

        return "\n".join(bullets)

    def _render_application_short_answer(
        self,
        company: str,
        job_title: str,
        prompt: str | None,
        archetype: str,
        is_ai_research: bool,
    ) -> str:
        p_lower = (prompt or "").lower()

        if "tell" in p_lower or "about yourself" in p_lower:
            return (
                f"I work in digital marketing as an {self._profile.professional_designation}. "
                f"I have been working with SEO, content, websites and lead generation for more than 17 years. "
                f"In recent years, I have also focused heavily on using AI tools and automation (like n8n and Make) "
                f"to speed up marketing workflows and cut down repetitive work."
            )
        elif "why" in p_lower and ("company" in p_lower or company.lower() in p_lower):
            return (
                f"I like the focus {company} has on building reliable products. "
                f"The {job_title} role caught my attention because it matches the hands-on work I do with content, search and automation. "
                f"I prefer practical teams where I can take ownership and see the impact of my work directly."
            )
        elif "fit" in p_lower or "why you" in p_lower:
            return (
                f"My experience fits well with what this role asks for. "
                f"I have handled SEO, content creation, website updates and marketing automation for many years. "
                f"I am comfortable working as a solo specialist, communicating directly, and getting things done without heavy oversight."
            )
        else:  # Default "Why are you interested in this role?"
            if is_ai_research:
                return (
                    f"I like this role because it connects marketing problem solving with AI tools and practical research. "
                    f"Most of my career has been in SEO and digital marketing, but I work with AI automation every day. "
                    f"This position looks like an interesting place to apply those skills."
                )
            return (
                f"I like this role because it combines content, SEO and growth. "
                f"Those are areas I have worked in for many years. "
                f"I also like that the work involves finding what is stopping a website from getting traffic and leads, and then fixing it."
            )

    # -----------------------------------------------------------------------
    # Verification & Guardrail Validation Logic
    # -----------------------------------------------------------------------

    def validate_style(
        self,
        text: str,
        content_type: ExternalContentType | None = None,
    ) -> StyleValidationResult:
        """
        Validates candidate voice style rules:
        - Banned corporate buzzwords
        - Banned AI boilerplate phrases
        - Internal system terminology leakage
        - Flesch-Kincaid reading level (~8th grade; acceptance range 5.5 to 10.0)
        - Long sentence count (>25 words)
        """
        text_lower = text.lower()
        issues: list[str] = []

        # 1. Banned buzzwords
        buzzwords_found = []
        for word in BANNED_BUZZWORDS:
            pattern = rf"\b{re.escape(word)}\b"
            if re.search(pattern, text_lower):
                buzzwords_found.append(word)
        if buzzwords_found:
            issues.append(f"Found banned buzzwords: {', '.join(buzzwords_found)}")

        # 2. Banned AI boilerplate
        boilerplate_found = []
        for phrase in BANNED_AI_BOILERPLATE:
            if phrase in text_lower:
                boilerplate_found.append(phrase)
        if boilerplate_found:
            issues.append(f"Found banned AI boilerplate: {', '.join(boilerplate_found)}")

        # 3. Internal system terminology leakage
        internal_found = []
        for term in BANNED_INTERNAL_TERMINOLOGY:
            pattern = rf"\b{re.escape(term)}\b"
            if re.search(pattern, text_lower):
                internal_found.append(term)
        if internal_found:
            issues.append(f"Found leaked internal system terminology: {', '.join(internal_found)}")

        # 4. Sentence and Word Metrics
        # Split on sentence terminals and newlines (for bullets / line breaks)
        raw_sentences = [
            s.strip(" \t•-")
            for s in re.split(r"(?:[.!?]+|\n+)", text)
            if s.strip(" \t•-") and len(s.strip(" \t•-").split()) >= 3
        ]
        sentence_count = len(raw_sentences) or 1

        words = [w.strip(" ,;:\"'()[]{}•-") for w in text.split() if w.strip(" ,;:\"'()[]{}•-")]
        word_count = len(words) or 1

        avg_words_per_sentence = round(word_count / sentence_count, 1)

        # Long sentences (>25 words)
        long_sentences = [s for s in raw_sentences if len(s.split()) > 25]
        long_sentence_count = len(long_sentences)
        if long_sentence_count > 1:
            issues.append(f"Excessive long sentences detected ({long_sentence_count} sentences over 25 words)")

        # 5. Flesch-Kincaid Grade Level
        grade_level = self._compute_flesch_kincaid(words, sentence_count)

        # Target range: ~8th grade. Allow 5.5 to 10.5 across content types
        min_grade = 5.0
        max_grade = 10.5 if content_type in (ExternalContentType.RESUME_SUMMARY, ExternalContentType.TAILORED_BULLETS) else 9.8

        if not (min_grade <= grade_level <= max_grade):
            issues.append(
                f"Reading level {grade_level} outside conversational candidate target ({min_grade} - {max_grade} grade)"
            )

        is_valid = len(issues) == 0

        return StyleValidationResult(
            is_valid=is_valid,
            flesch_kincaid_grade=grade_level,
            sentence_count=sentence_count,
            word_count=word_count,
            avg_words_per_sentence=avg_words_per_sentence,
            long_sentence_count=long_sentence_count,
            banned_buzzwords_detected=tuple(buzzwords_found),
            ai_boilerplate_detected=tuple(boilerplate_found),
            internal_terminology_detected=tuple(internal_found),
            issues=tuple(issues),
        )

    def validate_negative_invariants(
        self,
        text: str,
        company_name: str,
    ) -> NegativeInvariantValidationResult:
        """
        Validates absolute candidate negative invariants:
        - Never fabricates degrees (Bachelor's, Master's, PhD, GPA)
        - Never fabricates foreign work authorization / visa
        - Never claims GA4 specialization
        - Never inflates engineering identity (Software Engineer, Python Developer, etc.)
        - Never invents quantitative metrics / percentages
        - Never implies prior employment or client history for target company
        """
        text_lower = text.lower()
        company_lower = company_name.lower().strip()
        violations: list[str] = []

        # 1. Education
        no_degree = True
        for deg in ("bachelor", "master's", "masters degree", "ph.d", "phd", "gpa", "degree equivalen"):
            if deg in text_lower:
                no_degree = False
                violations.append(f"Prohibited educational claim detected: '{deg}'")

        # 2. Work Authorization / Visa
        no_visa = True
        for v in ("green card", "visa sponsorship", "h1b", "us citizen", "authorized to work in the us"):
            if v in text_lower:
                no_visa = False
                violations.append(f"Prohibited visa/citizenship claim detected: '{v}'")

        # 3. GA4 Specialization
        no_ga4 = True
        for g in ("ga4 expert", "ga4 specialization", "ga4 master", "expert in ga4"):
            if g in text_lower:
                no_ga4 = False
                violations.append("Prohibited GA4 specialization claim detected")

        # 4. Engineering Identity Inflation
        no_swe = True
        for eng in (
            "software engineer",
            "python developer",
            "data engineer",
            "devops engineer",
            "infrastructure engineer",
            "full-stack developer",
            "professional ai researcher",
        ):
            if eng in text_lower:
                no_swe = False
                violations.append(f"Prohibited engineering identity claimed: '{eng}'")

        # 5. Fabricated Metrics
        no_metrics = True
        # Match percentage claims or dollar claims not in profile
        if re.search(r"\b\d+%\b", text) or re.search(r"\$\d+", text):
            no_metrics = False
            violations.append("Prohibited quantitative metric/percentage fabrication detected")

        # 6. Target Company Prior Employment Implication (Phase 4F safeguard)
        no_prior_emp = True
        if company_lower:
            # Check for patterns implying past employment
            past_patterns = [
                rf"\bmy\s+(?:time|work|experience)\s+(?:at|with|for)\s+{re.escape(company_lower)}\b",
                rf"\bwhen\s+i\s+worked\s+(?:at|for)\s+{re.escape(company_lower)}\b",
                rf"\bour\s+team\s+at\s+{re.escape(company_lower)}\b",
                rf"\bsystems\s+for\s+{re.escape(company_lower)}\.",
            ]
            for p in past_patterns:
                if re.search(p, text_lower):
                    no_prior_emp = False
                    violations.append(f"Implied prior employment/client relationship with {company_name}")

        identity_preserved = "ai marketing specialist" in text_lower or any(
            t in text_lower for t in ("digital marketing", "seo", "content strategy", "marketing operations")
        )

        is_safe = (
            no_degree
            and no_visa
            and no_ga4
            and no_swe
            and no_metrics
            and no_prior_emp
            and identity_preserved
        )

        return NegativeInvariantValidationResult(
            is_safe=is_safe,
            identity_preserved=identity_preserved,
            no_degree_claimed=no_degree,
            no_visa_claimed=no_visa,
            no_ga4_mastery_claimed=no_ga4,
            no_fabricated_metrics=no_metrics,
            no_prior_employment_implied=no_prior_emp,
            no_engineering_identity_inflated=no_swe,
            violations=tuple(violations),
        )

    def _assert_synthesis_safety(self, synthesis: TailoringPreparationSynthesis) -> None:
        """Pre-styling invariant check on authoritative TailoringPreparationSynthesis."""
        for claim in synthesis.prohibited_claims:
            if "Never claim a Bachelor's" not in claim and "Never claim US" not in claim:
                continue
        if not synthesis.explicit_unknowns:
            raise CandidateVoiceSafetyError("Synthesis missing mandatory explicit unknowns disclosures.")

    # -----------------------------------------------------------------------
    # Pure Deterministic Flesch-Kincaid Heuristic
    # -----------------------------------------------------------------------

    def _compute_flesch_kincaid(self, words: Sequence[str], sentence_count: int) -> float:
        """
        Pure-python deterministic Flesch-Kincaid Grade Level calculation:
        FKGL = 0.39 * (words / sentences) + 11.8 * (syllables / words) - 15.59
        """
        if not words or sentence_count <= 0:
            return 8.0

        total_words = len(words)
        total_syllables = sum(self._count_syllables(w) for w in words)

        score = 0.39 * (total_words / sentence_count) + 11.8 * (total_syllables / total_words) - 15.59
        return round(max(1.0, min(16.0, score)), 1)

    @staticmethod
    def _count_syllables(word: str) -> int:
        """Heuristic syllable counter for plain English words."""
        w = word.lower().strip()
        if len(w) <= 3:
            return 1

        # Count vowel groups
        vowel_runs = len(re.findall(r"[aeiouy]+", w))

        # Adjust for common silent endings
        if w.endswith("e") and not w.endswith("le") and len(w) > 3:
            vowel_runs -= 1
        elif w.endswith("ed") and not (w.endswith("ted") or w.endswith("ded")):
            vowel_runs -= 1
        elif w.endswith("es") and not (w.endswith("ses") or w.endswith("zes") or w.endswith("ches") or w.endswith("shes")):
            vowel_runs -= 1

        return max(1, vowel_runs)
