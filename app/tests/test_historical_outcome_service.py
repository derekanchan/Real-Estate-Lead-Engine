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
from app.services.historical_outcome_service import HistoricalOutcomeService


def make_outcome(
    status: OutcomeLifecycleStatus,
    score: float = 85.0,
    recommendation: Recommendation = Recommendation.APPLY,
    priority: PriorityTier = PriorityTier.HIGH,
    arrangement: WorkArrangement = WorkArrangement.CONTRACT,
    source: SourceType = SourceType.LINKEDIN,
    skills: tuple[str, ...] = ("python",),
    response_time_hours: float | None = None,
    earned_compensation: float | None = None,
) -> OpportunityOutcome:
    snap = OutcomeDecisionSnapshot(
        recommendation=recommendation,
        opportunity_score=score,
        priority=priority,
        work_arrangement=arrangement,
        location_type=LocationType.REMOTE,
        source=source,
        skill_matches=skills,
        captured_at=datetime(2026, 8, 21, 12, 0, 0, tzinfo=timezone.utc),
    )
    return OpportunityOutcome(
        opportunity_id=uuid4(),
        source_document_id=uuid4(),
        decision_snapshot=snap,
        current_status=status,
        applied_at=datetime(2026, 8, 21, 12, 0, 0, tzinfo=timezone.utc),
        response_time_hours=response_time_hours,
        earned_compensation=earned_compensation,
    )


def test_empty_outcomes_returns_zero_and_nones():
    service = HistoricalOutcomeService()
    metrics = service.calculate_metrics([])

    assert metrics.total_opportunities == 0
    assert metrics.applications_made == 0
    assert metrics.overall_response_rate is None
    assert metrics.overall_interview_rate is None
    assert metrics.overall_win_rate is None
    assert metrics.avg_response_time_hours is None


def test_calculate_conversion_rates():
    service = HistoricalOutcomeService()
    outcomes = [
        make_outcome(OutcomeLifecycleStatus.WON, response_time_hours=12.0, earned_compensation=3000.0),
        make_outcome(OutcomeLifecycleStatus.INTERVIEW, response_time_hours=24.0),
        make_outcome(OutcomeLifecycleStatus.RESPONSE_RECEIVED, response_time_hours=36.0),
        make_outcome(OutcomeLifecycleStatus.REJECTED),
        make_outcome(OutcomeLifecycleStatus.NO_RESPONSE),
    ]

    metrics = service.calculate_metrics(outcomes)
    assert metrics.total_opportunities == 5
    assert metrics.applications_made == 5
    assert metrics.responses_received == 3  # WON, INTERVIEW, RESPONSE_RECEIVED
    assert metrics.interviews_held == 2    # WON, INTERVIEW
    assert metrics.wins_secured == 1
    assert metrics.rejections_received == 1
    assert metrics.no_responses_recorded == 1

    assert metrics.overall_response_rate == 0.6  # 3/5
    assert metrics.overall_interview_rate == 0.4 # 2/5
    assert metrics.overall_win_rate == 0.2       # 1/5
    assert metrics.overall_rejection_rate == 0.2
    assert metrics.overall_no_response_rate == 0.2

    assert metrics.avg_response_time_hours == 24.0
    assert metrics.median_response_time_hours == 24.0
    assert metrics.total_earned_compensation == 3000.0


def test_dimension_performance_breakdown():
    service = HistoricalOutcomeService()
    outcomes = [
        # Contract outcomes
        make_outcome(OutcomeLifecycleStatus.WON, arrangement=WorkArrangement.CONTRACT, source=SourceType.LINKEDIN),
        make_outcome(OutcomeLifecycleStatus.RESPONSE_RECEIVED, arrangement=WorkArrangement.CONTRACT, source=SourceType.LINKEDIN),
        # Permanent outcome
        make_outcome(OutcomeLifecycleStatus.REJECTED, arrangement=WorkArrangement.PERMANENT, source=SourceType.INDEED),
    ]

    metrics = service.calculate_metrics(outcomes)
    assert len(metrics.arrangements) == 2
    contract_perf = next(p for p in metrics.arrangements if p.dimension_value == "contract")
    assert contract_perf.applications == 2
    assert contract_perf.response_rate == 1.0
    assert contract_perf.win_rate == 0.5

    perm_perf = next(p for p in metrics.arrangements if p.dimension_value == "permanent")
    assert perm_perf.applications == 1
    assert perm_perf.response_rate == 0.0


def test_score_band_performance():
    service = HistoricalOutcomeService()
    outcomes = [
        make_outcome(OutcomeLifecycleStatus.WON, score=95.0),
        make_outcome(OutcomeLifecycleStatus.REJECTED, score=85.0),
        make_outcome(OutcomeLifecycleStatus.NO_RESPONSE, score=65.0),
    ]

    metrics = service.calculate_metrics(outcomes)
    top_band = next(b for b in metrics.score_bands if b.band_name == "90-100")
    assert top_band.applications == 1
    assert top_band.win_rate == 1.0


def test_intelligence_report_insufficient_sample():
    service = HistoricalOutcomeService()
    outcomes = [make_outcome(OutcomeLifecycleStatus.WON) for _ in range(3)]

    report = service.generate_intelligence_report(outcomes)
    assert report.reliability == ReliabilityLevel.INSUFFICIENT_DATA
    assert len(report.signals) == 1
    assert report.signals[0].signal_type == "sample_size_insufficient"


def test_intelligence_report_with_sufficient_sample():
    service = HistoricalOutcomeService()
    # 10 contract with 80% response rate (8 responses, 2 rejections)
    # 10 permanent with 20% response rate (2 responses, 8 rejections)
    outcomes = []
    for _ in range(8):
        outcomes.append(make_outcome(OutcomeLifecycleStatus.RESPONSE_RECEIVED, arrangement=WorkArrangement.CONTRACT, source=SourceType.LINKEDIN))
    for _ in range(2):
        outcomes.append(make_outcome(OutcomeLifecycleStatus.REJECTED, arrangement=WorkArrangement.CONTRACT, source=SourceType.LINKEDIN))
    for _ in range(2):
        outcomes.append(make_outcome(OutcomeLifecycleStatus.RESPONSE_RECEIVED, arrangement=WorkArrangement.PERMANENT, source=SourceType.INDEED))
    for _ in range(8):
        outcomes.append(make_outcome(OutcomeLifecycleStatus.REJECTED, arrangement=WorkArrangement.PERMANENT, source=SourceType.INDEED))

    report = service.generate_intelligence_report(outcomes)
    assert report.reliability == ReliabilityLevel.HIGH  # 20 total applications
    assert report.metrics.overall_response_rate == 0.5   # 10 / 20

    # Check signal generation
    sig_types = [s.signal_type for s in report.signals]
    assert "high_performing_arrangement" in sig_types
    assert "underperforming_arrangement" in sig_types
