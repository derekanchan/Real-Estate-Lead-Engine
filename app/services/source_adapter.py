from __future__ import annotations

from datetime import datetime
from typing import Protocol, Sequence, runtime_checkable

from app.domain.opportunity_intake import SourceOpportunityPayload
from app.domain.raw_document import SourceType


@runtime_checkable
class SourceAdapter(Protocol):
    """
    Protocol defining the contract for discovering and fetching external job records.
    Contains NO intelligence, scoring, or decision-making logic.
    """

    @property
    def source_name(self) -> str:
        """
        Unique granular identifier of the source adapter instance
        (e.g., 'greenhouse_openai', 'lever_stripe', 'linkedin_us_remote').
        """
        ...

    @property
    def source_type(self) -> SourceType:
        """
        High-level classification taxonomy of the source (e.g., SourceType.LINKEDIN, SourceType.COMPANY_WEBSITE).
        """
        ...

    def fetch_opportunities(
        self,
        since: datetime | None = None,
        limit: int | None = None,
    ) -> Sequence[SourceOpportunityPayload]:
        """
        Retrieve raw opportunity payloads from the external source.
        """
        ...
