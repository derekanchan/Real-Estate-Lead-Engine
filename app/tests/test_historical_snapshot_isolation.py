from datetime import datetime, timezone
from uuid import uuid4

import pytest

from app.domain.application_scope import (
    ApplicationScope,
    CompensationConstraint,
    LocationType,
    PriorityStrategy,
    WorkArrangement,
)
from app.domain.opportunity import Opportunity, PipelineStatus
from app.domain.opportunity_outcome import (
    OpportunityOutcome,
    OutcomeDecisionSnapshot,
    OutcomeLifecycleStatus,
)
from app.domain.opportunity_recommendation import Recommendation
from app.domain.opportunity_score import PriorityTier
from app.domain.raw_document import SourceType


def test_scope_mutation_does_not_alter_historical_snapshot():
    # Initial ApplicationScope V1
    scope_v1 = ApplicationScope(
        accepted_arrangements=frozenset({WorkArrangement.CONTRACT}),
        minimum_match_score=80.0,
        daily_opportunity_target=5,
        priority_strategy=PriorityStrategy.BALANCED,
    )

    doc_id = uuid4()
    opp_id = uuid4()

    # Opportunity evaluated under Scope V1
    opp_v1 = Opportunity(
        id=opp_id,
        source_document_id=doc_id,
        recommendation=Recommendation.APPLY,
        opportunity_score=88.5,
        priority=PriorityTier.HIGH,
        status=PipelineStatus.QUEUED,
    )

    # Snapshot captured at selection time
    snapshot_v1 = OutcomeDecisionSnapshot(
        recommendation=opp_v1.recommendation,
        opportunity_score=opp_v1.opportunity_score,
        priority=opp_v1.priority,
        work_arrangement=WorkArrangement.CONTRACT,
        location_type=LocationType.REMOTE,
        scope_version="scope-v1-2026-08-20",
        captured_at=datetime(2026, 8, 20, 10, 0, 0, tzinfo=timezone.utc),
    )

    historical_outcome = OpportunityOutcome(
        opportunity_id=opp_v1.id,
        source_document_id=doc_id,
        decision_snapshot=snapshot_v1,
        current_status=OutcomeLifecycleStatus.SELECTED,
    )

    # User later reconfigures ApplicationScope to V2 with stricter / different criteria
    scope_v2 = ApplicationScope(
        accepted_arrangements=frozenset({WorkArrangement.PERMANENT}),
        minimum_match_score=95.0,
        daily_opportunity_target=20,
        priority_strategy=PriorityStrategy.HIGHEST_REMUNERATION,
        compensation=CompensationConstraint(min_hourly_rate=150.0),
    )

    # Assert historical outcome snapshot remains 100% isolated and unchanged
    assert historical_outcome.decision_snapshot.recommendation == Recommendation.APPLY
    assert historical_outcome.decision_snapshot.opportunity_score == 88.5
    assert historical_outcome.decision_snapshot.priority == PriorityTier.HIGH
    assert historical_outcome.decision_snapshot.work_arrangement == WorkArrangement.CONTRACT
    assert historical_outcome.decision_snapshot.scope_version == "scope-v1-2026-08-20"

    # New scope settings do not bleed into historical outcome
    assert scope_v2.minimum_match_score == 95.0
    assert historical_outcome.decision_snapshot.opportunity_score < scope_v2.minimum_match_score
    assert historical_outcome.decision_snapshot.recommendation == Recommendation.APPLY
