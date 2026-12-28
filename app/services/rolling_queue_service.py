from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Sequence
from uuid import UUID

from app.domain.opportunity import Opportunity, PipelineStatus
from app.domain.opportunity_recommendation import Recommendation
from app.domain.opportunity_score import PriorityTier

MAX_QUEUE_CAPACITY: int = 25
MIN_ELIGIBLE_SCORE: float = 65.0

ELIGIBLE_PIPELINE_STATUSES: frozenset[PipelineStatus] = frozenset(
    {
        PipelineStatus.EVALUATED,
        PipelineStatus.QUEUED,
        PipelineStatus.DISCOVERED,
    }
)

INELIGIBLE_TERMINAL_STATUSES: frozenset[PipelineStatus] = frozenset(
    {
        PipelineStatus.REVIEWED,
        PipelineStatus.APPLIED,
        PipelineStatus.REJECTED,
        PipelineStatus.WITHDRAWN,
        PipelineStatus.COMPLETED,
    }
)


@dataclass(frozen=True, slots=True)
class RollingQueueResult:
    """
    Immutable representation of a deterministic Rolling Top-25 queue computation.
    """

    selected_opportunities: tuple[Opportunity, ...]
    displaced_opportunities: tuple[Opportunity, ...]
    total_considered: int
    total_eligible: int
    total_ineligible: int
    evaluated_at: datetime

    def __post_init__(self) -> None:
        if len(self.selected_opportunities) > MAX_QUEUE_CAPACITY:
            raise ValueError(
                f"Selected opportunities count ({len(self.selected_opportunities)}) "
                f"exceeds MAX_QUEUE_CAPACITY ({MAX_QUEUE_CAPACITY})."
            )


class RollingQueueService:
    """
    Service responsible for deterministic ranking and capacity enforcement
    for the Real Estate Lead Engine Rolling Top-25 active opportunity queue.

    Pure in-memory calculation:
    - Never mutates input collections.
    - Never performs database I/O directly.
    - Preserves deterministic ordering and reproducible tie-breaking.
    """

    def __init__(self, max_capacity: int = MAX_QUEUE_CAPACITY) -> None:
        if max_capacity <= 0:
            raise ValueError(f"max_capacity must be a positive integer, got: {max_capacity}")
        self._max_capacity = max_capacity

    @property
    def max_capacity(self) -> int:
        return self._max_capacity

    def is_eligible(self, opportunity: Opportunity) -> bool:
        """
        Determine whether an Opportunity is eligible for admission into the rolling queue.

        Eligibility criteria:
        1. Pipeline status must be an active/in-flight candidate (EVALUATED, QUEUED, DISCOVERED).
        2. Terminal/actioned statuses (REVIEWED, APPLIED, REJECTED, WITHDRAWN, COMPLETED) are excluded.
        3. Recommendation must not be SKIP.
        4. Priority tier must not be DISQUALIFIED.
        5. Opportunity score must meet or exceed the minimum threshold (65.0).
        """
        if opportunity.status in INELIGIBLE_TERMINAL_STATUSES:
            return False
        if opportunity.status not in ELIGIBLE_PIPELINE_STATUSES:
            return False
        if opportunity.recommendation == Recommendation.SKIP:
            return False
        if opportunity.priority in (PriorityTier.DISQUALIFIED, PriorityTier.LOW):
            return False
        if opportunity.opportunity_score < MIN_ELIGIBLE_SCORE:
            return False
        return True

    def calculate_rolling_queue(
        self,
        opportunities: Sequence[Opportunity],
        evaluated_at: datetime | None = None,
    ) -> RollingQueueResult:
        """
        Calculate the top 25 opportunities from the provided candidate pool
        using the deterministic 5-tuple ranking hierarchy.

        Deterministic Sort Key:
        1. Recommendation (APPLY=2, REVIEW=1) [descending]
        2. Opportunity Score (0.0 .. 100.0) [descending]
        3. Priority Tier (HIGH=3, MEDIUM=2, LOW=1, DISQUALIFIED=0) [descending]
        4. Recommendation Confidence (0.0 .. 1.0) [descending]
        5. Opportunity ID string (UUID) [ascending lexicographical tie-breaker]
        """
        timestamp = evaluated_at or datetime.now(timezone.utc)
        total_considered = len(opportunities)

        # 1. Deduplicate input by opportunity.id, retaining highest score if duplicated
        unique_candidates_map: dict[UUID, Opportunity] = {}
        for opp in opportunities:
            if opp.id not in unique_candidates_map or opp.opportunity_score > unique_candidates_map[opp.id].opportunity_score:
                unique_candidates_map[opp.id] = opp

        # 2. Partition into eligible and ineligible sets
        eligible: list[Opportunity] = []
        ineligible_count = 0

        for opp in unique_candidates_map.values():
            if self.is_eligible(opp):
                eligible.append(opp)
            else:
                ineligible_count += 1

        total_eligible = len(eligible)

        # 3. Deterministic Sorting Hierarchy
        def sort_key(opp: Opportunity):
            rec_val = 2 if opp.recommendation == Recommendation.APPLY else (1 if opp.recommendation == Recommendation.REVIEW else 0)
            tier_val = {
                PriorityTier.HIGH: 3,
                PriorityTier.MEDIUM: 2,
                PriorityTier.LOW: 1,
                PriorityTier.DISQUALIFIED: 0,
            }.get(opp.priority, 0)

            return (
                -rec_val,
                -float(opp.opportunity_score),
                -tier_val,
                -float(opp.recommendation_confidence),
                str(opp.id),
            )

        sorted_eligible = sorted(eligible, key=sort_key)

        # 4. Slice Top N (N <= max_capacity) and identify displaced items
        selected_raw = sorted_eligible[: self._max_capacity]
        displaced_raw = sorted_eligible[self._max_capacity :]

        # 5. Assign contiguous 1-indexed queue positions and update status
        selected_items: list[Opportunity] = []
        for rank, opp in enumerate(selected_raw, start=1):
            updated_opp = replace(
                opp,
                status=PipelineStatus.QUEUED,
                queue_position=rank,
                selected_at=timestamp if opp.selected_at is None else opp.selected_at,
                updated_at=timestamp,
            )
            selected_items.append(updated_opp)

        # 6. Demote displaced items (clear queue position and set status to EVALUATED)
        displaced_items: list[Opportunity] = []
        for opp in displaced_raw:
            updated_opp = replace(
                opp,
                status=PipelineStatus.EVALUATED,
                queue_position=None,
                updated_at=timestamp,
            )
            displaced_items.append(updated_opp)

        return RollingQueueResult(
            selected_opportunities=tuple(selected_items),
            displaced_opportunities=tuple(displaced_items),
            total_considered=total_considered,
            total_eligible=total_eligible,
            total_ineligible=ineligible_count,
            evaluated_at=timestamp,
        )
