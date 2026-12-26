from __future__ import annotations

import copy
from datetime import datetime, timezone
from uuid import UUID, uuid4
import pytest

from app.domain.opportunity import Opportunity, PipelineStatus
from app.domain.opportunity_recommendation import Recommendation
from app.domain.opportunity_score import PriorityTier
from app.services.rolling_queue_service import (
    MAX_QUEUE_CAPACITY,
    MIN_ELIGIBLE_SCORE,
    RollingQueueResult,
    RollingQueueService,
)


def _make_opp(
    opp_id: UUID | None = None,
    doc_id: UUID | None = None,
    score: float = 80.0,
    recommendation: Recommendation = Recommendation.REVIEW,
    priority: PriorityTier = PriorityTier.HIGH,
    status: PipelineStatus = PipelineStatus.EVALUATED,
    confidence: float = 1.0,
    queue_position: int | None = None,
) -> Opportunity:
    return Opportunity(
        id=opp_id or uuid4(),
        source_document_id=doc_id or uuid4(),
        opportunity_score=score,
        recommendation=recommendation,
        priority=priority,
        status=status,
        recommendation_confidence=confidence,
        queue_position=queue_position,
        evaluated_at=datetime.now(timezone.utc),
    )


def test_empty_input_returns_empty_queue() -> None:
    service = RollingQueueService()
    result = service.calculate_rolling_queue([])

    assert isinstance(result, RollingQueueResult)
    assert len(result.selected_opportunities) == 0
    assert len(result.displaced_opportunities) == 0
    assert result.total_considered == 0
    assert result.total_eligible == 0
    assert result.total_ineligible == 0


def test_fewer_than_25_opportunities_all_selected() -> None:
    service = RollingQueueService()
    opportunities = [_make_opp(score=70.0 + i) for i in range(10)]

    result = service.calculate_rolling_queue(opportunities)

    assert len(result.selected_opportunities) == 10
    assert len(result.displaced_opportunities) == 0
    assert result.total_considered == 10
    assert result.total_eligible == 10
    assert result.total_ineligible == 0

    for idx, opp in enumerate(result.selected_opportunities, start=1):
        assert opp.queue_position == idx
        assert opp.status == PipelineStatus.QUEUED


def test_exactly_25_opportunities_all_selected() -> None:
    service = RollingQueueService()
    opportunities = [_make_opp(score=65.0 + i) for i in range(25)]

    result = service.calculate_rolling_queue(opportunities)

    assert len(result.selected_opportunities) == 25
    assert len(result.displaced_opportunities) == 0
    assert result.total_considered == 25
    assert result.total_eligible == 25
    assert [opp.queue_position for opp in result.selected_opportunities] == list(range(1, 26))


def test_more_than_25_opportunities_displaces_lowest_scores() -> None:
    service = RollingQueueService()
    # 50 opportunities with scores 65.0 to 99.3 (bounded 65.0 to 100.0)
    opportunities = [_make_opp(score=65.0 + (i * 0.7)) for i in range(50)]

    result = service.calculate_rolling_queue(opportunities)

    assert len(result.selected_opportunities) == 25
    assert len(result.displaced_opportunities) == 25
    assert result.total_considered == 50
    assert result.total_eligible == 50

    # Highest scores are selected in queue
    selected_scores = [opp.opportunity_score for opp in result.selected_opportunities]
    displaced_scores = [opp.opportunity_score for opp in result.displaced_opportunities]

    assert min(selected_scores) >= max(displaced_scores)
    for opp in result.displaced_opportunities:
        assert opp.status == PipelineStatus.EVALUATED
        assert opp.queue_position is None


def test_ranking_hierarchy_recommendation_priority_score() -> None:
    service = RollingQueueService()

    # 1. APPLY with score 70 should rank higher than REVIEW with score 90
    opp_apply = _make_opp(score=70.0, recommendation=Recommendation.APPLY)
    opp_review = _make_opp(score=90.0, recommendation=Recommendation.REVIEW)

    result = service.calculate_rolling_queue([opp_review, opp_apply])
    assert result.selected_opportunities[0].id == opp_apply.id
    assert result.selected_opportunities[1].id == opp_review.id


