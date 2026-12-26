from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence
from uuid import UUID

from app.domain.evidence import Evidence, EvidenceCategory
from app.domain.opportunity import Opportunity, PipelineStatus
from app.repositories.evidence_repository import EvidenceRepository
from app.repositories.opportunity_repository import OpportunityRepository


@dataclass(frozen=True, slots=True)
class OpportunityDetail:
    """
    Enriched domain representation of an Opportunity with associated evidence and context.
    """

    opportunity: Opportunity
    job_title: str | None = None
    company: str | None = None
    supporting_evidence_ids: tuple[UUID, ...] = ()


class OpportunityPersistenceService:
    """
    Application-level service that coordinates retrieval and persistence of Opportunities
    and their associated Evidence context across domain repositories.
    """

    def __init__(
        self,
        opportunity_repository: OpportunityRepository | None = None,
        evidence_repository: EvidenceRepository | None = None,
    ) -> None:
        self._opportunity_repo = (
            opportunity_repository
            if opportunity_repository is not None
            else OpportunityRepository()
        )
        self._evidence_repo = (
            evidence_repository
            if evidence_repository is not None
            else EvidenceRepository()
        )

    def get_daily_opportunities(
        self,
        status: PipelineStatus | str | None = None,
    ) -> list[OpportunityDetail]:
        """
        Retrieve opportunities selected for the daily queue, enriched with job title/company context.
        """
        opportunities = self._opportunity_repo.get_daily_opportunities(status=status)
        return [self._enrich_opportunity(opp) for opp in opportunities]

    def count_opportunities(self) -> int:
        """
        Count total opportunities without fetching evidence context.
        """
        return self._opportunity_repo.count_opportunities()

    def get_opportunity_by_id(
        self,
        opportunity_id: UUID | str,
    ) -> OpportunityDetail | None:
        """
        Retrieve a single Opportunity by ID, enriched with job title/company and evidence context.
        """
        opportunity = self._opportunity_repo.get_by_id(opportunity_id)
        if opportunity is None:
            return None
        return self._enrich_opportunity(opportunity)

    def _enrich_opportunity(self, opportunity: Opportunity) -> OpportunityDetail:
        evidence_list = self._evidence_repo.get_by_document_id(opportunity.source_document_id)
        job_title = next(
            (e.value for e in evidence_list if e.category == EvidenceCategory.JOB_TITLE),
            None,
        )
        company = next(
            (e.value for e in evidence_list if e.category == EvidenceCategory.COMPANY),
            None,
        )
        ev_ids = tuple(e.id for e in evidence_list)
        return OpportunityDetail(
            opportunity=opportunity,
            job_title=job_title,
            company=company,
            supporting_evidence_ids=ev_ids,
        )
