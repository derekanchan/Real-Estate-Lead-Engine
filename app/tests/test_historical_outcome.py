from dataclasses import FrozenInstanceError
from datetime import datetime, timezone
from uuid import uuid4

import pytest

from app.domain.application_scope import LocationType, WorkArrangement
from app.domain.opportunity_outcome import (
    OpportunityOutcome,
    OutcomeDecisionSnapshot,
    OutcomeEvent,
    OutcomeEventType,
    OutcomeLifecycleStatus,
)
from app.domain.opportunity_recommendation import Recommendation
from app.domain.opportunity_score import PriorityTier
from app.domain.raw_document import SourceType


def create_sample_snapshot(
    score: float = 88.0,
    recommendation: Recommendation = Recommendation.APPLY,
    priority: PriorityTier = PriorityTier.HIGH,
    arrangement: WorkArrangement = WorkArrangement.CONTRACT,
) -> OutcomeDecisionSnapshot:
    return OutcomeDecisionSnapshot(
        recommendation=recommendation,
        opportunity_score=score,
        priority=priority,
        work_arrangement=arrangement,
        location_type=LocationType.REMOTE,
        compensation_type="hourly",
        expected_compensation=100.0,
        source=SourceType.LINKEDIN,
        skill_matches=("python", "fastapi"),
        scope_version="v1.0",
        recommendation_confidence=0.95,
        captured_at=datetime(2026, 8, 21, 10, 0, 0, tzinfo=timezone.utc),
    )


def create_sample_outcome(
    opp_id=None,
    doc_id=None,
    status=OutcomeLifecycleStatus.SELECTED,
    snapshot=None,
) -> OpportunityOutcome:
    return OpportunityOutcome(
        opportunity_id=opp_id or uuid4(),
        source_document_id=doc_id or uuid4(),
        decision_snapshot=snapshot or create_sample_snapshot(),
        current_status=status,
        selected_at=datetime(2026, 8, 21, 10, 0, 0, tzinfo=timezone.utc),
    )


# --- Snapshot Domain Tests ---

def test_snapshot_immutability():
    snap = create_sample_snapshot()
    with pytest.raises(FrozenInstanceError):
        snap.opportunity_score = 50.0  # type: ignore


def test_snapshot_validation_score_range():
    with pytest.raises(ValueError, match="opportunity_score must be between 0.0 and 100.0"):
        OutcomeDecisionSnapshot(
            recommendation=Recommendation.APPLY,
            opportunity_score=105.0,
            priority=PriorityTier.HIGH,
        )


def test_snapshot_validation_confidence_range():
    with pytest.raises(ValueError, match="recommendation_confidence must be between 0.0 and 1.0"):
        OutcomeDecisionSnapshot(
            recommendation=Recommendation.APPLY,
            opportunity_score=85.0,
            priority=PriorityTier.HIGH,
            recommendation_confidence=-0.1,
        )


def test_snapshot_validation_compensation_negative():
    with pytest.raises(ValueError, match="expected_compensation cannot be negative"):
        OutcomeDecisionSnapshot(
            recommendation=Recommendation.APPLY,
            opportunity_score=85.0,
            priority=PriorityTier.HIGH,
            expected_compensation=-50.0,
        )


# --- OpportunityOutcome Domain Tests ---

def test_outcome_immutability():
    outcome = create_sample_outcome()
    with pytest.raises(FrozenInstanceError):
        outcome.current_status = OutcomeLifecycleStatus.APPLIED  # type: ignore


def test_outcome_validation_negative_compensation():
    with pytest.raises(ValueError, match="earned_compensation cannot be negative"):
        OpportunityOutcome(
            opportunity_id=uuid4(),
            source_document_id=uuid4(),
            decision_snapshot=create_sample_snapshot(),
            earned_compensation=-10.0,
        )


def test_outcome_validation_negative_response_time():
    with pytest.raises(ValueError, match="response_time_hours cannot be negative"):
        OpportunityOutcome(
            opportunity_id=uuid4(),
            source_document_id=uuid4(),
            decision_snapshot=create_sample_snapshot(),
            response_time_hours=-5.0,
        )


# --- Lifecycle Transitions ---

def test_valid_lifecycle_transitions():
    outcome = create_sample_outcome(status=OutcomeLifecycleStatus.SELECTED)
    assert outcome.can_transition_to(OutcomeLifecycleStatus.REVIEWED)
    assert outcome.can_transition_to(OutcomeLifecycleStatus.APPLIED)
    assert outcome.can_transition_to(OutcomeLifecycleStatus.WITHDRAWN)

    # Transition to APPLIED
    applied_time = datetime(2026, 8, 21, 11, 0, 0, tzinfo=timezone.utc)
    applied_outcome = outcome.transition_to(
        OutcomeLifecycleStatus.APPLIED,
        occurred_at=applied_time,
    )
    assert applied_outcome.current_status == OutcomeLifecycleStatus.APPLIED
    assert applied_outcome.applied_at == applied_time

    # Transition to RESPONSE_RECEIVED (automatically calculates response time)
    response_time = datetime(2026, 8, 21, 15, 0, 0, tzinfo=timezone.utc)
    resp_outcome = applied_outcome.transition_to(
        OutcomeLifecycleStatus.RESPONSE_RECEIVED,
        occurred_at=response_time,
    )
    assert resp_outcome.current_status == OutcomeLifecycleStatus.RESPONSE_RECEIVED
    assert resp_outcome.first_response_at == response_time
    assert resp_outcome.response_time_hours == 4.0

    # Transition to INTERVIEW -> OFFER -> WON
    int_outcome = resp_outcome.transition_to(OutcomeLifecycleStatus.INTERVIEW)
    offer_outcome = int_outcome.transition_to(OutcomeLifecycleStatus.OFFER)
    won_time = datetime(2026, 8, 22, 12, 0, 0, tzinfo=timezone.utc)
    won_outcome = offer_outcome.transition_to(
        OutcomeLifecycleStatus.WON,
        occurred_at=won_time,
        earned_compensation=5000.0,
    )
    assert won_outcome.current_status == OutcomeLifecycleStatus.WON
    assert won_outcome.closed_at == won_time
    assert won_outcome.earned_compensation == 5000.0


def test_invalid_lifecycle_transition_raises():
    won_outcome = create_sample_outcome(status=OutcomeLifecycleStatus.WON)
    assert not won_outcome.can_transition_to(OutcomeLifecycleStatus.APPLIED)
    with pytest.raises(ValueError, match="Invalid lifecycle transition from 'won' to 'applied'"):
        won_outcome.transition_to(OutcomeLifecycleStatus.APPLIED)

    rej_outcome = create_sample_outcome(status=OutcomeLifecycleStatus.REJECTED)
    with pytest.raises(ValueError, match="Invalid lifecycle transition from 'rejected' to 'interview'"):
        rej_outcome.transition_to(OutcomeLifecycleStatus.INTERVIEW)


# --- OutcomeEvent Domain Tests ---

def test_outcome_event_creation_and_immutability():
    opp_id = uuid4()
    doc_id = uuid4()
    event = OutcomeEvent(
        opportunity_id=opp_id,
        source_document_id=doc_id,
        event_type=OutcomeEventType.APPLIED,
        reason="Manual user application submitted",
        metadata={"channel": "portal"},
    )

    assert event.opportunity_id == opp_id
    assert event.event_type == OutcomeEventType.APPLIED
    assert event.reason == "Manual user application submitted"
    assert event.metadata["channel"] == "portal"

    with pytest.raises(FrozenInstanceError):
        event.reason = "Changed"  # type: ignore
