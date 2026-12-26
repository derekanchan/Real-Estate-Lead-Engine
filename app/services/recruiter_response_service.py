from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

from app.domain.opportunity import Opportunity, PipelineStatus
from app.domain.opportunity_outcome import (
    OpportunityOutcome,
    OutcomeEvent,
    OutcomeEventType,
    OutcomeLifecycleStatus,
)
from app.domain.recruiter_response import (
    InterviewDetails,
    RecruiterResponseRequest,
    RecruiterResponseResult,
    ResponseType,
)
from app.repositories.opportunity_outcome_repository import OpportunityOutcomeRepository
from app.repositories.opportunity_repository import OpportunityRepository


class RecruiterResponseService:
    """
    Service coordinating the recording of recruiter responses, rejections,
    and interview tracking on APPLIED opportunities.
    """

    def __init__(
        self,
        opportunity_repository: OpportunityRepository | None = None,
        outcome_repository: OpportunityOutcomeRepository | None = None,
    ) -> None:
        self._opp_repo = (
            opportunity_repository
            if opportunity_repository is not None
            else OpportunityRepository()
        )
        self._outcome_repo = (
            outcome_repository
            if outcome_repository is not None
            else OpportunityOutcomeRepository()
        )

    def record_response(
        self,
        request: RecruiterResponseRequest,
    ) -> RecruiterResponseResult:
        """
        Record a recruiter response or interview action against an opportunity.
        Validates lifecycle state, synchronizes Opportunity and OpportunityOutcome,
        and logs an append-only OutcomeEvent.
        """
        opp_id = request.opportunity_id

        # 1. Load Opportunity
        opp = self._opp_repo.get_by_id(opp_id)
        if opp is None:
            raise ValueError(f"Opportunity '{opp_id}' not found.")

        # 2. Load OpportunityOutcome
        outcome = self._outcome_repo.get_outcome_by_opportunity_id(opp_id)
        if outcome is None:
            raise ValueError(f"Outcome record for opportunity '{opp_id}' not found.")

        # 3. Validate current state for response eligibility
        # The opportunity must have reached the APPLIED or active post-applied state
        allowed_source_outcome_statuses = {
            OutcomeLifecycleStatus.APPLIED,
            OutcomeLifecycleStatus.RESPONSE_RECEIVED,
            OutcomeLifecycleStatus.INTERVIEW,
        }

        if outcome.current_status not in allowed_source_outcome_statuses:
            raise ValueError(
                f"Cannot record recruiter response for opportunity '{opp_id}' with outcome status '{outcome.current_status.value}'. "
                f"Opportunity must be in an active applied state (APPLIED, RESPONSE_RECEIVED, or INTERVIEW)."
            )

        if opp.status != PipelineStatus.APPLIED:
            raise ValueError(
                f"Cannot record recruiter response for opportunity '{opp_id}' with pipeline status '{opp.status.value}'. "
                f"Opportunity pipeline status must be 'applied'."
            )

        # 4. Determine target outcome and pipeline statuses
        if request.response_type in {
            ResponseType.INTERVIEW_REQUEST,
            ResponseType.SCREENING_SCHEDULED,
            ResponseType.TECHNICAL_INTERVIEW,
        }:
            target_outcome_status = OutcomeLifecycleStatus.INTERVIEW
            target_pipe_status = PipelineStatus.APPLIED
            event_type = OutcomeEventType.INTERVIEW
            default_reason = f"Interview action recorded: {request.response_type.value}"

        elif request.response_type == ResponseType.GENERAL_RESPONSE:
            target_outcome_status = OutcomeLifecycleStatus.RESPONSE_RECEIVED
            target_pipe_status = PipelineStatus.APPLIED
            event_type = OutcomeEventType.RESPONSE_RECEIVED
            default_reason = "Recruiter response received"

        elif request.response_type == ResponseType.REJECTION:
            target_outcome_status = OutcomeLifecycleStatus.REJECTED
            target_pipe_status = PipelineStatus.REJECTED
            event_type = OutcomeEventType.REJECTED
            default_reason = "Application rejected by recruiter/employer"

        elif request.response_type == ResponseType.NO_RESPONSE:
            target_outcome_status = OutcomeLifecycleStatus.NO_RESPONSE
            target_pipe_status = PipelineStatus.COMPLETED
            event_type = OutcomeEventType.NO_RESPONSE
            default_reason = "No response received within timeout window"

        elif request.response_type == ResponseType.WITHDRAWAL:
            target_outcome_status = OutcomeLifecycleStatus.WITHDRAWN
            target_pipe_status = PipelineStatus.WITHDRAWN
            event_type = OutcomeEventType.WITHDRAWN
            default_reason = "Application withdrawn by applicant"

        else:
            raise ValueError(f"Unsupported response type: {request.response_type}")

        # 5. Check transition validity against domain rules
        if not outcome.can_transition_to(target_outcome_status):
            raise ValueError(
                f"Invalid outcome lifecycle transition from '{outcome.current_status.value}' to '{target_outcome_status.value}'"
            )

        # 6. Resolve timestamp
        response_time = request.responded_at or datetime.now(timezone.utc)

        # 7. Check idempotency / duplicate submission
        # If transitioning to terminal state that is already matching or repeated identical event
        events = self._outcome_repo.get_events_for_opportunity(opp_id)
        if events and events[-1].event_type == event_type and events[-1].occurred_at == response_time:
            raise ValueError(
                f"Duplicate event for opportunity '{opp_id}' with event type '{event_type.value}' at '{response_time}'."
            )

        # 8. Transition OpportunityOutcome
        notes_text = request.notes if request.notes is not None else outcome.notes
        updated_outcome = outcome.transition_to(
            target_status=target_outcome_status,
            occurred_at=response_time,
            notes=notes_text,
        )
        saved_outcome = self._outcome_repo.update_outcome(updated_outcome)

        # 9. Synchronize Opportunity
        if target_pipe_status != opp.status:
            saved_opp = self._opp_repo.update_pipeline_status(opp_id, target_pipe_status)
            if saved_opp is None:
                raise ValueError(f"Failed to update pipeline status to '{target_pipe_status.value}' for opportunity '{opp_id}'")
        else:
            saved_opp = opp

        # 10. Record OutcomeEvent
        metadata: dict[str, object] = {
            "response_type": request.response_type.value,
            "recruiter_name": request.recruiter_name,
            "recruiter_email": request.recruiter_email,
            "external_reference": request.external_reference,
            "notes": request.notes,
            "previous_pipeline_status": opp.status.value,
            "resulting_pipeline_status": target_pipe_status.value,
            "previous_outcome_status": outcome.current_status.value,
            "resulting_outcome_status": target_outcome_status.value,
        }

        if request.interview_details is not None:
            metadata["interview"] = {
                "interview_type": request.interview_details.interview_type,
                "scheduled_at": request.interview_details.scheduled_at.isoformat() if request.interview_details.scheduled_at else None,
                "interviewer_names": request.interview_details.interviewer_names,
                "meeting_link": request.interview_details.meeting_link,
                "round_number": request.interview_details.round_number,
                "interview_notes": request.interview_details.notes,
            }

        event = OutcomeEvent(
            opportunity_id=opp_id,
            source_document_id=opp.source_document_id,
            outcome_id=saved_outcome.id,
            event_type=event_type,
            occurred_at=response_time,
            reason=default_reason,
            metadata=metadata,
        )
        saved_event = self._outcome_repo.record_event(event)

        return RecruiterResponseResult(
            opportunity=saved_opp,
            outcome=saved_outcome,
            event=saved_event,
            response_type=request.response_type,
            responded_at=response_time,
            previous_pipeline_status=opp.status,
            resulting_pipeline_status=target_pipe_status,
            previous_outcome_status=outcome.current_status.value,
            resulting_outcome_status=target_outcome_status.value,
            interview_details=request.interview_details,
        )
