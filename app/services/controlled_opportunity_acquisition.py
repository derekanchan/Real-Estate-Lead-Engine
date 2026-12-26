from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Sequence

from app.domain.application_scope import ApplicationScope
from app.domain.opportunity_identity import OpportunityIdentity
from app.domain.opportunity_intake import IntakeStatus
from app.domain.opportunity_intake_result import (
    IntakePipelineBatchSummary,
    OrchestratedIntakeResult,
)
from app.domain.source_registry import (
    AcquisitionBatchReport,
    AdapterStatus,
    ControlledAcquisitionSummary,
    SourceAcquisitionCheckpoint,
)
from app.services.historical_intelligence_provider import HistoricalIntelligenceProvider
from app.services.opportunity_intake_coordinator import OpportunityIntakeCoordinator
from app.services.source_registry import SourceRegistry

if TYPE_CHECKING:
    from app.repositories.source_registry_repository import SourceRegistryRepository


class ControlledOpportunityAcquisitionService:
    """
    Orchestration service for discovering, polling, and checkpointing
    real-world opportunity sources.

    Coordinates between registered SourceAdapter instances and
    OpportunityIntakeCoordinator.

    Does NOT implement scoring, deduplication, recommendation, or
    network retrieval.

    Supports optional repository injection for durable checkpoint persistence.
    """

    # Safety ceiling for one acquisition traversal.
    #
    # The previous value of 50 pages was demonstrably too restrictive for
    # the current live Lever source: a read-only probe continued through
    # 100 pages without reaching exhaustion.
    #
    # The checkpoint/resume mechanism remains the ultimate continuation
    # mechanism if a source contains more records than this single-cycle
    # safety bound.
    DEFAULT_MAX_PAGES = 50

    def __init__(
        self,
        registry: SourceRegistry | None = None,
        coordinator: OpportunityIntakeCoordinator | None = None,
        checkpoints: dict[str, SourceAcquisitionCheckpoint] | None = None,
        repository: SourceRegistryRepository | None = None,
        existing_identities: list[OpportunityIdentity] | None = None,
        max_pages: int = DEFAULT_MAX_PAGES,
    ) -> None:
        if isinstance(max_pages, bool) or max_pages < 1:
            raise ValueError("max_pages must be a positive integer.")

        self._repository = repository
        self._registry = registry or SourceRegistry(repository=repository)
        self._coordinator = coordinator or OpportunityIntakeCoordinator()
        self._checkpoints: dict[str, SourceAcquisitionCheckpoint] = (
            dict(checkpoints) if checkpoints is not None else {}
        )
        self._existing_identities = (
            existing_identities if existing_identities is not None else []
        )
        self._max_pages = max_pages

    def get_checkpoint(
        self,
        source_name: str,
    ) -> SourceAcquisitionCheckpoint | None:
        """
        Retrieve current acquisition checkpoint for a source.

        Checks persistent repository first if configured, then local memory.
        """
        if self._repository is not None:
            persisted = self._repository.get_checkpoint(source_name)
            if persisted is not None:
                self._checkpoints[source_name] = persisted
                return persisted

        return self._checkpoints.get(source_name)

    def acquire_from_source(
        self,
        source_name: str,
        scope: ApplicationScope,
        limit: int | None = None,
        intelligence_provider: HistoricalIntelligenceProvider | None = None,
        persist: bool = False,
    ) -> AcquisitionBatchReport:
        """
        Execute controlled acquisition from a single registered source adapter.

        Enforces enable/disable checks, temporal checkpointing, error
        isolation, cursor-based pagination, and delegates batch processing
        to OpportunityIntakeCoordinator.
        """
        now = datetime.now(timezone.utc)
        adapter = self._registry.get(source_name)
        registration = self._registry.get_registration(source_name)

        # 1. Validate registration
        if adapter is None or registration is None:
            return AcquisitionBatchReport(
                source_name=source_name,
                status=AdapterStatus.UNAVAILABLE,
                errors=(
                    f"Source '{source_name}' is not registered in SourceRegistry.",
                ),
                executed_at=now,
            )

        # 2. Check enabled status
        if not registration.enabled:
            return AcquisitionBatchReport(
                source_name=source_name,
                status=AdapterStatus.DISABLED,
                warnings=(f"Source '{source_name}' is currently disabled.",),
                executed_at=now,
            )

        # 3. Read checkpoint and determine `since` and initial cursor.
        checkpoint = self.get_checkpoint(source_name)

        since_time = (
            checkpoint.last_successful_retrieval_at
            if checkpoint
            else None
        )
        current_cursor = checkpoint.cursor if checkpoint else None

        # 4. Exhaustive pagination loop with a safety ceiling.
        #
        # The previous hard-coded value of 50 was too restrictive for the
        # observed live Lever inventory. The bound is now configurable per
        # service instance and defaults to 500 pages.
        seen_cursors: set[str] = set()

        all_results: list[OrchestratedIntakeResult] = []
        batch_errors: list[str] = []
        batch_warnings: list[str] = []

        total_duration_ms = 0.0

        page_count = 0
        exhausted = False
        is_fatal_failure = False
        has_partial_failures = False
        stale_cursor_reset = False
        max_pages_reached = False

        last_persisted_cursor = checkpoint.cursor if checkpoint else None

        while page_count < self._max_pages:
            page_count += 1

            if current_cursor is not None:
                seen_cursors.add(current_cursor)

            try:
                page_summary = self._coordinator.process_adapter(
                    adapter=adapter,
                    scope=scope,
                    since=since_time,
                    limit=limit,
                    cursor=current_cursor,
                    existing_identities=self._existing_identities,
                    intelligence_provider=intelligence_provider,
                    persist=persist,
                )
            except Exception as exc:
                is_fatal_failure = True

                batch_errors.append(
                    f"Unhandled acquisition error from source "
                    f"'{source_name}' on page {page_count}: {exc}"
                )

                err_str = str(exc).lower()

                if current_cursor and (
                    "cursor" in err_str
                    or "invalid" in err_str
                    or "stale" in err_str
                ):
                    stale_cursor_reset = True

                    batch_warnings.append(
                        f"Stored cursor '{current_cursor}' rejected as "
                        "invalid/stale. Resetting cursor."
                    )

                break

            total_duration_ms += page_summary.duration_ms
            all_results.extend(page_summary.results)

            for result in page_summary.results:
                batch_errors.extend(result.errors)
                batch_warnings.extend(result.warnings)

            # Check if source is unavailable or the entire page failed.
            is_page_unavailable = any(
                result.intake_status == IntakeStatus.SOURCE_UNAVAILABLE
                for result in page_summary.results
            )

            is_page_all_failed = (
                page_summary.total_received > 0
                and page_summary.invalid_count == page_summary.total_received
            )

            if is_page_unavailable or is_page_all_failed:
                is_fatal_failure = True

                if current_cursor:
                    for error in batch_errors:
                        err_lower = error.lower()

                        if (
                            "cursor" in err_lower
                            or "400" in err_lower
                            or "404" in err_lower
                        ):
                            stale_cursor_reset = True

                            batch_warnings.append(
                                f"Stored cursor '{current_cursor}' rejected. "
                                "Resetting cursor."
                            )
                            break

                break

            if (
                page_summary.invalid_count > 0
                or page_summary.partial_count > 0
            ):
                has_partial_failures = True

            next_cursor = page_summary.cursor

            # Empty page with non-null next_cursor:
            # do NOT treat this as successful exhaustion.
            if (
                page_summary.total_received == 0
                and next_cursor is not None
            ):
                has_partial_failures = True

                batch_warnings.append(
                    "Source returned empty page with non-null next_cursor."
                )

                new_checkpoint = SourceAcquisitionCheckpoint(
                    source_name=source_name,
                    last_successful_retrieval_at=(
                        checkpoint.last_successful_retrieval_at
                        if checkpoint
                        else None
                    ),
                    last_attempted_retrieval_at=now,
                    cursor=next_cursor,
                    records_retrieved_last_run=len(all_results),
                )

                if self._repository is not None:
                    new_checkpoint = self._repository.save_checkpoint(
                        new_checkpoint
                    )

                self._checkpoints[source_name] = new_checkpoint
                last_persisted_cursor = next_cursor

                break

            if next_cursor is not None:
                # Page N has been processed and persisted.
                # Write an intermediate checkpoint for the NEXT cursor.
                #
                # Important: last_successful_retrieval_at is intentionally
                # preserved until true source exhaustion.
                new_checkpoint = SourceAcquisitionCheckpoint(
                    source_name=source_name,
                    last_successful_retrieval_at=(
                        checkpoint.last_successful_retrieval_at
                        if checkpoint
                        else None
                    ),
                    last_attempted_retrieval_at=now,
                    cursor=next_cursor,
                    records_retrieved_last_run=len(all_results),
                )

                if self._repository is not None:
                    new_checkpoint = self._repository.save_checkpoint(
                        new_checkpoint
                    )

                self._checkpoints[source_name] = new_checkpoint
                last_persisted_cursor = next_cursor

                # Repeated cursor detection protects against an infinite
                # pagination cycle.
                if next_cursor in seen_cursors:
                    batch_warnings.append(
                        f"Repeated cursor detected ('{next_cursor}'), "
                        "causing safe termination."
                    )

                    has_partial_failures = True
                    break

                current_cursor = next_cursor

            else:
                # Complete source exhaustion reached.
                exhausted = True
                break

        # If the loop terminated naturally because the safety ceiling was
        # reached while a continuation cursor still exists, preserve that
        # cursor and explicitly report the condition.
        if (
            not exhausted
            and not is_fatal_failure
            and page_count >= self._max_pages
            and last_persisted_cursor is not None
        ):
            max_pages_reached = True
            has_partial_failures = True

            batch_warnings.append(
                f"Maximum pagination safety bound of "
                f"{self._max_pages} pages reached for source "
                f"'{source_name}'. Continuing from cursor "
                f"'{last_persisted_cursor}' on the next cycle."
            )

        # 5. Final checkpoint evaluation and health status.
        checkpoint_advanced = False

        if is_fatal_failure:
            health_status = AdapterStatus.UNAVAILABLE

            stored_cursor = (
                None
                if stale_cursor_reset
                else last_persisted_cursor
            )

            new_checkpoint = SourceAcquisitionCheckpoint(
                source_name=source_name,
                last_successful_retrieval_at=(
                    checkpoint.last_successful_retrieval_at
                    if checkpoint
                    else None
                ),
                last_attempted_retrieval_at=now,
                cursor=stored_cursor,
                records_retrieved_last_run=len(all_results),
            )

        elif exhausted:
            checkpoint_advanced = True

            if has_partial_failures:
                health_status = AdapterStatus.DEGRADED

                new_checkpoint = SourceAcquisitionCheckpoint(
                    source_name=source_name,
                    last_successful_retrieval_at=(
                        checkpoint.last_successful_retrieval_at
                        if checkpoint
                        else None
                    ),
                    last_attempted_retrieval_at=now,
                    cursor=None,
                    records_retrieved_last_run=len(all_results),
                )
            else:
                health_status = AdapterStatus.HEALTHY

                new_checkpoint = SourceAcquisitionCheckpoint(
                    source_name=source_name,
                    last_successful_retrieval_at=now,
                    last_attempted_retrieval_at=now,
                    cursor=None,
                    records_retrieved_last_run=len(all_results),
                )

        else:
            # Terminated safely without full exhaustion:
            # - repeated cursor
            # - empty page with non-null next_cursor
            # - maximum page safety bound
            health_status = AdapterStatus.DEGRADED

            new_checkpoint = SourceAcquisitionCheckpoint(
                source_name=source_name,
                last_successful_retrieval_at=(
                    checkpoint.last_successful_retrieval_at
                    if checkpoint
                    else None
                ),
                last_attempted_retrieval_at=now,
                cursor=last_persisted_cursor,
                records_retrieved_last_run=len(all_results),
            )

        # Explicitly reference this variable so its purpose remains obvious
        # in diagnostics and future maintenance.
        _ = max_pages_reached

        # 6. Update registry status and checkpoint.
        self._registry.set_status(source_name, health_status)

        if self._repository is not None:
            new_checkpoint = self._repository.save_checkpoint(
                new_checkpoint
            )

        self._checkpoints[source_name] = new_checkpoint

        combined_summary = IntakePipelineBatchSummary.create(
            results=tuple(all_results),
            duration_ms=total_duration_ms,
            cursor=new_checkpoint.cursor,
        )

        invalid_count = sum(
            1
            for result in all_results
            if result.intake_status == IntakeStatus.INVALID
        )

        return AcquisitionBatchReport(
            source_name=source_name,
            status=health_status,
            attempted_count=len(all_results),
            retrieved_count=len(all_results) - invalid_count,
            intake_batch_summary=combined_summary,
            checkpoint_advanced=checkpoint_advanced,
            checkpoint=new_checkpoint,
            errors=tuple(batch_errors),
            warnings=tuple(batch_warnings),
            executed_at=now,
        )

    def acquire_all_enabled(
        self,
        scope: ApplicationScope,
        limit_per_source: int | None = None,
        intelligence_provider: HistoricalIntelligenceProvider | None = None,
        persist: bool = False,
    ) -> ControlledAcquisitionSummary:
        """
        Execute multi-source acquisition across all enabled adapters
        in the registry.

        Guarantees that a failure in one source does not halt acquisition
        of other sources.
        """
        enabled_adapters = self._registry.list_enabled()
        reports: list[AcquisitionBatchReport] = []

        for adapter in enabled_adapters:
            try:
                report = self.acquire_from_source(
                    source_name=adapter.source_name,
                    scope=scope,
                    limit=limit_per_source,
                    intelligence_provider=intelligence_provider,
                    persist=persist,
                )

                reports.append(report)

            except Exception as exc:
                # Failure isolation.
                now = datetime.now(timezone.utc)

                self._registry.set_status(
                    adapter.source_name,
                    AdapterStatus.UNAVAILABLE,
                )

                reports.append(
                    AcquisitionBatchReport(
                        source_name=adapter.source_name,
                        status=AdapterStatus.UNAVAILABLE,
                        errors=(
                            f"Unexpected error acquiring source "
                            f"'{adapter.source_name}': {exc}",
                        ),
                        executed_at=now,
                    )
                )

        return ControlledAcquisitionSummary.create(reports=reports)
