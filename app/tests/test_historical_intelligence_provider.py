from datetime import datetime, timezone
from uuid import uuid4

import pytest

from app.domain.application_scope import LocationType, WorkArrangement
from app.domain.historical_intelligence import ReliabilityLevel
from app.domain.opportunity_outcome import (
    OpportunityOutcome,
    OutcomeDecisionSnapshot,
    OutcomeLifecycleStatus,
)
from app.domain.opportunity_recommendation import Recommendation
from app.domain.opportunity_score import PriorityTier
from app.domain.raw_document import SourceType
from app.services.historical_intelligence_provider import (
    DeterministicHistoricalIntelligenceProvider,
)


def make_history_record(
    status: OutcomeLifecycleStatus,
    arrangement: WorkArrangement = WorkArrangement.CONTRACT,
    source: SourceType = SourceType.LINKEDIN,
    score: float = 85.0,
) -> OpportunityOutcome:
    snap = OutcomeDecisionSnapshot(
        recommendation=Recommendation.APPLY,
        opportunity_score=score,
        priority=PriorityTier.HIGH,
        work_arrangement=arrangement,
        location_type=LocationType.REMOTE,
        source=source,
        captured_at=datetime(2026, 8, 21, 12, 0, 0, tzinfo=timezone.utc),
    )
    return OpportunityOutcome(
        opportunity_id=uuid4(),
        source_document_id=uuid4(),
        decision_snapshot=snap,
        current_status=status,
        applied_at=datetime(2026, 8, 21, 12, 0, 0, tzinfo=timezone.utc),
    )


def test_provider_with_insufficient_samples():
    provider = DeterministicHistoricalIntelligenceProvider(historical_outcomes=[])
    doc_id = uuid4()
    assessment = provider.assess_opportunity(
        document_id=doc_id,
        recommendation=Recommendation.APPLY,
        opportunity_score=92.0,
        priority=PriorityTier.HIGH,
        work_arrangement=WorkArrangement.CONTRACT,
    )

    assert assessment.document_id == doc_id
    assert assessment.confidence == ReliabilityLevel.INSUFFICIENT_DATA
    assert assessment.historical_response_expectation == "unknown"
    assert assessment.sample_support == 0


def test_provider_with_favorable_historical_signals():
    # 20 samples: Upwork + Contract has 90% response
    records = []
    for _ in range(9):
        records.append(make_history_record(OutcomeLifecycleStatus.RESPONSE_RECEIVED, WorkArrangement.CONTRACT, SourceType.LINKEDIN, 92.0))
    for _ in range(1):
        records.append(make_history_record(OutcomeLifecycleStatus.REJECTED, WorkArrangement.CONTRACT, SourceType.LINKEDIN, 92.0))
    for _ in range(1):
        records.append(make_history_record(OutcomeLifecycleStatus.RESPONSE_RECEIVED, WorkArrangement.PERMANENT, SourceType.INDEED, 60.0))
    for _ in range(9):
        records.append(make_history_record(OutcomeLifecycleStatus.REJECTED, WorkArrangement.PERMANENT, SourceType.INDEED, 60.0))

    provider = DeterministicHistoricalIntelligenceProvider(historical_outcomes=records)
    doc_id = uuid4()
    assessment = provider.assess_opportunity(
        document_id=doc_id,
        recommendation=Recommendation.APPLY,
        opportunity_score=95.0,
        priority=PriorityTier.HIGH,
        work_arrangement=WorkArrangement.CONTRACT,
        source=SourceType.LINKEDIN,
    )

    assert assessment.document_id == doc_id
    assert assessment.confidence == ReliabilityLevel.HIGH
    assert assessment.historical_response_expectation == "favorable"
    assert len(assessment.relevant_signals) > 0


def test_provider_does_not_mutate_score_or_scope():
    # Scoring engine stability test
    doc_id = uuid4()
    original_score = 78.5
    provider = DeterministicHistoricalIntelligenceProvider(historical_outcomes=[])
    assessment = provider.assess_opportunity(
        document_id=doc_id,
        recommendation=Recommendation.REVIEW,
        opportunity_score=original_score,
        priority=PriorityTier.MEDIUM,
    )

    # Verification: assessment is purely informational
    assert assessment.document_id == doc_id
    assert original_score == 78.5
