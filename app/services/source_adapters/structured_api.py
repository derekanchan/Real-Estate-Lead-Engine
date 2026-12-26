from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Sequence

from app.domain.opportunity_intake import IntakeStatus, SourceOpportunityPayload
from app.domain.raw_document import SourceType
from app.domain.source_adapter import SourceAdapterConfig, SourceAdapterResult


class StructuredApiSourceAdapter:
    """
    Adapter for structured REST/JSON API endpoints (e.g. ATS APIs, Job Board API connectors).
    Deterministic, operates via injected providers without making network calls.
    """

    def __init__(
        self,
        config: SourceAdapterConfig | None = None,
        api_provider: Callable[[], Sequence[Mapping[str, Any]]] | Sequence[Mapping[str, Any]] | None = None,
        connector: Any | None = None,
    ) -> None:
        self._config = config or SourceAdapterConfig(
            source_name="structured_api",
            source_type=SourceType.COMPANY_WEBSITE,
            adapter_version="1.0.0",
        )
        self._provider = api_provider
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
                    errors=(f"API provider request failed: {exc}",),
                )
        elif self._provider is not None:
            raw_items = self._provider

        payloads: list[SourceOpportunityPayload] = []
        errors: list[str] = []

        for idx, item in enumerate(raw_items):
            try:
                if not isinstance(item, Mapping):
                    errors.append(f"API item #{idx}: Invalid item type {type(item)}")
                    continue

                external_id = item.get("id") or item.get("job_id") or item.get("external_id")
                url = item.get("url") or item.get("apply_url") or item.get("source_url")
                retrieved = item.get("retrieved_at") or now

                # Pass structured dict or description as raw_payload
                payload = SourceOpportunityPayload(
                    source_type=self.source_type,
                    source_name=self.source_name,
                    raw_payload=item,
                    source_url=str(url).strip() if url else None,
                    external_id=str(external_id).strip() if external_id else None,
                    retrieved_at=retrieved,
                    source_metadata=tuple((str(k), v) for k, v in item.items() if k != "raw_payload"),
                )

                if since and payload.retrieved_at < since:
                    continue

                payloads.append(payload)
            except Exception as exc:
                errors.append(f"API item #{idx}: Mapping failure: {exc}")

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
