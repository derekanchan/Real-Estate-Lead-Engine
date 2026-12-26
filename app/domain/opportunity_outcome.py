from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any
from uuid import UUID, uuid4

from app.domain.application_scope import LocationType, WorkArrangement
from app.domain.opportunity_recommendation import Recommendation
from app.domain.opportunity_score import PriorityTier
from app.domain.raw_document import SourceType


class OutcomeLifecycleStatus(Enum):
    """Lifecycle stages representing what happened to an opportunity over time."""

    DISCOVERED = "discovered"
    SELECTED = "selected"
    REVIEWED = "reviewed"
    APPLIED = "applied"
    RESPONSE_RECEIVED = "response_received"
    INTERVIEW = "interview"
    OFFER = "offer"
    WON = "won"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"
    NO_RESPONSE = "no_response"
    EXPIRED = "expired"


class OutcomeEventType(Enum):
    """Event types for append-only opportunity lifecycle tracking."""

    DISCOVERED = "discovered"
    SELECTED = "selected"
    REVIEWED = "reviewed"
    APPLIED = "applied"
    RESPONSE_RECEIVED = "response_received"
    INTERVIEW = "interview"
    OFFER = "offer"
    WON = "won"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"
    NO_RESPONSE = "no_response"
    EXPIRED = "expired"
    NOTE_ADDED = "note_added"


# Allowed state transitions for outcome lifecycle
VALID_LIFECYCLE_TRANSITIONS: dict[OutcomeLifecycleStatus, set[OutcomeLifecycleStatus]] = {
    OutcomeLifecycleStatus.DISCOVERED: {
        OutcomeLifecycleStatus.DISCOVERED,
        OutcomeLifecycleStatus.SELECTED,
        OutcomeLifecycleStatus.REVIEWED,
        OutcomeLifecycleStatus.REJECTED,
        OutcomeLifecycleStatus.WITHDRAWN,
        OutcomeLifecycleStatus.EXPIRED,
    },
    OutcomeLifecycleStatus.SELECTED: {
        OutcomeLifecycleStatus.SELECTED,
        OutcomeLifecycleStatus.REVIEWED,
        OutcomeLifecycleStatus.APPLIED,
        OutcomeLifecycleStatus.WITHDRAWN,
        OutcomeLifecycleStatus.REJECTED,
        OutcomeLifecycleStatus.EXPIRED,
    },
    OutcomeLifecycleStatus.REVIEWED: {
        OutcomeLifecycleStatus.REVIEWED,
        OutcomeLifecycleStatus.APPLIED,
        OutcomeLifecycleStatus.WITHDRAWN,
        OutcomeLifecycleStatus.REJECTED,
        OutcomeLifecycleStatus.EXPIRED,
    },
    OutcomeLifecycleStatus.APPLIED: {
        OutcomeLifecycleStatus.APPLIED,
        OutcomeLifecycleStatus.RESPONSE_RECEIVED,
        OutcomeLifecycleStatus.INTERVIEW,
        OutcomeLifecycleStatus.OFFER,
        OutcomeLifecycleStatus.WON,
        OutcomeLifecycleStatus.REJECTED,
        OutcomeLifecycleStatus.WITHDRAWN,
        OutcomeLifecycleStatus.NO_RESPONSE,
        OutcomeLifecycleStatus.EXPIRED,
    },
    OutcomeLifecycleStatus.RESPONSE_RECEIVED: {
        OutcomeLifecycleStatus.RESPONSE_RECEIVED,
        OutcomeLifecycleStatus.INTERVIEW,
        OutcomeLifecycleStatus.OFFER,
        OutcomeLifecycleStatus.WON,
        OutcomeLifecycleStatus.REJECTED,
        OutcomeLifecycleStatus.WITHDRAWN,
        OutcomeLifecycleStatus.NO_RESPONSE,
    },
    OutcomeLifecycleStatus.INTERVIEW: {
        OutcomeLifecycleStatus.INTERVIEW,
        OutcomeLifecycleStatus.OFFER,
        OutcomeLifecycleStatus.WON,
        OutcomeLifecycleStatus.REJECTED,
        OutcomeLifecycleStatus.WITHDRAWN,
    },
    OutcomeLifecycleStatus.OFFER: {
        OutcomeLifecycleStatus.OFFER,
        OutcomeLifecycleStatus.WON,
        OutcomeLifecycleStatus.REJECTED,
        OutcomeLifecycleStatus.WITHDRAWN,
    },
    OutcomeLifecycleStatus.WON: {OutcomeLifecycleStatus.WON},
    OutcomeLifecycleStatus.REJECTED: {OutcomeLifecycleStatus.REJECTED},
    OutcomeLifecycleStatus.WITHDRAWN: {OutcomeLifecycleStatus.WITHDRAWN},
    OutcomeLifecycleStatus.NO_RESPONSE: {OutcomeLifecycleStatus.NO_RESPONSE},
    OutcomeLifecycleStatus.EXPIRED: {OutcomeLifecycleStatus.EXPIRED},
}


