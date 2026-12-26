"""
Domain Object: TailoringPreparationSynthesis

Purpose:
Represents immutable, evidence-grounded, anti-hallucinatory tailoring synthesis artifacts
linking Candidate Profile v1.2 with verified job evidence facts and Stage A/Stage B evaluations.

Rules:
- Immutable dataclasses (@dataclass(frozen=True, slots=True))
- Strictly grounded in verified Candidate Profile v1.2 facts
- 100% auditable requirement-to-evidence traceability
- Zero database mutations
- Anti-fabrication guarantees:
    - Never fabricates Bachelor's, Master's, or GPA
    - Never fabricates US/UK/EU work authorization or visa status
    - Never upgrades Google Analytics to GA4
    - Never converts Python-assisted workflows into Python Developer / Software Engineer
    - Never fabricates enterprise CRM mastery or corporate revenue pipeline ownership
    - Never fabricates metrics or percentages
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Sequence
from uuid import UUID, uuid4

from app.domain.candidate_profile import CandidateProfile, EvidenceState
from app.domain.candidate_suitability import CandidateSuitabilityAssessmentRecord
from app.domain.evidence import Evidence
from app.domain.human_review import HumanDecision, HumanDecisionSubStatus, HumanOpportunityReview

ACTIVE_SYNTHESIS_VERSION: str = "v1.0"


class RoleArchetype(Enum):
    """Primary professional positioning archetypes for candidate alignment."""

    SEO_GEO_AEO = "SEO / GEO / AEO & Modern Search"
    MARKETING_OPS_AUTOMATION = "Marketing Ops & Workflow Automation"
    PERFORMANCE_MARKETING = "Performance Marketing & Paid Acquisition"
    CONTENT_MARKETING_EDITORIAL = "Content Marketing & Editorial Strategy"
    GTM_GROWTH = "Marketing-Side GTM & Growth"


class MatchClassification(Enum):
    """Classification of requirement alignment against candidate facts."""

    DEMONSTRATED = "demonstrated"
    SOME_EXPERIENCE = "some_experience"
    TRANSFERABLE = "transferable"
    LEARNABLE_GAP = "learnable_gap"
    CREDENTIAL_CONSIDERATION = "credential_consideration"
    HARD_BLOCKER = "hard_blocker"
    SENIORITY_STRETCH = "seniority_stretch"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class GroundedBullet:
    """Individual resume bullet point with deterministic provenance."""

    bullet_text: str
    target_capability: str
    job_requirement_cited: str
    job_evidence_id: UUID | None
    evidence_state: EvidenceState
    safety_rationale: str

    def __post_init__(self) -> None:
        if not self.bullet_text.strip():
            raise ValueError("GroundedBullet bullet_text cannot be empty.")
        if not self.target_capability.strip():
            raise ValueError("GroundedBullet target_capability cannot be empty.")
        if not self.job_requirement_cited.strip():
            raise ValueError("GroundedBullet job_requirement_cited cannot be empty.")
        if not self.safety_rationale.strip():
            raise ValueError("GroundedBullet safety_rationale cannot be empty.")


@dataclass(frozen=True, slots=True)
class TraceabilityLink:
    """1:1 traceability link between a job requirement and verified candidate fact."""

    job_requirement: str
    job_evidence_supporting_text: str
    candidate_fact_source: str
    match_classification: MatchClassification
    allowed_claim: str
    disallowed_claim: str

    def __post_init__(self) -> None:
        if not self.job_requirement.strip():
            raise ValueError("TraceabilityLink job_requirement cannot be empty.")
        if not self.allowed_claim.strip():
            raise ValueError("TraceabilityLink allowed_claim cannot be empty.")
        if not self.disallowed_claim.strip():
            raise ValueError("TraceabilityLink disallowed_claim cannot be empty.")


@dataclass(frozen=True, slots=True)
class CoverLetterThemes:
    """Strategic themes for cover-letter preparation aligned to role requirements."""

    salutation: str
    opening: str
    alignment_themes: tuple[str, ...]
    closing: str

    def __post_init__(self) -> None:
        if not self.salutation.strip():
            raise ValueError("CoverLetterThemes salutation cannot be empty.")
        if not self.opening.strip():
            raise ValueError("CoverLetterThemes opening cannot be empty.")
        if not self.closing.strip():
            raise ValueError("CoverLetterThemes closing cannot be empty.")


@dataclass(frozen=True, slots=True)
class TailoringSynthesisInput:
    """Immutable input container for deterministic tailoring synthesis."""

    opportunity_id: UUID
    job_title: str
    company_name: str
    source_document_id: UUID | None
    raw_job_description: str
    job_input_fingerprint: str
    evidence_items: tuple[Evidence, ...]
    stage_a_recommendation: str
    stage_a_score: float
    stage_b_assessment: CandidateSuitabilityAssessmentRecord
    human_review_event: HumanOpportunityReview
    candidate_profile: CandidateProfile

    def __post_init__(self) -> None:
        if not self.job_title.strip():
            raise ValueError("TailoringSynthesisInput job_title cannot be empty.")
        if not self.company_name.strip():
            raise ValueError("TailoringSynthesisInput company_name cannot be empty.")
        if len(self.job_input_fingerprint.strip()) != 64:
            raise ValueError("TailoringSynthesisInput job_input_fingerprint must be a 64-char SHA-256 hex string.")
        if self.human_review_event.decision != HumanDecision.YES:
            raise ValueError(f"TailoringSynthesisInput requires HumanDecision.YES, got {self.human_review_event.decision}")
        if self.human_review_event.sub_status != HumanDecisionSubStatus.READY_FOR_TAILORING:
            raise ValueError(f"TailoringSynthesisInput requires READY_FOR_TAILORING, got {self.human_review_event.sub_status}")


@dataclass(frozen=True, slots=True)
class TailoringPreparationSynthesis:
    """
    Complete, immutable read-only synthesis artifact for operator review.
    Contains verified positioning, grounded bullets, disclosures, interview questions, and traceability.
    """

    synthesis_id: UUID = field(default_factory=uuid4)
    opportunity_id: UUID = field(default_factory=uuid4)
    candidate_profile_version: str = "v1.2"
    evaluator_version: str = "v1.0"
    synthesis_version: str = ACTIVE_SYNTHESIS_VERSION
    job_input_fingerprint: str = ""
    synthesized_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    confidence_score: float = 0.90

    # Role Positioning & Messaging
    target_role_archetype: str = RoleArchetype.SEO_GEO_AEO.value
    tailored_headline: str = ""
    positioning_pitch: str = ""
    professional_summary: str = ""

    # Structured Competency Sets
    grounded_bullets: tuple[GroundedBullet, ...] = ()
    demonstrated_skills: tuple[str, ...] = ()
    learnable_tool_gaps: tuple[str, ...] = ()
    transferable_competencies: tuple[str, ...] = ()

    # Risk & Boundary Disclosures
    hard_blockers: tuple[str, ...] = ()
    credential_considerations: tuple[str, ...] = ()
    explicit_unknowns: tuple[str, ...] = ()
    prohibited_claims: tuple[str, ...] = ()

    # Interview Preparation
    talking_points: tuple[str, ...] = ()
    likely_interview_questions: tuple[str, ...] = ()
    candidate_questions_for_employer: tuple[str, ...] = ()

    # Cover Letter Themes
    cover_letter_themes: CoverLetterThemes = field(
        default_factory=lambda: CoverLetterThemes(
            salutation="Dear Hiring Team,",
            opening="",
            alignment_themes=(),
            closing="",
        )
    )

    # Complete Traceability Audit Matrix
    traceability_matrix: tuple[TraceabilityLink, ...] = ()

    def __post_init__(self) -> None:
        if not (0.0 <= self.confidence_score <= 1.0):
            raise ValueError(f"confidence_score must be between 0.0 and 1.0, got {self.confidence_score}")
        if not self.tailored_headline.strip():
            raise ValueError("tailored_headline cannot be empty.")
        if not self.positioning_pitch.strip():
            raise ValueError("positioning_pitch cannot be empty.")
        if not self.professional_summary.strip():
            raise ValueError("professional_summary cannot be empty.")
        if not self.prohibited_claims:
            raise ValueError("prohibited_claims must contain explicit anti-hallucination guardrails.")
        if not self.explicit_unknowns:
            raise ValueError("explicit_unknowns must disclose unverified facts (e.g., visa status, GA4).")
