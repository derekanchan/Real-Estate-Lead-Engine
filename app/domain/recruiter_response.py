from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from uuid import UUID

from app.domain.opportunity import Opportunity, PipelineStatus
from app.domain.opportunity_outcome import OpportunityOutcome, OutcomeEvent


class ResponseType(Enum):
    """Controlled categorization of recruiter responses and interactions."""
    INTERVIEW_REQUEST = "interview_request"
    SCREENING_SCHEDULED = "screening_scheduled"
    TECHNICAL_INTERVIEW = "technical_interview"
    GENERAL_RESPONSE = "general_response"
    REJECTION = "rejection"
    NO_RESPONSE = "no_response"
    WITHDRAWAL = "withdrawal"


class InterviewType(Enum):
    """Types and modalities of job interviews."""
    PHONE_SCREEN = "phone_screen"
    VIDEO_CALL = "video_call"
    TECHNICAL_SCREEN = "technical_screen"
    ON_SITE = "on_site"
    TAKE_HOME = "take_home"
    OTHER = "other"


@dataclass(frozen=True, slots=True)
class InterviewDetails:
    """
    Structured details for an interview request or scheduled interview.
    """
    interview_type: InterviewType | str
    scheduled_at: datetime | None = None
    interviewer_names: str | None = None
    notes: str | None = None
    meeting_link: str | None = None
    round_number: int = 1

    def __post_init__(self) -> None:
        if isinstance(self.interview_type, InterviewType):
            type_val = self.interview_type.value
        elif isinstance(self.interview_type, str) and self.interview_type.strip():
            type_val = self.interview_type.strip().lower()
        else:
            raise ValueError("interview_type must be a valid InterviewType or non-empty string.")
        object.__setattr__(self, "interview_type", type_val)

        if self.round_number <= 0:
            raise ValueError(f"round_number must be positive, got {self.round_number}")


@dataclass(frozen=True, slots=True)
class RecruiterResponseRequest:
    """
    Immutable request to record a recruiter response or interview action.
    """
    opportunity_id: UUID
    response_type: ResponseType
    responded_at: datetime | None = None
    recruiter_name: str | None = None
    recruiter_email: str | None = None
    notes: str | None = None
    external_reference: str | None = None
    interview_details: InterviewDetails | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.opportunity_id, UUID):
            raise ValueError(f"opportunity_id must be a UUID instance, got {type(self.opportunity_id)}")
        if not isinstance(self.response_type, ResponseType):
            raise ValueError(f"response_type must be a ResponseType instance, got {type(self.response_type)}")
        if self.interview_details is not None and not isinstance(self.interview_details, InterviewDetails):
            raise ValueError(f"interview_details must be an InterviewDetails instance, got {type(self.interview_details)}")


@dataclass(frozen=True, slots=True)
class RecruiterResponseResult:
    """
    Immutable result containing the updated Opportunity, Outcome, and OutcomeEvent.
    """
    opportunity: Opportunity
    outcome: OpportunityOutcome
    event: OutcomeEvent
    response_type: ResponseType
    responded_at: datetime
    previous_pipeline_status: PipelineStatus
    resulting_pipeline_status: PipelineStatus
    previous_outcome_status: str
    resulting_outcome_status: str
    interview_details: InterviewDetails | None = None
