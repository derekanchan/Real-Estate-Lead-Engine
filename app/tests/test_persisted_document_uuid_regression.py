from datetime import datetime, timezone
from unittest.mock import MagicMock
from uuid import uuid4

from app.domain.application_scope import (
    ApplicationScope,
    LocationType,
    PriorityStrategy,
    WorkArrangement,
)
from app.domain.opportunity_intake import SourceOpportunityPayload
from app.domain.raw_document import DocumentType, RawDocument, SourceType
from app.services.document_persistence_service import PersistedDocument
from app.services.opportunity_intake_coordinator import OpportunityIntakeCoordinator


def test_coordinator_uses_existing_persisted_raw_document_uuid():
    """
    Regression test for the production persistence bug.

    When DocumentPersistenceService detects that a RawDocument already exists,
    it returns the existing database document and its UUID.

    OpportunityIntakeCoordinator must then use that authoritative UUID when:
      1. building the final OrchestratedIntakeResult
      2. creating the persisted Opportunity
    """

    scope = ApplicationScope(
        accepted_arrangements=frozenset(
            {
                WorkArrangement.CONTRACT,
                WorkArrangement.PERMANENT,
            }
        ),
        accepted_locations=frozenset(
            {
                LocationType.REMOTE,
            }
        ),
        daily_opportunity_target=3,
        priority_strategy=PriorityStrategy.BALANCED,
    )

    payload = SourceOpportunityPayload(
        source_type=SourceType.COMPANY_WEBSITE,
        source_name="greenhouse_cloudflare",
        raw_payload=(
            "Job Title: Senior Python Engineer\n"
            "Company: Cloudflare\n"
            "Location: Remote\n"
            "Employment Type: Permanent\n"
            "We are seeking a Senior Python Engineer experienced with "
            "Python, FastAPI, Docker, Supabase, APIs, and cloud systems. "
            "This is a permanent remote role."
        ),
        source_url=(
            "https://boards.greenhouse.io/cloudflare/jobs/"
            "7695702?gh_jid=7695702"
        ),
        external_id="7695702",
        source_metadata=(
            ("title", "Senior Python Engineer"),
            ("company", "Cloudflare"),
            ("employment_type", "permanent"),
        ),
    )

    # Simulate the UUID of the RawDocument that already exists in Supabase.
    existing_document_id = uuid4()

    existing_document = RawDocument(
        id=existing_document_id,
        source=SourceType.COMPANY_WEBSITE,
        document_type=DocumentType.JOB_POSTING,
        raw_content="Previously persisted Cloudflare job posting",
        source_url=payload.source_url,
        collected_at=datetime.now(timezone.utc),
    )

    # Simulate the corrected DocumentPersistenceService behavior:
    # duplicate -> return the existing persisted document.
    document_persistence = MagicMock()

    document_persistence.persist_document_with_evidence.return_value = (
        PersistedDocument(
            document=existing_document,
            evidence=[],
            is_duplicate=True,
        )
    )

    # Capture whatever Opportunity the coordinator attempts to save.
    opportunity_repository = MagicMock()

    coordinator = OpportunityIntakeCoordinator(
        document_persistence=document_persistence,
        opportunity_repository=opportunity_repository,
    )

    result, _ = coordinator.process_payload(
        payload=payload,
        scope=scope,
        persist=True,
    )

    # -------------------------------------------------------------
    # ASSERTION 1
    # -------------------------------------------------------------
    # The final coordinator result must contain the EXISTING
    # database RawDocument UUID.
    assert result.document_id == existing_document_id

    # -------------------------------------------------------------
    # ASSERTION 2
    # -------------------------------------------------------------
    # The document persistence service must have been called once.
    document_persistence.persist_document_with_evidence.assert_called_once()

    # -------------------------------------------------------------
    # ASSERTION 3
    # -------------------------------------------------------------
    # The coordinator must attempt to persist the Opportunity.
    opportunity_repository.save.assert_called_once()

    saved_opportunity = opportunity_repository.save.call_args.args[0]

    # -------------------------------------------------------------
    # ASSERTION 4
    # -------------------------------------------------------------
    # The Opportunity foreign key must reference the EXISTING
    # RawDocument UUID, never the newly generated in-memory UUID.
    assert saved_opportunity.source_document_id == existing_document_id