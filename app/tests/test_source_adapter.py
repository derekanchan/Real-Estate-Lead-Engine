from datetime import datetime, timezone
from typing import Sequence
from uuid import uuid4

import pytest

from app.domain.opportunity_intake import SourceOpportunityPayload
from app.domain.raw_document import SourceType
from app.services.source_adapter import SourceAdapter


class MockJobBoardAdapter:
    """Mock implementation of SourceAdapter protocol."""

    def __init__(self, source_name: str = "mock_linkedin", source_type: SourceType = SourceType.LINKEDIN):
        self._source_name = source_name
        self._source_type = source_type

    @property
    def source_name(self) -> str:
        return self._source_name

    @property
    def source_type(self) -> SourceType:
        return self._source_type

    def fetch_opportunities(
        self,
        since: datetime | None = None,
        limit: int | None = None,
    ) -> Sequence[SourceOpportunityPayload]:
        now = datetime.now(timezone.utc)
        payloads = [
            SourceOpportunityPayload(
                source_type=self.source_type,
                source_name=self.source_name,
                raw_payload="Job Title: Senior Backend Developer\nCompany: Acme\nLocation: Remote",
                source_url="https://example.com/jobs/1",
                external_id="ext-001",
                retrieved_at=now,
                source_metadata=(("category", "engineering"),),
            ),
            SourceOpportunityPayload(
                source_type=self.source_type,
                source_name=self.source_name,
                raw_payload="Job Title: Staff AI Engineer\nCompany: Beta AI\nLocation: Remote",
                source_url="https://example.com/jobs/2",
                external_id="ext-002",
                retrieved_at=now,
                source_metadata=(("category", "ai"),),
            ),
        ]
        if limit is not None:
            return payloads[:limit]
        return payloads


def test_source_adapter_protocol_compliance():
    adapter = MockJobBoardAdapter(source_name="greenhouse_test", source_type=SourceType.COMPANY_WEBSITE)

    assert isinstance(adapter, SourceAdapter)
    assert adapter.source_name == "greenhouse_test"
    assert adapter.source_type == SourceType.COMPANY_WEBSITE

    results = adapter.fetch_opportunities(limit=1)
    assert len(results) == 1
    assert results[0].source_name == "greenhouse_test"
    assert results[0].source_type == SourceType.COMPANY_WEBSITE
    assert results[0].external_id == "ext-001"
