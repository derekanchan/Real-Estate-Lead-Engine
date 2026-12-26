from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

from app.domain.application_submission import (
    ApplicationSubmissionRequest,
    ApplicationSubmissionResult,
    SubmissionChannel,
)
from app.domain.opportunity import Opportunity, PipelineStatus
from app.domain.opportunity_outcome import (
    OpportunityOutcome,
    OutcomeEvent,
    OutcomeEventType,
    OutcomeLifecycleStatus,
)
from app.repositories.opportunity_outcome_repository import OpportunityOutcomeRepository
from app.repositories.opportunity_repository import OpportunityRepository


class ApplicationSubmissionService:
    """
    Service coordinating the transition of approved opportunities into the APPLIED lifecycle state.
    Validates eligibility, updates Opportunity and OpportunityOutcome entities synchronously,
    sets applied_at timestamps, and logs an append-only OutcomeEventType.APPLIED event.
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

    def submit_application(
        self,
        request: ApplicationSubmissionRequest,
    ) -> ApplicationSubmissionResult:
        """
        Record application submission on an approved opportunity.
        Transitions PipelineStatus.REVIEWED -> APPLIED and OutcomeLifecycleStatus.REVIEWED -> APPLIED.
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

        # 3. Validate current state
        # Reject already applied (idempotency guard)
        if opp.status == PipelineStatus.APPLIED or outcome.current_status == OutcomeLifecycleStatus.APPLIED:
            raise ValueError(f"Opportunity '{opp_id}' has already been submitted (status: APPLIED).")

        # Reject unreviewed, held (still QUEUED in opportunity status), rejected, or other invalid states
        if opp.status != PipelineStatus.REVIEWED:
            raise ValueError(
                f"Cannot submit application for opportunity '{opp_id}' with pipeline status '{opp.status.value}'. Opportunity must be in '{PipelineStatus.REVIEWED.value}' status."
            )

        if outcome.current_status != OutcomeLifecycleStatus.REVIEWED:
            raise ValueError(
                f"Cannot submit application for opportunity '{opp_id}' with outcome status '{outcome.current_status.value}'. Outcome must be in '{OutcomeLifecycleStatus.REVIEWED.value}' status."
            )

        if not outcome.can_transition_to(OutcomeLifecycleStatus.APPLIED):
            raise ValueError(
                f"Invalid outcome lifecycle transition from '{outcome.current_status.value}' to '{OutcomeLifecycleStatus.APPLIED.value}'"
            )

        # 4. Resolve timestamps
        applied_time = request.applied_at or datetime.now(timezone.utc)

        # 5. Transition OpportunityOutcome
        channel_str = (
            request.submission_channel
            if isinstance(request.submission_channel, str)
            else request.submission_channel.value
        )
        reason_text = f"Application submitted via {channel_str}"
        notes_text = request.customized_notes if request.customized_notes is not None else outcome.notes

        updated_outcome = outcome.transition_to(
            target_status=OutcomeLifecycleStatus.APPLIED,
            occurred_at=applied_time,
            notes=notes_text,
        )
        saved_outcome = self._outcome_repo.update_outcome(updated_outcome)

        # 6. Transition Opportunity
        saved_opp = self._opp_repo.update_pipeline_status(opp_id, PipelineStatus.APPLIED)
        if saved_opp is None:
            raise ValueError(f"Failed to update pipeline status to APPLIED for opportunity '{opp_id}'")

        # 7. Record OutcomeEvent (OutcomeEventType.APPLIED)
        metadata = {
            "submission_channel": channel_str,
            "confirmation_reference": request.confirmation_reference,
            "customized_notes": request.customized_notes,
            "applicant": request.applicant,
            "previous_pipeline_status": opp.status.value,
            "resulting_pipeline_status": PipelineStatus.APPLIED.value,
            "previous_outcome_status": outcome.current_status.value,
            "resulting_outcome_status": OutcomeLifecycleStatus.APPLIED.value,
        }

        event = OutcomeEvent(
            opportunity_id=opp_id,
            source_document_id=opp.source_document_id,
            outcome_id=saved_outcome.id,
            event_type=OutcomeEventType.APPLIED,
            occurred_at=applied_time,
            reason=reason_text,
            metadata=metadata,
        )
        saved_event = self._outcome_repo.record_event(event)

        return ApplicationSubmissionResult(
            opportunity=saved_opp,
            outcome=saved_outcome,
            event=saved_event,
            submission_channel=channel_str,
            applied_at=applied_time,
            confirmation_reference=request.confirmation_reference,
            customized_notes=request.customized_notes,
            applicant=request.applicant,
        )
