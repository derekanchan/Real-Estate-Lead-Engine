from __future__ import annotations

from datetime import datetime, timezone
from typing import Sequence
from uuid import UUID, uuid4

from app.domain.opportunity import Opportunity, PipelineStatus
from app.domain.opportunity_outcome import (
    OpportunityOutcome,
    OutcomeDecisionSnapshot,
    OutcomeEvent,
    OutcomeEventType,
    OutcomeLifecycleStatus,
)
from app.domain.opportunity_queue import DailyOpportunityQueue, QueuedOpportunity
from app.domain.opportunity_review import (
    MaterializedOpportunity,
    QueueMaterializationSummary,
    ReviewDecision,
    ReviewResult,
    ReviewVerdict,
)
from app.repositories.opportunity_outcome_repository import OpportunityOutcomeRepository
from app.repositories.opportunity_repository import OpportunityRepository


class OpportunityReviewService:
    """
    Service coordinating queue materialization and the operator review workflow.
    Provides deterministic transitions from DailyOpportunityQueue into persistent
    Opportunity and OpportunityOutcome entities and auditable operator review actions.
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

    def materialize_daily_queue(
        self,
        queue: DailyOpportunityQueue,
        selected_at: datetime | None = None,
    ) -> QueueMaterializationSummary:
        """
        Materialize all queued opportunities from DailyOpportunityQueue into persistent
        Opportunity records and initial OpportunityOutcome state.
        Preserves idempotency by checking existing document IDs.
        """
        now = selected_at or datetime.now(timezone.utc)
        materialized_items: list[MaterializedOpportunity] = []
        new_count = 0
        existing_count = 0

        for queued in queue.selected_opportunities:
            # 1. Check if Opportunity already exists for this source document
            existing_opps = self._opp_repo.get_by_source_document_id(queued.document_id)
            if existing_opps:
                existing_opp = existing_opps[0]
                existing_outcome = self._outcome_repo.get_outcome_by_opportunity_id(existing_opp.id)
                if existing_outcome is None:
                    # Initialize outcome if missing
                    snapshot = OutcomeDecisionSnapshot(
                        recommendation=queued.recommendation,
                        opportunity_score=queued.opportunity_score,
                        priority=queued.priority,
                        recommendation_confidence=queued.confidence,
                        captured_at=now,
                    )
                    existing_outcome = OpportunityOutcome(
                        opportunity_id=existing_opp.id,
                        source_document_id=existing_opp.source_document_id,
                        decision_snapshot=snapshot,
                        current_status=OutcomeLifecycleStatus.SELECTED,
                        selected_at=now,
                        supporting_evidence_ids=queued.supporting_evidence_ids,
                        notes=queued.selection_reason,
                    )
                    existing_outcome = self._outcome_repo.save_outcome(existing_outcome)

                materialized_items.append(
                    MaterializedOpportunity(
                        opportunity=existing_opp,
                        outcome=existing_outcome,
                        is_newly_materialized=False,
                    )
                )
                existing_count += 1
                continue

            # 2. Construct and persist new Opportunity
            opp = Opportunity(
                id=uuid4(),
                source_document_id=queued.document_id,
                status=PipelineStatus.QUEUED,
                recommendation=queued.recommendation,
                opportunity_score=queued.opportunity_score,
                priority=queued.priority,
                recommendation_confidence=queued.confidence,
                evaluated_at=now,
                selected_at=now,
                queue_position=queued.ranking_position,
                created_at=now,
                updated_at=now,
            )
            saved_opp = self._opp_repo.save(opp)

            # 3. Construct and persist initial OutcomeDecisionSnapshot & OpportunityOutcome
            snapshot = OutcomeDecisionSnapshot(
                recommendation=queued.recommendation,
                opportunity_score=queued.opportunity_score,
                priority=queued.priority,
                recommendation_confidence=queued.confidence,
                captured_at=now,
            )
            outcome = OpportunityOutcome(
                opportunity_id=saved_opp.id,
                source_document_id=saved_opp.source_document_id,
                decision_snapshot=snapshot,
                current_status=OutcomeLifecycleStatus.SELECTED,
                selected_at=now,
                supporting_evidence_ids=queued.supporting_evidence_ids,
                notes=queued.selection_reason,
                created_at=now,
                updated_at=now,
            )
            saved_outcome = self._outcome_repo.save_outcome(outcome)

            # 4. Record initial OutcomeEvent
            event = OutcomeEvent(
                opportunity_id=saved_opp.id,
                source_document_id=saved_opp.source_document_id,
                outcome_id=saved_outcome.id,
                event_type=OutcomeEventType.SELECTED,
                occurred_at=now,
                reason=queued.selection_reason,
                metadata={
                    "queue_position": queued.ranking_position,
                    "adaptive_score": queued.adaptive_score,
                    "historical_adjustment": queued.historical_adjustment,
                    "selection_reason": queued.selection_reason,
                },
            )
            self._outcome_repo.record_event(event)

            materialized_items.append(
                MaterializedOpportunity(
                    opportunity=saved_opp,
                    outcome=saved_outcome,
                    is_newly_materialized=True,
                )
            )
            new_count += 1

        return QueueMaterializationSummary(
            queue_total=len(queue.selected_opportunities),
            materialized_count=new_count,
            existing_count=existing_count,
            items=tuple(materialized_items),
            materialized_at=now,
        )

    def review_opportunity(self, decision: ReviewDecision) -> ReviewResult:
        """
        Execute an operator review decision (APPROVE, REJECT, HOLD) on an opportunity.
        Enforces state validation, coordinates PipelineStatus and OutcomeLifecycleStatus,
        and logs an append-only OutcomeEvent audit record.
        """
        opportunity_id = decision.opportunity_id

        # 1. Fetch Opportunity
        opp = self._opp_repo.get_by_id(opportunity_id)
        if opp is None:
            raise ValueError(f"Opportunity '{opportunity_id}' not found.")

        # 2. Fetch Outcome
        outcome = self._outcome_repo.get_outcome_by_opportunity_id(opportunity_id)
        if outcome is None:
            raise ValueError(f"Outcome record for opportunity '{opportunity_id}' not found.")

        # 3. Validate current state for reviewability
        terminal_pipe_statuses = {
            PipelineStatus.APPLIED,
            PipelineStatus.REJECTED,
            PipelineStatus.WITHDRAWN,
            PipelineStatus.COMPLETED,
        }
        if opp.status in terminal_pipe_statuses:
            raise ValueError(
                f"Cannot review opportunity '{opportunity_id}' with pipeline status '{opp.status.value}'. Opportunity is finalized or already dispatched."
            )

        terminal_outcome_statuses = {
            OutcomeLifecycleStatus.APPLIED,
            OutcomeLifecycleStatus.RESPONSE_RECEIVED,
            OutcomeLifecycleStatus.INTERVIEW,
            OutcomeLifecycleStatus.OFFER,
            OutcomeLifecycleStatus.WON,
            OutcomeLifecycleStatus.REJECTED,
            OutcomeLifecycleStatus.WITHDRAWN,
            OutcomeLifecycleStatus.NO_RESPONSE,
            OutcomeLifecycleStatus.EXPIRED,
        }
        if outcome.current_status in terminal_outcome_statuses:
            raise ValueError(
                f"Cannot review opportunity '{opportunity_id}' with outcome status '{outcome.current_status.value}'. Outcome is in a terminal or post-application state."
            )

        prev_pipe_status = opp.status
        prev_outcome_status = outcome.current_status

        # 4. Determine target statuses based on review verdict
        if decision.verdict == ReviewVerdict.APPROVE:
            target_pipe_status = PipelineStatus.REVIEWED
            target_outcome_status = OutcomeLifecycleStatus.REVIEWED
            event_type = OutcomeEventType.REVIEWED
            default_reason = "Operator approved opportunity for application."

        elif decision.verdict == ReviewVerdict.REJECT:
            target_pipe_status = PipelineStatus.REJECTED
            target_outcome_status = OutcomeLifecycleStatus.REJECTED
            event_type = OutcomeEventType.REJECTED
            default_reason = "Operator rejected opportunity."

        elif decision.verdict == ReviewVerdict.HOLD:
            # Hold retains opportunity in queue while advancing outcome lifecycle to REVIEWED with hold metadata
            target_pipe_status = PipelineStatus.QUEUED
            target_outcome_status = OutcomeLifecycleStatus.REVIEWED
            event_type = OutcomeEventType.REVIEWED
            default_reason = "Operator placed opportunity on hold."

        else:
            raise ValueError(f"Unsupported review verdict: {decision.verdict}")

        # 5. Transition and update Outcome
        if target_outcome_status != outcome.current_status:
            if not outcome.can_transition_to(target_outcome_status):
                raise ValueError(
                    f"Invalid outcome lifecycle transition from '{outcome.current_status.value}' to '{target_outcome_status.value}'"
                )
            updated_outcome = outcome.transition_to(
                target_status=target_outcome_status,
                occurred_at=decision.reviewed_at,
                notes=decision.notes,
            )
            updated_outcome = self._outcome_repo.update_outcome(updated_outcome)
        else:
            if decision.notes:
                notes_outcome = OpportunityOutcome(
                    id=outcome.id,
                    opportunity_id=outcome.opportunity_id,
                    source_document_id=outcome.source_document_id,
                    decision_snapshot=outcome.decision_snapshot,
                    current_status=outcome.current_status,
                    selected_at=outcome.selected_at,
                    applied_at=outcome.applied_at,
                    first_response_at=outcome.first_response_at,
                    closed_at=outcome.closed_at,
                    response_time_hours=outcome.response_time_hours,
                    earned_compensation=outcome.earned_compensation,
                    supporting_evidence_ids=outcome.supporting_evidence_ids,
                    notes=decision.notes,
                    created_at=outcome.created_at,
                    updated_at=decision.reviewed_at,
                )
                updated_outcome = self._outcome_repo.update_outcome(notes_outcome)
            else:
                updated_outcome = outcome

        # 6. Transition and update Opportunity
        if target_pipe_status != opp.status:
            updated_opp = self._opp_repo.update_pipeline_status(opportunity_id, target_pipe_status)
            if updated_opp is None:
                raise ValueError(f"Failed to update pipeline status for opportunity '{opportunity_id}'")
        else:
            updated_opp = opp

        # 7. Record append-only OutcomeEvent audit record
        reason_text = decision.reason or default_reason
        event = OutcomeEvent(
            opportunity_id=opportunity_id,
            source_document_id=opp.source_document_id,
            outcome_id=updated_outcome.id,
            event_type=event_type,
            occurred_at=decision.reviewed_at,
            reason=reason_text,
            metadata={
                "decision": decision.verdict.value,
                "reviewer": decision.reviewer,
                "notes": decision.notes,
                "previous_pipeline_status": prev_pipe_status.value,
                "resulting_pipeline_status": target_pipe_status.value,
                "previous_outcome_status": prev_outcome_status.value,
                "resulting_outcome_status": updated_outcome.current_status.value,
            },
        )
        self._outcome_repo.record_event(event)

        return ReviewResult(
            opportunity=updated_opp,
            outcome=updated_outcome,
            event=event,
            decision=decision,
            previous_pipeline_status=prev_pipe_status,
            resulting_pipeline_status=target_pipe_status,
            previous_outcome_status=prev_outcome_status.value,
            resulting_outcome_status=updated_outcome.current_status.value,
        )
