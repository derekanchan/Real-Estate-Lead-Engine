from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4
import pytest

from app.domain.opportunity import Opportunity, PipelineStatus
from app.domain.opportunity_recommendation import Recommendation
from app.domain.opportunity_score import PriorityTier
from app.repositories.opportunity_repository import OpportunityRepository
from app.services.rolling_queue_coordinator import (
    QueueReconciliationSummary,
    RollingQueueCoordinator,
)
from app.services.rolling_queue_service import RollingQueueService


class InMemoryMockOpportunityRepository:
    """
    Pure in-memory repository test double implementing OpportunityRepository interface.
    Zero network calls, zero Supabase database interaction.
    """

    def __init__(self, initial_records: list[Opportunity] | None = None) -> None:
        self.records: dict[UUID, Opportunity] = {
            opp.id: opp for opp in (initial_records or [])
        }
        self.update_call_count: int = 0
        self.save_call_count: int = 0
        self.deleted_count: int = 0

    def save(self, opportunity: Opportunity) -> Opportunity:
        self.save_call_count += 1
        self.records[opportunity.id] = opportunity
        return opportunity

    def get_by_id(self, opportunity_id: UUID | str) -> Opportunity | None:
        uid = UUID(str(opportunity_id))
        return self.records.get(uid)

    def get_daily_opportunities(
        self,
        status: PipelineStatus | str | None = None,
    ) -> list[Opportunity]:
        results = [
            opp for opp in self.records.values()
            if opp.queue_position is not None
        ]
        if status is not None:
            status_val = status.value if isinstance(status, PipelineStatus) else str(status)
            results = [opp for opp in results if opp.status.value == status_val]
        results.sort(key=lambda o: o.queue_position or 999999)
        return results

    def get_active_opportunities(self) -> list[Opportunity]:
        return [
            opp for opp in self.records.values()
            if opp.status in {PipelineStatus.EVALUATED, PipelineStatus.QUEUED, PipelineStatus.DISCOVERED}
        ]

    def update_queue_state(
        self,
        opportunity_id: UUID | str,
        queue_position: int | None,
        selected_at: datetime | None,
        status: PipelineStatus = PipelineStatus.QUEUED,
    ) -> Opportunity | None:
        self.update_call_count += 1
        uid = UUID(str(opportunity_id))
        if uid not in self.records:
            return None
        existing = self.records[uid]
        updated = replace(
            existing,
            queue_position=queue_position,
            selected_at=selected_at,
            status=status,
            updated_at=datetime.now(timezone.utc),
        )
        self.records[uid] = updated
        return updated

    def delete(self, opportunity_id: UUID | str) -> bool:
        self.deleted_count += 1
        return False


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


def test_coordinator_selects_top_25_and_displaces_lowest() -> None:
    # 1. Setup repository with 25 initial queued opportunities (scores 65.0 to 89.0)
    initial_opps = [
        _make_opp(
            score=65.0 + i,
            status=PipelineStatus.QUEUED,
            queue_position=25 - i,
        )
        for i in range(25)
    ]
    repo = InMemoryMockOpportunityRepository(initial_opps)
    coordinator = RollingQueueCoordinator(opportunity_repository=repo)

    # 2. Ingest 5 new opportunities with very high scores (90.0 .. 98.0, APPLY)
    new_inbound = [
        _make_opp(
            score=90.0 + (i * 2.0),
            recommendation=Recommendation.APPLY,
            priority=PriorityTier.HIGH,
            status=PipelineStatus.EVALUATED,
        )
        for i in range(5)
    ]

    # 3. Reconcile queue
    summary = coordinator.reconcile_and_update_queue(new_opportunities=new_inbound)

    # 4. Assertions
    assert isinstance(summary, QueueReconciliationSummary)
    assert summary.selected_count == 25
    assert summary.displaced_count == 5
    assert repo.deleted_count == 0  # Zero deletions

    # Verify positions 1..25 are contiguous in repository
    daily_queue = repo.get_daily_opportunities()
    assert len(daily_queue) == 25
    assert [opp.queue_position for opp in daily_queue] == list(range(1, 26))

    # Inbound high-scoring APPLY items take top positions 1..5
    for pos in range(1, 6):
        opp = daily_queue[pos - 1]
        assert opp.recommendation == Recommendation.APPLY
        assert opp.opportunity_score >= 90.0
        assert opp.status == PipelineStatus.QUEUED

    # 5 lowest initial items (scores 65.0 .. 69.0) are displaced to EVALUATED
    for opp_id, opp in repo.records.items():
        if opp.opportunity_score < 70.0:
            assert opp.status == PipelineStatus.EVALUATED
            assert opp.queue_position is None


