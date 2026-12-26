from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from uuid import UUID

from app.domain.opportunity import Opportunity
from app.domain.opportunity_outcome import OpportunityOutcome, OutcomeEvent


class SubmissionChannel(Enum):
    """Controlled representation of application submission channels."""
    COMPANY_PORTAL = "company_portal"
    EMAIL = "email"
    GREENHOUSE = "greenhouse"
    LEVER = "lever"
    ASHBY = "ashby"
    MANUAL = "manual"


@dataclass(frozen=True, slots=True)
class ApplicationSubmissionRequest:
    """
    Immutable request to record an application submission on an approved opportunity.
    """
    opportunity_id: UUID
    submission_channel: SubmissionChannel | str
    applied_at: datetime | None = None
    confirmation_reference: str | None = None
    customized_notes: str | None = None
    applicant: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.opportunity_id, UUID):
            raise ValueError(f"opportunity_id must be a UUID instance, got {type(self.opportunity_id)}")

        if isinstance(self.submission_channel, SubmissionChannel):
            channel_val = self.submission_channel.value
        elif isinstance(self.submission_channel, str) and self.submission_channel.strip():
            channel_val = self.submission_channel.strip().lower()
        else:
            raise ValueError("submission_channel must be a valid SubmissionChannel or non-empty string.")

        object.__setattr__(self, "submission_channel", channel_val)


@dataclass(frozen=True, slots=True)
class ApplicationSubmissionResult:
    """
    Immutable result containing the updated persistent state after recording an application submission.
    """
    opportunity: Opportunity
    outcome: OpportunityOutcome
    event: OutcomeEvent
    submission_channel: str
    applied_at: datetime
    confirmation_reference: str | None = None
    customized_notes: str | None = None
    applicant: str | None = None
