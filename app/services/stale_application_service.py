from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID

from app.domain.opportunity import Opportunity, PipelineStatus
from app.domain.opportunity_outcome import (
    OpportunityOutcome,
    OutcomeEvent,
    OutcomeEventType,
    OutcomeLifecycleStatus,
)
from app.domain.stale_application import (
    FollowUpConfig,
    FollowUpRecordRequest,
    FollowUpRecordResult,
    StaleAssessment,
    StaleScanSummary,
)
from app.repositories.opportunity_outcome_repository import OpportunityOutcomeRepository
from app.repositories.opportunity_repository import OpportunityRepository


class StaleApplicationService:
    """
    Service providing deterministic stale application detection, follow-up eligibility evaluation,
    follow-up action recording (OutcomeEventType.NOTE_ADDED), and optional NO_RESPONSE finalization.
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

    def evaluate_opportunity_staleness(
        self,
        opportunity_id: UUID,
        now: datetime | None = None,
        config: FollowUpConfig | None = None,
    ) -> StaleAssessment:
        """
        Evaluate staleness and follow-up eligibility for a single opportunity.
        Read-only; does not mutate any persisted state.
        """
        cfg = config or FollowUpConfig()
        current_time = now or datetime.now(timezone.utc)

        opp = self._opp_repo.get_by_id(opportunity_id)
        if opp is None:
            raise ValueError(f"Opportunity '{opportunity_id}' not found.")

        outcome = self._outcome_repo.get_outcome_by_opportunity_id(opportunity_id)
        if outcome is None:
            raise ValueError(f"Outcome record for opportunity '{opportunity_id}' not found.")

        # Check basic eligibility status: must be APPLIED with no recruiter response and not closed
        if (
            opp.status != PipelineStatus.APPLIED
            or outcome.current_status != OutcomeLifecycleStatus.APPLIED
            or outcome.applied_at is None
            or outcome.first_response_at is not None
            or outcome.closed_at is not None
        ):
            return StaleAssessment(
                opportunity_id=opportunity_id,
                is_stale=False,
                age_days=0.0,
                is_eligible_for_follow_up=False,
                eligibility_reason=f"Opportunity is not in an active un-responded APPLIED state (pipeline={opp.status.value}, outcome={outcome.current_status.value}).",
                existing_follow_up_count=0,
            )

        # Calculate age
        age_seconds = (current_time - outcome.applied_at).total_seconds()
        age_days = max(0.0, age_seconds / 86400.0)

        is_stale = age_days >= cfg.stale_threshold_days

        if not is_stale:
            return StaleAssessment(
                opportunity_id=opportunity_id,
                is_stale=False,
                age_days=age_days,
                is_eligible_for_follow_up=False,
                eligibility_reason=f"Application is fresh ({age_days:.1f} days < {cfg.stale_threshold_days} days threshold).",
                existing_follow_up_count=0,
            )

        # Inspect follow-up history from OutcomeEvents
        events = self._outcome_repo.get_events_for_opportunity(opportunity_id)
        follow_up_events = [
            e for e in events
            if e.event_type == OutcomeEventType.NOTE_ADDED and isinstance(e.metadata, dict) and e.metadata.get("action") == "follow_up"
        ]
        follow_up_count = len(follow_up_events)

        if follow_up_count >= cfg.max_follow_up_attempts:
            return StaleAssessment(
                opportunity_id=opportunity_id,
                is_stale=True,
                age_days=age_days,
                is_eligible_for_follow_up=False,
                eligibility_reason=f"Max follow-up attempts reached ({follow_up_count}/{cfg.max_follow_up_attempts}).",
                existing_follow_up_count=follow_up_count,
            )

        if follow_up_count > 0:
            latest_ev = follow_up_events[-1]
            latest_follow_up_at = latest_ev.occurred_at
            cooldown_seconds = cfg.follow_up_cooldown_days * 86400.0
            next_eligible = latest_follow_up_at + timedelta(days=cfg.follow_up_cooldown_days)
            elapsed_since_last = (current_time - latest_follow_up_at).total_seconds()

            if elapsed_since_last < cooldown_seconds:
                return StaleAssessment(
                    opportunity_id=opportunity_id,
                    is_stale=True,
                    age_days=age_days,
                    is_eligible_for_follow_up=False,
                    eligibility_reason=f"Cooldown active until {next_eligible.isoformat()}.",
                    existing_follow_up_count=follow_up_count,
                    latest_follow_up_at=latest_follow_up_at,
                    next_eligible_follow_up_at=next_eligible,
                )

            return StaleAssessment(
                opportunity_id=opportunity_id,
                is_stale=True,
                age_days=age_days,
                is_eligible_for_follow_up=True,
                eligibility_reason=f"Eligible for follow-up #{follow_up_count + 1} (cooldown expired).",
                existing_follow_up_count=follow_up_count,
                latest_follow_up_at=latest_follow_up_at,
            )

        # First follow-up
        return StaleAssessment(
            opportunity_id=opportunity_id,
            is_stale=True,
            age_days=age_days,
            is_eligible_for_follow_up=True,
            eligibility_reason=f"Eligible for initial follow-up (application age {age_days:.1f} days >= {cfg.stale_threshold_days} days).",
            existing_follow_up_count=0,
        )

    def scan_stale_applications(
        self,
        now: datetime | None = None,
        config: FollowUpConfig | None = None,
    ) -> StaleScanSummary:
        """
        Scan all persisted outcomes for stale applications and follow-up eligibility.
        Read-only query operation; 100% idempotent and mutation-free.
        """
        cfg = config or FollowUpConfig()
        current_time = now or datetime.now(timezone.utc)

        all_outcomes = self._outcome_repo.list_outcomes()
        assessments: list[StaleAssessment] = []
        stale_count = 0
        eligible_count = 0

        for outcome in all_outcomes:
            if outcome.current_status == OutcomeLifecycleStatus.APPLIED and outcome.first_response_at is None and outcome.closed_at is None:
                assessment = self.evaluate_opportunity_staleness(
                    opportunity_id=outcome.opportunity_id,
                    now=current_time,
                    config=cfg,
                )
                assessments.append(assessment)
                if assessment.is_stale:
                    stale_count += 1
                if assessment.is_eligible_for_follow_up:
                    eligible_count += 1

        return StaleScanSummary(
            total_scanned=len(assessments),
            stale_count=stale_count,
            eligible_count=eligible_count,
            assessments=tuple(assessments),
            scanned_at=current_time,
        )

    def record_follow_up(
        self,
        request: FollowUpRecordRequest,
        config: FollowUpConfig | None = None,
    ) -> FollowUpRecordResult:
        """
        Record a follow-up action on an eligible applied opportunity.
        Enforces cooldown and maximum attempt guards, logs an append-only OutcomeEvent,
        and leaves Opportunity and Outcome in APPLIED status.
        """
        opp_id = request.opportunity_id
        cfg = config or FollowUpConfig()
        now = request.sent_at or datetime.now(timezone.utc)

        # 1. Evaluate eligibility
        assessment = self.evaluate_opportunity_staleness(opp_id, now=now, config=cfg)
        if not assessment.is_eligible_for_follow_up:
            raise ValueError(
                f"Opportunity '{opp_id}' is not eligible for follow-up: {assessment.eligibility_reason}"
            )

        attempt_number = assessment.existing_follow_up_count + 1

        # 2. Fetch records
        opp = self._opp_repo.get_by_id(opp_id)
        if opp is None:
            raise ValueError(f"Opportunity '{opp_id}' not found.")

        outcome = self._outcome_repo.get_outcome_by_opportunity_id(opp_id)
        if outcome is None:
            raise ValueError(f"Outcome record for opportunity '{opp_id}' not found.")

        # 3. Create and append OutcomeEvent (OutcomeEventType.NOTE_ADDED)
        metadata = {
            "action": "follow_up",
            "attempt_number": attempt_number,
            "channel": request.channel.strip().lower(),
            "performed_by": request.performed_by,
            "sent_at": now.isoformat(),
            "notes": request.notes,
            "previous_pipeline_status": opp.status.value,
            "resulting_pipeline_status": opp.status.value,
            "previous_outcome_status": outcome.current_status.value,
            "resulting_outcome_status": outcome.current_status.value,
        }

        event = OutcomeEvent(
            opportunity_id=opp_id,
            source_document_id=opp.source_document_id,
            outcome_id=outcome.id,
            event_type=OutcomeEventType.NOTE_ADDED,
            occurred_at=now,
            reason=f"Follow-up attempt #{attempt_number} recorded via {request.channel}",
            metadata=metadata,
        )
        saved_event = self._outcome_repo.record_event(event)

        return FollowUpRecordResult(
            opportunity=opp,
            outcome=outcome,
            event=saved_event,
            attempt_number=attempt_number,
            channel=request.channel.strip().lower(),
            performed_by=request.performed_by,
            sent_at=now,
            notes=request.notes,
        )

    def finalize_no_response_timeout(
        self,
        opportunity_id: UUID,
        timed_out_at: datetime | None = None,
        reason: str | None = None,
    ) -> OpportunityOutcome:
        """
        Optionally finalize an abandoned/stale opportunity as NO_RESPONSE.
        Coordinates PipelineStatus.COMPLETED and OutcomeLifecycleStatus.NO_RESPONSE,
        sets closed_at, and logs an OutcomeEventType.NO_RESPONSE event.
        """
        opp = self._opp_repo.get_by_id(opportunity_id)
        if opp is None:
            raise ValueError(f"Opportunity '{opportunity_id}' not found.")

        outcome = self._outcome_repo.get_outcome_by_opportunity_id(opportunity_id)
        if outcome is None:
            raise ValueError(f"Outcome record for opportunity '{opportunity_id}' not found.")

        if outcome.current_status != OutcomeLifecycleStatus.APPLIED:
            raise ValueError(
                f"Cannot timeout opportunity '{opportunity_id}' with outcome status '{outcome.current_status.value}'. Status must be 'applied'."
            )

        if not outcome.can_transition_to(OutcomeLifecycleStatus.NO_RESPONSE):
            raise ValueError(
                f"Invalid lifecycle transition from '{outcome.current_status.value}' to '{OutcomeLifecycleStatus.NO_RESPONSE.value}'"
            )

        now = timed_out_at or datetime.now(timezone.utc)
        reason_text = reason or "Application closed due to recruiter non-response timeout"

        # Update Outcome
        updated_outcome = outcome.transition_to(
            target_status=OutcomeLifecycleStatus.NO_RESPONSE,
            occurred_at=now,
            notes=reason_text,
        )
        saved_outcome = self._outcome_repo.update_outcome(updated_outcome)

        # Update Opportunity status to COMPLETED
        self._opp_repo.update_pipeline_status(opportunity_id, PipelineStatus.COMPLETED)

        # Record NO_RESPONSE Event
        event = OutcomeEvent(
            opportunity_id=opportunity_id,
            source_document_id=opp.source_document_id,
            outcome_id=saved_outcome.id,
            event_type=OutcomeEventType.NO_RESPONSE,
            occurred_at=now,
            reason=reason_text,
            metadata={
                "previous_pipeline_status": opp.status.value,
                "resulting_pipeline_status": PipelineStatus.COMPLETED.value,
                "previous_outcome_status": outcome.current_status.value,
                "resulting_outcome_status": OutcomeLifecycleStatus.NO_RESPONSE.value,
            },
        )
        self._outcome_repo.record_event(event)

        return saved_outcome
