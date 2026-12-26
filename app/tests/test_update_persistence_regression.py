from app.domain.application_scope import (
    ApplicationScope,
    LocationType,
    PriorityStrategy,
    WorkArrangement,
)
from app.domain.opportunity_identity import (
    DeduplicationStatus,
)
from app.domain.opportunity_intake import (
    SourceOpportunityPayload,
)
from app.domain.raw_document import SourceType
from app.services.opportunity_intake_coordinator import (
    OpportunityIntakeCoordinator,
)

from unittest.mock import MagicMock


def _scope() -> ApplicationScope:
    return ApplicationScope(
        accepted_arrangements=frozenset(
            {
                WorkArrangement.PERMANENT,
                WorkArrangement.CONTRACT,
            }
        ),
        accepted_locations=frozenset(
            {LocationType.REMOTE}
        ),
        daily_opportunity_target=3,
        priority_strategy=PriorityStrategy.BALANCED,
    )


def test_update_persistence_updates_existing_opportunity_instead_of_inserting():
    repository = MagicMock()
    repository.update_evaluation_fields.return_value = MagicMock()

    coordinator = OpportunityIntakeCoordinator(
        opportunity_repository=repository,
    )

    identities = []

    payload_v1 = SourceOpportunityPayload(
        source_type=SourceType.COMPANY_WEBSITE,
        source_name="greenhouse_test",
        raw_payload=(
            "Job Title: Backend Engineer\n"
            "Company: TestCo\n"
            "Location: Remote\n"
            "Employment Type: Permanent\n"
            "Salary $120k"
        ),
        source_url=(
            "https://boards.greenhouse.io/testco/jobs/100"
        ),
        external_id="gh-100",
        source_metadata=(
            ("title", "Backend Engineer"),
            ("company", "TestCo"),
        ),
    )

    first_result, _ = coordinator.process_payload(
        payload=payload_v1,
        scope=_scope(),
        existing_identities=identities,
        persist=False,
    )

    assert first_result.deduplication_status == (
        DeduplicationStatus.NEW
    )

    canonical_id = first_result.canonical_opportunity_id
    assert canonical_id is not None

    payload_v2 = SourceOpportunityPayload(
        source_type=SourceType.COMPANY_WEBSITE,
        source_name="greenhouse_test",
        raw_payload=(
            "Job Title: Backend Engineer\n"
            "Company: TestCo\n"
            "Location: Remote\n"
            "Employment Type: Permanent\n"
            "Salary $150k UPDATED"
        ),
        source_url=(
            "https://boards.greenhouse.io/testco/jobs/100"
        ),
        external_id="gh-100",
        source_metadata=(
            ("title", "Backend Engineer"),
            ("company", "TestCo"),
        ),
    )

    second_result, _ = coordinator.process_payload(
        payload=payload_v2,
        scope=_scope(),
        existing_identities=identities,
        persist=True,
    )

    assert second_result.deduplication_status == (
        DeduplicationStatus.UPDATE
    )
    assert (
        second_result.canonical_opportunity_id
        == canonical_id
    )

    repository.save.assert_not_called()
    repository.update_evaluation_fields.assert_called_once()

    call = repository.update_evaluation_fields.call_args
    assert call.kwargs["opportunity_id"] == canonical_id