def test_deterministic_tie_breaking_reproducible() -> None:
    service = RollingQueueService()

    fixed_id_1 = UUID("11111111-1111-1111-1111-111111111111")
    fixed_id_2 = UUID("22222222-2222-2222-2222-222222222222")

    opp_1 = _make_opp(opp_id=fixed_id_1, score=85.0)
    opp_2 = _make_opp(opp_id=fixed_id_2, score=85.0)

    # Regardless of input ordering, UUID '1111...' comes before '2222...'
    res_a = service.calculate_rolling_queue([opp_2, opp_1])
    res_b = service.calculate_rolling_queue([opp_1, opp_2])

    assert res_a.selected_opportunities[0].id == fixed_id_1
    assert res_a.selected_opportunities[1].id == fixed_id_2
    assert res_b.selected_opportunities[0].id == fixed_id_1
    assert res_b.selected_opportunities[1].id == fixed_id_2


def test_contiguous_queue_positions_starting_at_one() -> None:
    service = RollingQueueService()
    opportunities = [_make_opp(score=65.0 + i) for i in range(15)]

    result = service.calculate_rolling_queue(opportunities)
    positions = [opp.queue_position for opp in result.selected_opportunities]
    assert positions == list(range(1, 16))


def test_input_collection_immutability() -> None:
    service = RollingQueueService()
    orig_opp = _make_opp(score=75.0, status=PipelineStatus.EVALUATED, queue_position=None)
    opp_list = [orig_opp]

    result = service.calculate_rolling_queue(opp_list)

    # Input object and list unchanged
    assert orig_opp.queue_position is None
    assert orig_opp.status == PipelineStatus.EVALUATED
    assert len(opp_list) == 1
    # Output is a newly replaced copy
    assert result.selected_opportunities[0].queue_position == 1
    assert result.selected_opportunities[0].status == PipelineStatus.QUEUED


def test_ineligible_terminal_and_disqualified_statuses_excluded() -> None:
    service = RollingQueueService()

    opp_valid = _make_opp(score=80.0, status=PipelineStatus.EVALUATED)
    opp_reviewed = _make_opp(score=99.0, status=PipelineStatus.REVIEWED)
    opp_applied = _make_opp(score=98.0, status=PipelineStatus.APPLIED)
    opp_rejected = _make_opp(score=97.0, status=PipelineStatus.REJECTED)
    opp_withdrawn = _make_opp(score=96.0, status=PipelineStatus.WITHDRAWN)
    opp_completed = _make_opp(score=95.0, status=PipelineStatus.COMPLETED)
    opp_skip = _make_opp(score=90.0, recommendation=Recommendation.SKIP)
    opp_disqualified = _make_opp(score=85.0, priority=PriorityTier.DISQUALIFIED)
    opp_low_score = _make_opp(score=40.0)  # Below MIN_ELIGIBLE_SCORE 65.0

    all_opps = [
        opp_valid,
        opp_reviewed,
        opp_applied,
        opp_rejected,
        opp_withdrawn,
        opp_completed,
        opp_skip,
        opp_disqualified,
        opp_low_score,
    ]

    result = service.calculate_rolling_queue(all_opps)

    assert result.total_considered == 9
    assert result.total_eligible == 1
    assert result.total_ineligible == 8
    assert len(result.selected_opportunities) == 1
    assert result.selected_opportunities[0].id == opp_valid.id


def test_boundary_conditions_24_25_26_items() -> None:
    service = RollingQueueService()

    # 24 items
    res_24 = service.calculate_rolling_queue([_make_opp(score=65.0 + (i * 0.5)) for i in range(24)])
    assert len(res_24.selected_opportunities) == 24
    assert len(res_24.displaced_opportunities) == 0

    # 25 items
    res_25 = service.calculate_rolling_queue([_make_opp(score=65.0 + (i * 0.5)) for i in range(25)])
    assert len(res_25.selected_opportunities) == 25
    assert len(res_25.displaced_opportunities) == 0

    # 26 items
    res_26 = service.calculate_rolling_queue([_make_opp(score=65.0 + (i * 0.5)) for i in range(26)])
    assert len(res_26.selected_opportunities) == 25
    assert len(res_26.displaced_opportunities) == 1


def test_duplicate_opportunity_id_deduplication() -> None:
    service = RollingQueueService()
    shared_id = uuid4()

    opp_low = _make_opp(opp_id=shared_id, score=65.0)
    opp_high = _make_opp(opp_id=shared_id, score=85.0)

    result = service.calculate_rolling_queue([opp_low, opp_high])

    # Should retain the higher-scoring instance and output exactly 1 item
    assert result.total_considered == 2
    assert result.total_eligible == 1
    assert len(result.selected_opportunities) == 1
    assert result.selected_opportunities[0].opportunity_score == 85.0
