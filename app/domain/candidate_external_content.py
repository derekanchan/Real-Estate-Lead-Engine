"""
Domain Models: Candidate External Writing Content & Style Layer

Purpose:
Represents immutable candidate-facing drafts (emails, cover letters, messages, summaries, Q&A)
derived strictly from verified TailoringPreparationSynthesis facts.

Enforces:
- DRAFT status with mandatory human review disclaimer
- Plain, conversational candidate voice (~8th grade reading level)
- Rejection of corporate buzzwords, AI boilerplate, and internal system terminology
- Zero-hallucination negative invariant preservation
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from uuid import UUID, uuid4


class ExternalContentType(Enum):
    """Supported external candidate-facing content formats."""

    RECRUITER_EMAIL = "recruiter_email"
    HIRING_MANAGER_EMAIL = "hiring_manager_email"
    COVER_LETTER = "cover_letter"
    LINKEDIN_MESSAGE = "linkedin_message"
    RESUME_SUMMARY = "resume_summary"
    TAILORED_BULLETS = "tailored_bullets"
    APPLICATION_SHORT_ANSWER = "application_short_answer"


class ExternalDraftStatus(Enum):
    """Mandatory status for external candidate drafts."""

    DRAFT_HUMAN_REVIEW_REQUIRED = "DRAFT -- REQUIRES CANDIDATE REVIEW AND APPROVAL PRIOR TO SENDING"


@dataclass(frozen=True, slots=True)
class StyleValidationResult:
    """Style and readability metrics for candidate voice compliance."""

    is_valid: bool
    flesch_kincaid_grade: float
    sentence_count: int
    word_count: int
    avg_words_per_sentence: float
    long_sentence_count: int  # Sentences with > 25 words
    banned_buzzwords_detected: tuple[str, ...] = ()
    ai_boilerplate_detected: tuple[str, ...] = ()
    internal_terminology_detected: tuple[str, ...] = ()
    issues: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class NegativeInvariantValidationResult:
    """Rigorous factual safety validation results."""

    is_safe: bool
    identity_preserved: bool
    no_degree_claimed: bool
    no_visa_claimed: bool
    no_ga4_mastery_claimed: bool
    no_fabricated_metrics: bool
    no_prior_employment_implied: bool
    no_engineering_identity_inflated: bool
    violations: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ExternalCandidateDraft:
    """
    Immutable candidate-facing draft rendered in the candidate's natural voice.
    Strictly marked as DRAFT requiring human review before any external transmission.
    """

    content_type: ExternalContentType
    rendered_text: str
    source_opportunity_id: UUID
    source_synthesis_id: UUID
    source_synthesis_fingerprint: str
    reading_level_score: float
    style_validation: StyleValidationResult
    safety_validation: NegativeInvariantValidationResult
    disclosures_included: tuple[str, ...] = ()
    draft_status: str = ExternalDraftStatus.DRAFT_HUMAN_REVIEW_REQUIRED.value
    draft_id: UUID = field(default_factory=uuid4)
    generated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def __post_init__(self) -> None:
        if not self.rendered_text.strip():
            raise ValueError("ExternalCandidateDraft rendered_text cannot be empty.")
        if not (self.draft_status and "DRAFT" in self.draft_status):
            raise ValueError("ExternalCandidateDraft must maintain DRAFT status requiring human review.")
        if len(self.source_synthesis_fingerprint.strip()) != 64:
            raise ValueError("source_synthesis_fingerprint must be a 64-char SHA-256 string.")