@dataclass(frozen=True, slots=True)
class OutcomeDecisionSnapshot:
    """
    Immutable decision snapshot captured at selection/evaluation time.
    Preserves what the system knew and decided so subsequent ApplicationScope changes
    do not retroactively rewrite historical decisions.
    """

    recommendation: Recommendation
    opportunity_score: float
    priority: PriorityTier
    work_arrangement: WorkArrangement | None = None
    location_type: LocationType | None = None
    compensation_type: str | None = None
    expected_compensation: float | None = None
    source: SourceType | str | None = None
    skill_matches: tuple[str, ...] = ()
    scope_version: str | None = None
    recommendation_confidence: float = 1.0
    captured_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def __post_init__(self) -> None:
        if not (0.0 <= self.opportunity_score <= 100.0):
            raise ValueError(
                f"opportunity_score must be between 0.0 and 100.0: {self.opportunity_score}"
            )
        if not (0.0 <= self.recommendation_confidence <= 1.0):
            raise ValueError(
                f"recommendation_confidence must be between 0.0 and 1.0: {self.recommendation_confidence}"
            )
        if self.expected_compensation is not None and self.expected_compensation < 0.0:
            raise ValueError(
                f"expected_compensation cannot be negative: {self.expected_compensation}"
            )


@dataclass(frozen=True, slots=True)
class OpportunityOutcome:
    """
    Immutable domain entity representing an opportunity's historical lifecycle and performance outcome.
    Connects opportunity/document identity with its historical snapshot and outcome milestones.
    """

    opportunity_id: UUID
    source_document_id: UUID
    decision_snapshot: OutcomeDecisionSnapshot
    current_status: OutcomeLifecycleStatus = OutcomeLifecycleStatus.SELECTED
    id: UUID = field(default_factory=uuid4)
    selected_at: datetime | None = None
    applied_at: datetime | None = None
    first_response_at: datetime | None = None
    closed_at: datetime | None = None
    response_time_hours: float | None = None
    earned_compensation: float | None = None
    supporting_evidence_ids: tuple[UUID, ...] = ()
    notes: str | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def __post_init__(self) -> None:
        if self.earned_compensation is not None and self.earned_compensation < 0.0:
            raise ValueError(
                f"earned_compensation cannot be negative: {self.earned_compensation}"
            )
        if self.response_time_hours is not None and self.response_time_hours < 0.0:
            raise ValueError(
                f"response_time_hours cannot be negative: {self.response_time_hours}"
            )

    def can_transition_to(self, target_status: OutcomeLifecycleStatus) -> bool:
        """Check if transitioning from the current status to target_status is valid."""
        allowed = VALID_LIFECYCLE_TRANSITIONS.get(self.current_status, set())
        return target_status in allowed

    def transition_to(
        self,
        target_status: OutcomeLifecycleStatus,
        occurred_at: datetime | None = None,
        notes: str | None = None,
        earned_compensation: float | None = None,
    ) -> OpportunityOutcome:
        """
        Produce a new immutable OpportunityOutcome with updated lifecycle status and timing metrics.
        Raises ValueError if transition is invalid.
        """
        if not self.can_transition_to(target_status):
            raise ValueError(
                f"Invalid lifecycle transition from '{self.current_status.value}' to '{target_status.value}'"
            )

        now = occurred_at or datetime.now(timezone.utc)
        applied_time = self.applied_at
        first_resp_time = self.first_response_at
        closed_time = self.closed_at
        resp_hours = self.response_time_hours
        earned = earned_compensation if earned_compensation is not None else self.earned_compensation

        if target_status == OutcomeLifecycleStatus.APPLIED and applied_time is None:
            applied_time = now

        if target_status in {
            OutcomeLifecycleStatus.RESPONSE_RECEIVED,
            OutcomeLifecycleStatus.INTERVIEW,
            OutcomeLifecycleStatus.OFFER,
        } and first_resp_time is None:
            first_resp_time = now
            if applied_time is not None and resp_hours is None:
                duration = (now - applied_time).total_seconds() / 3600.0
                resp_hours = max(0.0, duration)

        if target_status in {
            OutcomeLifecycleStatus.WON,
            OutcomeLifecycleStatus.REJECTED,
            OutcomeLifecycleStatus.WITHDRAWN,
            OutcomeLifecycleStatus.NO_RESPONSE,
            OutcomeLifecycleStatus.EXPIRED,
        } and closed_time is None:
            closed_time = now

        return OpportunityOutcome(
            id=self.id,
            opportunity_id=self.opportunity_id,
            source_document_id=self.source_document_id,
            decision_snapshot=self.decision_snapshot,
            current_status=target_status,
            selected_at=self.selected_at,
            applied_at=applied_time,
            first_response_at=first_resp_time,
            closed_at=closed_time,
            response_time_hours=resp_hours,
            earned_compensation=earned,
            supporting_evidence_ids=self.supporting_evidence_ids,
            notes=notes if notes is not None else self.notes,
            created_at=self.created_at,
            updated_at=now,
        )


@dataclass(frozen=True, slots=True)
class OutcomeEvent:
    """
    Immutable event in the audit trail of an opportunity lifecycle.
    """

    opportunity_id: UUID
    source_document_id: UUID
    event_type: OutcomeEventType
    outcome_id: UUID | None = None
    id: UUID = field(default_factory=uuid4)
    occurred_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    reason: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.event_type, OutcomeEventType):
            raise ValueError(f"event_type must be an OutcomeEventType: {self.event_type}")
