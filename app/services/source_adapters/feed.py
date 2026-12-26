from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Sequence

from app.domain.opportunity_intake import IntakeStatus, SourceOpportunityPayload
from app.domain.raw_document import SourceType
from app.domain.source_adapter import SourceAdapterConfig, SourceAdapterResult
from app.infrastructure.connectors.feed_connector import parse_wwr_title


class FeedSourceAdapter:
    """
    Adapter for syndication feeds (RSS, Atom, JSON feeds).
    Deterministic, operates via injected feed items without network I/O.
    """

    def __init__(
        self,
        config: SourceAdapterConfig | None = None,
        feed_provider: Callable[[], Sequence[Mapping[str, Any]]] | Sequence[Mapping[str, Any]] | None = None,
        connector: Any | None = None,
    ) -> None:
        self._config = config or SourceAdapterConfig(
            source_name="syndication_feed",
            source_type=SourceType.COMPANY_WEBSITE,
            adapter_version="1.0.0",
        )
        self._provider = feed_provider
        self._connector = connector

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
        result = self.fetch_with_result(since=since, limit=limit, cursor=cursor)
        return list(result.payloads)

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

        now = datetime.now(timezone.utc)
        raw_items: Sequence[Mapping[str, Any]] = ()
        next_cursor: str | None = None

        if self._connector is not None:
            try:
                conn_res = self._connector.fetch_raw(since=since, cursor=cursor, limit=limit)
                raw_items = conn_res.raw_records
                next_cursor = conn_res.next_cursor
            except Exception as exc:
                return SourceAdapterResult(
                    source_name=self.source_name,
                    source_type=self.source_type,
                    adapter_version=self.adapter_version,
                    status=IntakeStatus.SOURCE_UNAVAILABLE,
                    payloads=(),
                    cursor=cursor,
                    errors=(f"Connector failed: {exc}",),
                )
        elif callable(self._provider):
            try:
                raw_items = self._provider()
            except Exception as exc:
                return SourceAdapterResult(
                    source_name=self.source_name,
                    source_type=self.source_type,
                    adapter_version=self.adapter_version,
                    status=IntakeStatus.SOURCE_UNAVAILABLE,
                    payloads=(),
                    cursor=cursor,
                    errors=(f"Feed provider failed: {exc}",),
                )
        elif self._provider is not None:
            raw_items = self._provider

        payloads: list[SourceOpportunityPayload] = []
        errors: list[str] = []

        for idx, item in enumerate(raw_items):
            try:
                if not isinstance(item, Mapping):
                    errors.append(f"Feed item #{idx}: Invalid entry type {type(item)}")
                    continue

                # RSS standard keys: title, link, description, guid, pubDate
                title = item.get("title")
                company = item.get("company")
                link = item.get("link") or item.get("url")
                guid = item.get("guid") or item.get("id") or link
                content = item.get("description") or item.get("summary") or item.get("content") or item
                original_title = item.get("original_title") or item.get("metadata", {}).get("original_title") or title

                # Defense-in-depth: If company is missing and this is WWR, extract from title
                is_wwr = "weworkremotely" in self.source_name.lower() or ("weworkremotely.com" in (link or "").lower())
                if not company and is_wwr and title:
                    extracted_co, clean_title = parse_wwr_title(title, is_wwr=True)
                    if extracted_co:
                        company = extracted_co
                        title = clean_title

                metadata_dict = dict(item.get("metadata", {}))
                if title:
                    metadata_dict["title"] = title
                if company:
                    metadata_dict["company"] = company
                if original_title:
                    metadata_dict["original_title"] = original_title
                if item.get("author"):
                    metadata_dict["author"] = item["author"]
                if item.get("category"):
                    metadata_dict["category"] = item["category"]

                payload = SourceOpportunityPayload(
                    source_type=self.source_type,
                    source_name=self.source_name,
                    raw_payload=content,
                    source_url=str(link).strip() if link else None,
                    external_id=str(guid).strip() if guid else None,
                    retrieved_at=item.get("retrieved_at") or now,
                    source_metadata=tuple((str(k), v) for k, v in metadata_dict.items()),
                )

                if since and payload.retrieved_at < since:
                    continue

                payloads.append(payload)
            except Exception as exc:
                errors.append(f"Feed item #{idx}: Error mapping item: {exc}")

        if limit is not None and limit >= 0:
            payloads = payloads[:limit]

        status = IntakeStatus.SUCCESS if payloads else (IntakeStatus.PARTIAL if errors else IntakeStatus.SUCCESS)

        return SourceAdapterResult(
            source_name=self.source_name,
            source_type=self.source_type,
            adapter_version=self.adapter_version,
            status=status,
            payloads=tuple(payloads),
            cursor=next_cursor,
            retrieved_at=now,
            errors=tuple(errors),
        )
