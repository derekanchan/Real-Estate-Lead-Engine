from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Sequence
from uuid import UUID

from app.domain.opportunity import Opportunity, PipelineStatus
from app.repositories.opportunity_repository import OpportunityRepository
from app.services.rolling_queue_service import (
    MAX_QUEUE_CAPACITY,
    RollingQueueResult,
    RollingQueueService,
)


@dataclass(frozen=True, slots=True)
class QueueReconciliationSummary:
    """
    Summary of queue reconciliation and persistence execution.
    """

    selected_count: int
    displaced_count: int
    updated_count: int
    unmodified_count: int
    selected_opportunities: tuple[Opportunity, ...]
    displaced_opportunities: tuple[Opportunity, ...]
    evaluated_at: datetime
    is_dry_run: bool = False


class RollingQueueCoordinator:
    """
    Application-level coordinator linking OpportunityRepository with RollingQueueService.

    Responsibilities:
    1. Collects active in-flight candidate opportunities from the repository.
    2. Combines them with newly ingested opportunities.
    3. Delegates deterministic ranking and capacity enforcement to RollingQueueService.
    4. Persists contiguous queue positions (1..25) for selected QUEUED items (or dry-run simulates).
    5. Persists demotions (queue_position=NULL, status=EVALUATED) for displaced items.
    6. Never deletes records; never modifies protected terminal opportunities.
    """

    def __init__(
        self,
        opportunity_repository: OpportunityRepository,
        rolling_queue_service: RollingQueueService | None = None,
    ) -> None:
        self._opp_repo = opportunity_repository
        self._rolling_service = rolling_queue_service or RollingQueueService(
            max_capacity=MAX_QUEUE_CAPACITY
        )

    def reconcile_and_update_queue(
        self,
        new_opportunities: Sequence[Opportunity] = (),
        evaluated_at: datetime | None = None,
        dry_run: bool = False,
    ) -> QueueReconciliationSummary:
        """
        Execute deterministic rolling queue reconciliation across existing and inbound opportunities.
        When dry_run=True, all repository mutation calls (save, update_queue_state) are bypassed.
        """
        now = evaluated_at or datetime.now(timezone.utc)

        # 1. Fetch active queue opportunities from repository
        if hasattr(self._opp_repo, "get_active_opportunities"):
            existing_queued = self._opp_repo.get_active_opportunities()
        else:
            existing_queued = self._opp_repo.get_daily_opportunities()

        # 2. Build combined candidate pool
        combined_pool: list[Opportunity] = list(existing_queued) + list(new_opportunities)

        # 3. Build lookup of initial states to minimize unnecessary DB writes
        initial_state_map: dict[UUID, tuple[PipelineStatus, int | None]] = {
            opp.id: (opp.status, opp.queue_position) for opp in combined_pool
        }
        known_repo_ids: set[UUID] = {opp.id for opp in existing_queued}

        # 4. Delegate to pure RollingQueueService
        calculation: RollingQueueResult = self._rolling_service.calculate_rolling_queue(
            opportunities=combined_pool,
            evaluated_at=now,
        )

        updated_count = 0
        unmodified_count = 0
        persisted_selected: list[Opportunity] = []
        persisted_displaced: list[Opportunity] = []

        # 5. Persist updates for Top 25 Selected Items
        for target_opp in calculation.selected_opportunities:
            prev_status, prev_pos = initial_state_map.get(
                target_opp.id, (PipelineStatus.EVALUATED, None)
            )

            # Check if record already exists in repository
            is_existing = target_opp.id in known_repo_ids
            if not is_existing and hasattr(self._opp_repo, "get_by_id") and self._opp_repo.get_by_id(target_opp.id) is not None:
                is_existing = True
                known_repo_ids.add(target_opp.id)

            if is_existing:
                # Only perform DB update if queue position or status has changed
                if prev_status != PipelineStatus.QUEUED or prev_pos != target_opp.queue_position:
                    if not dry_run:
                        saved_opp = self._opp_repo.update_queue_state(
                            opportunity_id=target_opp.id,
                            queue_position=target_opp.queue_position,
                            selected_at=target_opp.selected_at or now,
                            status=PipelineStatus.QUEUED,
                        )
                        persisted_selected.append(saved_opp if saved_opp is not None else target_opp)
                    else:
                        persisted_selected.append(target_opp)
                    updated_count += 1
                else:
                    persisted_selected.append(target_opp)
                    unmodified_count += 1
            else:
                # Newly inbound opportunity
                opp_to_save = replace(
                    target_opp,
                    status=PipelineStatus.QUEUED,
                    queue_position=target_opp.queue_position,
                    selected_at=target_opp.selected_at or now,
                )
                if not dry_run:
                    saved_opp = self._opp_repo.save(opp_to_save)
                    persisted_selected.append(saved_opp)
                else:
                    persisted_selected.append(opp_to_save)
                known_repo_ids.add(target_opp.id)
                updated_count += 1

        # 6. Persist updates for Displaced Items
        for displaced_opp in calculation.displaced_opportunities:
            prev_status, prev_pos = initial_state_map.get(
                displaced_opp.id, (PipelineStatus.EVALUATED, None)
            )

            is_displaced_existing = displaced_opp.id in known_repo_ids
            if not is_displaced_existing and hasattr(self._opp_repo, "get_by_id") and self._opp_repo.get_by_id(displaced_opp.id) is not None:
                is_displaced_existing = True
                known_repo_ids.add(displaced_opp.id)

            if is_displaced_existing:
                # Only demote if previously queued or assigned a position
                if prev_status == PipelineStatus.QUEUED or prev_pos is not None:
                    if not dry_run:
                        saved_opp = self._opp_repo.update_queue_state(
                            opportunity_id=displaced_opp.id,
                            queue_position=None,
                            selected_at=None,
                            status=PipelineStatus.EVALUATED,
                        )
                        persisted_displaced.append(saved_opp if saved_opp is not None else displaced_opp)
                    else:
                        persisted_displaced.append(displaced_opp)
                    updated_count += 1
                else:
                    persisted_displaced.append(displaced_opp)
                    unmodified_count += 1
            else:
                # Unsaved inbound item that was displaced
                opp_to_save = replace(
                    displaced_opp,
                    status=PipelineStatus.EVALUATED,
                    queue_position=None,
                    selected_at=None,
                )
                if not dry_run:
                    saved_opp = self._opp_repo.save(opp_to_save)
                    persisted_displaced.append(saved_opp)
                else:
                    persisted_displaced.append(opp_to_save)
                known_repo_ids.add(displaced_opp.id)
                updated_count += 1

        return QueueReconciliationSummary(
            selected_count=len(persisted_selected),
            displaced_count=len(persisted_displaced),
            updated_count=updated_count,
            unmodified_count=unmodified_count,
            selected_opportunities=tuple(persisted_selected),
            displaced_opportunities=tuple(persisted_displaced),
            evaluated_at=now,
            is_dry_run=dry_run,
        )
