from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import TYPE_CHECKING, Sequence
from uuid import UUID

from app.domain.candidate_profile import EvidenceState

if TYPE_CHECKING:
    from app.domain.opportunity import Opportunity



class SuitabilityRecommendation(Enum):
    """
    Actionable recommendation produced by Stage B Candidate Suitability Engine.
    Reflects whether an opportunity is suitable FOR THIS CANDIDATE.
    """

    STRONG_FIT = "strong_fit"  # 90.0 - 100.0: High alignment, immediate pursuit
    GOOD_FIT = "good_fit"      # 75.0 - 89.9: Strong capability fit, minor learnable gaps
    REVIEW = "review"          # 60.0 - 74.9: Conditional fit, credential/engagement check needed
    LOW_FIT = "low_fit"        # < 60.0: Substantial mismatch or bureaucracy
    DISQUALIFIED = "disqualified"  # Explicit deal-breaker (PR, cold calling, SWE, etc.)


@dataclass(frozen=True, slots=True)
class SuitabilityDimensionResult:
    """
    Detailed, explainable evaluation of a single Stage B suitability dimension.
    """

    dimension_code: str
    dimension_name: str
    score: float
    weight: float
    evidence_state: EvidenceState
    positive_signals: tuple[str, ...] = ()
    negative_signals: tuple[str, ...] = ()
    unknowns: tuple[str, ...] = ()
    learnable_gaps: tuple[str, ...] = ()
    summary: str = ""

    def __post_init__(self) -> None:
        if not (0.0 <= self.score <= 100.0):
            raise ValueError(f"Dimension score must be between 0.0 and 100.0: {self.score}")
        if not (0.0 <= self.weight <= 1.0):
            raise ValueError(f"Dimension weight must be between 0.0 and 1.0: {self.weight}")


@dataclass(frozen=True, slots=True)
class CandidateSuitabilityAssessment:
    """
    Complete, immutable result of the Stage B Candidate Suitability evaluation.
    Provides structured explainability badges and dimension breakdowns.
    """

    suitability_score: float
    recommendation: SuitabilityRecommendation
    confidence: float
    dimensions: tuple[SuitabilityDimensionResult, ...]
    badges: tuple[str, ...] = ()
    critical_blockers: tuple[str, ...] = ()
    review_reasons: tuple[str, ...] = ()
    positive_highlights: tuple[str, ...] = ()
    summary: str = ""

    def __post_init__(self) -> None:
        if not (0.0 <= self.suitability_score <= 100.0):
            raise ValueError(f"suitability_score must be between 0.0 and 100.0: {self.suitability_score}")
        if not (0.0 <= self.confidence <= 1.0):
            raise ValueError(f"confidence must be between 0.0 and 1.0: {self.confidence}")
        if self.recommendation == SuitabilityRecommendation.DISQUALIFIED and self.suitability_score > 0.0:
            raise ValueError("Safety invariant: DISQUALIFIED suitability must have score 0.0")


# Runtime Version Constants
ACTIVE_CANDIDATE_PROFILE_VERSION: str = "v1.2"
ACTIVE_SUITABILITY_EVALUATOR_VERSION: str = "v1.0"
ASSESSMENT_SCHEMA_VERSION: int = 1


def compute_job_input_fingerprint(title: str, company: str, raw_content: str) -> str:
    """
    Computes canonical SHA-256 fingerprint over substantive job-content fields.
    SHA256(job_title + "\n" + company + "\n" + raw_content)
    """
    payload = f"{title}\n{company}\n{raw_content}".encode("utf-8")
    import hashlib
    return hashlib.sha256(payload).hexdigest()


def resolve_job_company(raw_content: str, source_url: str = "", existing_company: str | None = None) -> str:
    """
    Resolve authoritative job company name matching Stage B evaluation logic.
    Falls back from existing company -> raw_content header -> URL slug -> 'Unknown Company'.
    """
    if existing_company and existing_company.strip():
        return existing_company.strip()
    company = ""
    for line in (raw_content or "").splitlines()[:5]:
        if "company:" in line.lower():
            company = line.split(":", 1)[1].strip()
            break
    if not company and source_url and "weworkremotely.com/remote-jobs/" in source_url:
        slug = source_url.split("weworkremotely.com/remote-jobs/")[-1].split("?")[0].strip("/")
        if "-" in slug:
            company = slug.split("-")[0].replace("-", " ").strip().title()
    if not company:
        company = "Unknown Company"
    if company.lower() == "webfx":
        company = "WebFX"
    elif company.lower() == "better":
        company = "Better Proposals"
    elif company.lower() == "onthegosystems":
        company = "OnTheGoSystems"
    return company


def resolve_job_title(raw_content: str, source_url: str = "", existing_title: str | None = None) -> str:
    """
    Resolve authoritative job title matching Stage B evaluation logic.
    Falls back from existing title -> raw_content header -> URL slug -> 'Unknown Title'.
    """
    if existing_title and existing_title.strip():
        return existing_title.strip()
    title = ""
    for line in (raw_content or "").splitlines()[:5]:
        if "job title:" in line.lower() or "title:" in line.lower():
            title = line.split(":", 1)[1].strip()
            break
    if not title and source_url and "weworkremotely.com/remote-jobs/" in source_url:
        slug = source_url.split("weworkremotely.com/remote-jobs/")[-1].split("?")[0].strip("/")
        if "-" in slug:
            title = slug.split("-", 1)[1].replace("-", " ").strip().title()
    if not title:
        title = "Unknown Title"
    return title



@dataclass(frozen=True, slots=True)
class CandidateSuitabilityAssessmentRecord:
    """
    Persistent, immutable representation of a Stage B Candidate Suitability Assessment record.
    Matches candidate_suitability_assessments table schema.
    """

    id: UUID
    opportunity_id: UUID
    candidate_profile_version: str
    evaluator_version: str
    assessment_schema_version: int
    suitability_score: float
    recommendation: SuitabilityRecommendation
    confidence: float
    dimensions: tuple[SuitabilityDimensionResult, ...]
    badges: tuple[str, ...]
    critical_blockers: tuple[str, ...]
    review_reasons: tuple[str, ...]
    positive_highlights: tuple[str, ...]
    summary: str
    job_input_fingerprint: str
    assessed_at: datetime
    created_at: datetime

    def __post_init__(self) -> None:
        if not (0.0 <= self.suitability_score <= 100.0):
            raise ValueError(f"suitability_score must be between 0.0 and 100.0: {self.suitability_score}")
        if not (0.0 <= self.confidence <= 1.0):
            raise ValueError(f"confidence must be between 0.0 and 1.0: {self.confidence}")
        if self.recommendation == SuitabilityRecommendation.DISQUALIFIED and self.suitability_score > 0.0:
            raise ValueError("Safety invariant: DISQUALIFIED suitability must have score 0.0")


@dataclass(frozen=True, slots=True)
class EnrichedQueueItem:
    """
    Immutable representation of a Stage A queue opportunity enriched with at most
    one Stage B Candidate Suitability Assessment and derived advisory staleness state.
    Guarantees strict 1:1 cardinality with Stage A queue opportunities.
    """

    opportunity: Opportunity
    suitability_assessment: CandidateSuitabilityAssessmentRecord | None = None
    is_stale: bool = False
    stale_reason: str | None = None

    def __post_init__(self) -> None:
        if self.is_stale and self.stale_reason is None:
            object.__setattr__(self, "stale_reason", "JOB_CONTENT_CHANGED")

