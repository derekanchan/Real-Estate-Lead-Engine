from dataclasses import FrozenInstanceError
from uuid import uuid4

import pytest

from app.domain.adaptive_intelligence import (
    AdaptiveOpportunityAssessment,
    AdaptiveRankingResult,
    AdaptiveRankingSignal,
    AdaptiveSignalType,
)
from app.domain.historical_intelligence import ReliabilityLevel


def test_adaptive_ranking_signal_creation_and_immutability():
    signal = AdaptiveRankingSignal(
        dimension="work_arrangement",
        key="contract",
        signal_type=AdaptiveSignalType.POSITIVE,
        raw_adjustment=2.0,
        weighted_adjustment=1.5,
        reliability=ReliabilityLevel.MEDIUM,
        sample_size=15,
        explanation="Contract roles convert at 35%",
    )
    assert signal.dimension == "work_arrangement"
    assert signal.weighted_adjustment == 1.5

    with pytest.raises((FrozenInstanceError, AttributeError)):
        signal.raw_adjustment = 3.0  # type: ignore


def test_adaptive_opportunity_assessment_validation():
    doc_id = uuid4()

    # Valid assessment
    assessment = AdaptiveOpportunityAssessment(
        document_id=doc_id,
        base_score=80.0,
        historical_adjustment=2.0,
        adaptive_score=82.0,
        reliability=ReliabilityLevel.HIGH,
    )
    assert assessment.adaptive_score == 82.0

    # Invalid base score
    with pytest.raises(ValueError, match="base_score must be between"):
        AdaptiveOpportunityAssessment(
            document_id=doc_id,
            base_score=105.0,
            historical_adjustment=0.0,
            adaptive_score=100.0,
            reliability=ReliabilityLevel.HIGH,
        )

    # Invalid adaptive score
    with pytest.raises(ValueError, match="adaptive_score must be between"):
        AdaptiveOpportunityAssessment(
            document_id=doc_id,
            base_score=80.0,
            historical_adjustment=2.0,
            adaptive_score=-5.0,
            reliability=ReliabilityLevel.HIGH,
        )

    # Invalid historical adjustment (beyond -6.0 to +6.0)
    with pytest.raises(ValueError, match="historical_adjustment must be bounded"):
        AdaptiveOpportunityAssessment(
            document_id=doc_id,
            base_score=80.0,
            historical_adjustment=10.0,
            adaptive_score=90.0,
            reliability=ReliabilityLevel.HIGH,
        )


def test_adaptive_opportunity_assessment_immutability():
    doc_id = uuid4()
    assessment = AdaptiveOpportunityAssessment(
        document_id=doc_id,
        base_score=75.0,
        historical_adjustment=-1.5,
        adaptive_score=73.5,
        reliability=ReliabilityLevel.LOW,
    )
    with pytest.raises((FrozenInstanceError, AttributeError)):
        assessment.adaptive_score = 80.0  # type: ignore


def test_adaptive_ranking_result_immutability():
    doc_id = uuid4()
    assessment = AdaptiveOpportunityAssessment(
        document_id=doc_id,
        base_score=85.0,
        historical_adjustment=0.0,
        adaptive_score=85.0,
        reliability=ReliabilityLevel.INSUFFICIENT_DATA,
    )
    result = AdaptiveRankingResult(
        assessments=(assessment,),
        total_evaluated=1,
        adjusted_count=0,
        unadjusted_count=1,
    )
    assert result.total_evaluated == 1
    with pytest.raises((FrozenInstanceError, AttributeError)):
        result.total_evaluated = 2  # type: ignore
