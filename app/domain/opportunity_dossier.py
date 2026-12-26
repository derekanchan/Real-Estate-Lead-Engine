"""
Domain Models: Opportunity Dossier and Paginated Inventory

Purpose:
Defines immutable domain models for the All Jobs Search, Browse, and Unified Dossier layer.
Provides clean separation between Priority Queue (Top 25) and General Accessibility (All Jobs).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Sequence
from uuid import UUID


@dataclass(frozen=True, slots=True)
class OpportunitySummaryItem:
    """Compact opportunity summary item for paginated inventory and search results."""

    id: UUID
    source_document_id: UUID
    job_title: str
    company: str
    source: str
    source_url: str
    status: str
    stage_a_recommendation: str
    stage_a_score: float
    stage_a_priority: str
    location: str | None = None
    remote_status: str | None = None
    queue_position: int | None = None
    global_priority_rank: int | None = None
    stage_b_recommendation: str | None = None
    stage_b_score: float | None = None
    stage_b_is_stale: bool = False
    human_review_decision: str | None = None
    human_review_state: str = "UNREVIEWED"
    evaluated_at: datetime | None = None
    created_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class PaginatedOpportunityList:
    """Container for paginated opportunity search and browse results."""

    items: tuple[OpportunitySummaryItem, ...]
    total_count: int
    page: int
    page_size: int
    total_pages: int
    has_next: bool
    has_prev: bool


@dataclass(frozen=True, slots=True)
class StageADossierSection:
    """Stage A section of the unified job dossier."""

    recommendation: str
    opportunity_score: float
    priority: str
    recommendation_confidence: float
    status: str
    evaluated_at: datetime | None
    supporting_evidence: tuple[dict[str, str], ...] = ()


@dataclass(frozen=True, slots=True)
class StageBDimensionItem:
    """Dimension result within Stage B dossier section."""

    dimension: str
    score: float
    weight: float
    evidence_state: str
    summary: str


@dataclass(frozen=True, slots=True)
class StageBDossierSection:
    """Stage B suitability section of the unified job dossier (None if unassessed)."""

    id: UUID
    recommendation: str
    suitability_score: float
    confidence: float
    candidate_profile_version: str
    evaluator_version: str
    job_input_fingerprint: str
    is_stale: bool
    stale_reason: str | None
    badges: tuple[str, ...]
    positive_highlights: tuple[str, ...]
    critical_blockers: tuple[str, ...]
    review_reasons: tuple[str, ...]
    summary: str
    assessed_at: datetime | None
    dimensions: tuple[StageBDimensionItem, ...]


@dataclass(frozen=True, slots=True)
class HumanReviewHistoryItem:
    """Individual human review event in the audit ledger."""

    decision: str
    sub_status: str
    decision_reason: str
    notes: str
    reviewer_identity: str
    decided_at: datetime


@dataclass(frozen=True, slots=True)
class HumanReviewDossierSection:
    """Human review section of the unified job dossier."""

    current_decision: str | None
    state: str
    sub_status: str | None = None
    decision_reason: str | None = None
    notes: str | None = None
    reviewer_identity: str | None = None
    decided_at: datetime | None = None
    history: tuple[HumanReviewHistoryItem, ...] = ()


@dataclass(frozen=True, slots=True)
class TailoringGateDossierSection:
    """Tailoring availability status in the unified job dossier."""

    is_available: bool
    reason: str


@dataclass(frozen=True, slots=True)
class OpportunityDossier:
    """
    Authoritative, unified read-only Job Dossier combining stored job content,
    Stage A relevance, Stage B suitability, Human Review, and Tailoring availability.
    """

    id: UUID
    source_document_id: UUID
    job_title: str
    company: str
    source: str
    source_url: str
    raw_description: str
    status: str
    stage_a: StageADossierSection
    human_review: HumanReviewDossierSection
    tailoring: TailoringGateDossierSection
    location: str | None = None
    remote_status: str | None = None
    salary: str | None = None
    queue_position: int | None = None
    global_priority_rank: int | None = None
    posted_at: datetime | None = None
    collected_at: datetime | None = None
    stage_b: StageBDossierSection | None = None
