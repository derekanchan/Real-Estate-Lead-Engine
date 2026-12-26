"""
Domain Object: TailoredApplicationArtifact

Purpose:
Represents strongly typed, evidence-grounded resume bullets, cover letters, and application artifacts.

Rules:
- Immutable dataclasses
- Grounded strictly in candidate CapabilityProfile and verified job Evidence
- Anti-fabrication guarantees
- Deterministic fallback support
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from app.domain.evidence import EvidenceCategory


@dataclass(frozen=True, slots=True)
class TailoredBullet:
    """
    Represents an evidence-grounded, candidate-verified resume bullet point.
    """

    text: str
    capability_name: str
    evidence_category: EvidenceCategory
    evidence_value: str
    rationale: str

    def __post_init__(self) -> None:
        if not self.text.strip():
            raise ValueError("TailoredBullet text cannot be empty.")
        if not self.capability_name.strip():
            raise ValueError("TailoredBullet capability_name cannot be empty.")
        if not self.evidence_value.strip():
            raise ValueError("TailoredBullet evidence_value cannot be empty.")


@dataclass(frozen=True, slots=True)
class TailoredCoverLetter:
    """
    Represents structured cover letter sections aligned to role requirements.
    """

    salutation: str
    opening_pitch: str
    core_alignment: str
    closing_call_to_action: str

    def format_full_text(self) -> str:
        """Format the complete cover letter as a single cohesive string."""
        sections = [
            self.salutation,
            self.opening_pitch,
            self.core_alignment,
            self.closing_call_to_action,
        ]
        return "\n\n".join(s.strip() for s in sections if s.strip())


@dataclass(frozen=True, slots=True)
class TailoredApplicationArtifact:
    """
    Complete application drafting artifact combining tailored bullets, cover letter,
    confidence score, and provenance citations.
    """

    opportunity_id: UUID
    job_title: str
    company_name: str
    tailored_bullets: tuple[TailoredBullet, ...]
    cover_letter: TailoredCoverLetter
    confidence_score: float
    provenance_citations: tuple[str, ...]

    def __post_init__(self) -> None:
        if not (0.0 <= self.confidence_score <= 1.0):
            raise ValueError(f"confidence_score {self.confidence_score} must be within [0.0, 1.0].")
