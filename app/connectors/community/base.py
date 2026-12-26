from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime, timezone
import json
from typing import Any, Mapping, Sequence
from urllib.parse import urlparse

from app.domain.opportunity_intake import IntakeStatus, SourceOpportunityPayload
from app.domain.raw_document import SourceType
from app.domain.source_adapter import SourceAdapterConfig, SourceAdapterResult
from app.infrastructure.connectors.base import ConnectorFetchResult, ConnectorStatus

RESTRICTED_PORTAL_DOMAINS: frozenset[str] = frozenset({
    "zillow.com",
    "realtor.com",
    "redfin.com",
    "mls.com",
    "magicbricks.com",
    "99acres.com",
    "housing.com",
})


def validate_compliant_url(url: str) -> None:
    """Reject restricted real-estate portal domains to enforce zero-scraping compliance."""
    parsed = urlparse(str(url).strip())
    host = (parsed.hostname or "").lower()
    if not host:
        raise ValueError(f"Invalid endpoint URL: '{url}'")
    for blocked in RESTRICTED_PORTAL_DOMAINS:
        if host == blocked or host.endswith(f".{blocked}"):
            raise ValueError(
                f"Restricted portal scraping is prohibited for domain '{host}'."
            )


class BaseLeadConnector(ABC):
    """
    Plugin interface for compliant, community-contributed real estate lead connectors.
    Implementations must emit normalized dictionaries via fetch_raw() without touching worker.py.
    """

    adapter_version: str = "1.0.0"

    @property
    @abstractmethod
    def source_name(self) -> str:
        """Unique source identifier registered in SourceRegistry."""

    @property
    @abstractmethod
    def market(self) -> str:
        """Target market identifier (e.g. 'us', 'india', or 'global')."""

    @abstractmethod
    def fetch_raw(
        self,
        since: datetime | None = None,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> ConnectorFetchResult:
        """Fetch raw normalized lead records conforming to ExternalConnectorProtocol."""

    def to_opportunity_payload(
        self,
        record: Mapping[str, Any],
        source_type: SourceType = SourceType.COMPANY_WEBSITE,
    ) -> SourceOpportunityPayload:
        """Convert a normalized lead record into a SourceOpportunityPayload."""
        external_id = str(
            record.get("id")
            or record.get("lead_id")
            or record.get("permit_number")
            or record.get("rera_registration_id")
            or ""
        ).strip() or None
        source_url = str(
            record.get("source_url") or record.get("url") or ""
        ).strip() or None
        title = str(record.get("title") or record.get("project_name") or "Real Estate Lead").strip()
        location = str(record.get("location") or "").strip()

        raw_payload = dict(record)
        raw_payload.setdefault("title", title)
        raw_payload.setdefault("company", str(record.get("promoter") or record.get("agency") or self.source_name))
        if "content" not in raw_payload:
            raw_payload["content"] = json.dumps(raw_payload, default=str)

        return SourceOpportunityPayload(
            source_type=source_type,
            source_name=self.source_name,
            raw_payload=raw_payload,
            source_url=source_url,
            external_id=external_id,
            source_metadata=(
                ("market", self.market),
                ("title", title),
                ("location", location),
            ),
        )


class CommunityLeadSourceAdapter:
    """
    Adapts any BaseLeadConnector to the SourceAdapter protocol so it can be registered
    directly in SourceRegistry without editing worker.py.
    """

    def __init__(
        self,
        connector: BaseLeadConnector,
        source_type: SourceType = SourceType.COMPANY_WEBSITE,
        enabled: bool = True,
    ) -> None:
        self._connector = connector
        self._config = SourceAdapterConfig(
            source_name=connector.source_name,
            source_type=source_type,
            adapter_version=getattr(connector, "adapter_version", "1.0.0"),
            enabled=enabled,
            metadata={"market": connector.market, "community_connector": True},
        )

    @property
    def source_name(self) -> str:
        return self._config.source_name

    @property
    def source_type(self) -> SourceType:
        return self._config.source_type

    @property
    def adapter_version(self) -> str:
        return self._config.adapter_version

    def fetch_opportunities(
        self,
        since: datetime | None = None,
        limit: int | None = None,
        cursor: str | None = None,
    ) -> Sequence[SourceOpportunityPayload]:
        return list(self.fetch_with_result(since=since, limit=limit, cursor=cursor).payloads)

    def fetch_with_result(
        self,
        since: datetime | None = None,
        limit: int | None = None,
        cursor: str | None = None,
    ) -> SourceAdapterResult:
        if not self._config.enabled:
            return SourceAdapterResult(
                source_name=self.source_name,
                source_type=self.source_type,
                adapter_version=self.adapter_version,
                status=IntakeStatus.SOURCE_UNAVAILABLE,
                payloads=(),
                cursor=cursor,
                errors=("Adapter is disabled.",),
            )

        conn_res = self._connector.fetch_raw(since=since, cursor=cursor, limit=limit)
        if conn_res.status == ConnectorStatus.UNAVAILABLE and not conn_res.raw_records:
            return SourceAdapterResult(
                source_name=self.source_name,
                source_type=self.source_type,
                adapter_version=self.adapter_version,
                status=IntakeStatus.SOURCE_UNAVAILABLE,
                payloads=(),
                cursor=conn_res.next_cursor,
                errors=conn_res.errors,
                warnings=conn_res.warnings,
            )

        payloads = tuple(
            self._connector.to_opportunity_payload(rec, source_type=self.source_type)
            for rec in conn_res.raw_records
        )
        return SourceAdapterResult(
            source_name=self.source_name,
            source_type=self.source_type,
            adapter_version=self.adapter_version,
            status=IntakeStatus.SUCCESS if not conn_res.errors else IntakeStatus.PARTIAL,
            payloads=payloads,
            cursor=conn_res.next_cursor,
            retrieved_at=datetime.now(timezone.utc),
            errors=conn_res.errors,
            warnings=conn_res.warnings,
        )