def test_coordinator_excludes_ineligible_and_protects_terminal_states() -> None:
    repo = InMemoryMockOpportunityRepository()
    coordinator = RollingQueueCoordinator(opportunity_repository=repo)

    opp_valid = _make_opp(score=80.0, status=PipelineStatus.EVALUATED)
    opp_skip = _make_opp(score=95.0, recommendation=Recommendation.SKIP)
    opp_disqualified = _make_opp(score=92.0, priority=PriorityTier.DISQUALIFIED)
    opp_reviewed = _make_opp(score=99.0, status=PipelineStatus.REVIEWED)  # Protected
    opp_applied = _make_opp(score=98.0, status=PipelineStatus.APPLIED)    # Protected

    for opp in [opp_valid, opp_skip, opp_disqualified, opp_reviewed, opp_applied]:
        repo.save(opp)

    summary = coordinator.reconcile_and_update_queue(new_opportunities=list(repo.records.values()))

    # Only opp_valid enters queue
    assert summary.selected_count == 1
    assert summary.selected_opportunities[0].id == opp_valid.id
    assert repo.get_by_id(opp_valid.id).status == PipelineStatus.QUEUED
    assert repo.get_by_id(opp_valid.id).queue_position == 1

    # Terminal items remain untouched
    assert repo.get_by_id(opp_reviewed.id).status == PipelineStatus.REVIEWED
    assert repo.get_by_id(opp_reviewed.id).queue_position is None
    assert repo.get_by_id(opp_applied.id).status == PipelineStatus.APPLIED


def test_coordinator_repeat_run_is_idempotent_no_unnecessary_writes() -> None:
    # Setup 10 opportunities already saved in repository
    opps = [_make_opp(score=70.0 + i, status=PipelineStatus.EVALUATED) for i in range(10)]
    repo = InMemoryMockOpportunityRepository(opps)
    coordinator = RollingQueueCoordinator(opportunity_repository=repo)

    # First run assigns positions 1..10
    sum_1 = coordinator.reconcile_and_update_queue(new_opportunities=opps)
    writes_run_1 = repo.update_call_count + repo.save_call_count
    assert sum_1.selected_count == 10
    assert sum_1.updated_count == 10
    assert writes_run_1 == 10

    # Second identical run should detect no state changes and perform 0 DB updates
    sum_2 = coordinator.reconcile_and_update_queue()
    writes_run_2 = (repo.update_call_count + repo.save_call_count) - writes_run_1
    assert sum_2.selected_count == 10
    assert sum_2.updated_count == 0
    assert sum_2.unmodified_count == 10
    assert writes_run_2 == 0


def test_coordinator_concurrency_simulation_sequential_addition() -> None:
    repo = InMemoryMockOpportunityRepository()
    coordinator = RollingQueueCoordinator(opportunity_repository=repo)

    # Batch A arrives
    batch_a = [_make_opp(score=70.0 + i) for i in range(25)]
    sum_a = coordinator.reconcile_and_update_queue(batch_a)
    assert sum_a.selected_count == 25

    # Batch B arrives with 1 superior candidate (score 99.0)
    super_candidate = _make_opp(score=99.0, recommendation=Recommendation.APPLY)
    sum_b = coordinator.reconcile_and_update_queue([super_candidate])

    assert sum_b.selected_count == 25
    assert sum_b.displaced_count == 1

    # Super candidate is #1; lowest score from batch A is displaced
    daily_queue = repo.get_daily_opportunities()
    assert daily_queue[0].id == super_candidate.id
    assert daily_queue[0].queue_position == 1


def test_coordinator_reconciles_unpositioned_active_opportunities() -> None:
    """Test that coordinator finds unpositioned active candidates and assigns 1..N positions."""
    # Setup 22 opportunities in repository with status=QUEUED and queue_position=None
    unpositioned = [
        _make_opp(
            score=82.5,
            recommendation=Recommendation.REVIEW,
            priority=PriorityTier.HIGH,
            status=PipelineStatus.QUEUED,
            queue_position=None,
        )
        for _ in range(22)
    ]
    repo = InMemoryMockOpportunityRepository(unpositioned)
    coordinator = RollingQueueCoordinator(opportunity_repository=repo)

    # Reconcile without passing new_opportunities
    summary = coordinator.reconcile_and_update_queue()

    assert summary.selected_count == 22
    assert summary.displaced_count == 0
    assert summary.updated_count == 22

    # Now daily_queue should contain all 22 with positions 1..22
    daily_queue = repo.get_daily_opportunities()
    assert len(daily_queue) == 22
    assert [opp.queue_position for opp in daily_queue] == list(range(1, 23))
