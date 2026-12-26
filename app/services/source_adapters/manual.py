from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Sequence

from app.domain.opportunity_intake import IntakeStatus, SourceOpportunityPayload
from app.domain.raw_document import SourceType
from app.domain.source_adapter import SourceAdapterConfig, SourceAdapterResult


class ManualOpportunitySourceAdapter:
    """
    Adapter for manually submitted job postings or imported text/data batches.
    Fully deterministic, operates in-memory with dependency injection.
    """

    def __init__(
        self,
        config: SourceAdapterConfig | None = None,
        submissions_provider: Callable[[], Sequence[dict[str, Any] | SourceOpportunityPayload | str]] | Sequence[dict[str, Any] | SourceOpportunityPayload | str] | None = None,
    ) -> None:
        self._config = config or SourceAdapterConfig(
            source_name="manual_import",
            source_type=SourceType.MANUAL,
            adapter_version="1.0.0",
        )
        self._provider = submissions_provider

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
        raw_items: Sequence[Any] = ()

        if callable(self._provider):
            try:
                raw_items = self._provider()
            except Exception as exc:
                return SourceAdapterResult(
                    source_name=self.source_name,
                    source_type=self.source_type,
                    adapter_version=self.adapter_version,
                    status=IntakeStatus.INVALID,
                    payloads=(),
                    errors=(f"Provider execution failed: {exc}",),
                )
        elif self._provider is not None:
            raw_items = self._provider

        payloads: list[SourceOpportunityPayload] = []
        errors: list[str] = []

        for idx, item in enumerate(raw_items):
            try:
                if isinstance(item, SourceOpportunityPayload):
                    payload = item
                elif isinstance(item, str):
                    payload = SourceOpportunityPayload(
                        source_type=self.source_type,
                        source_name=self.source_name,
                        raw_payload=item,
                        retrieved_at=now,
                    )
                elif isinstance(item, Mapping):
                    raw_text = item.get("raw_payload") or item.get("description") or item.get("content") or item
                    payload = SourceOpportunityPayload(
                        source_type=self.source_type,
                        source_name=self.source_name,
                        raw_payload=raw_text,
                        source_url=item.get("source_url") or item.get("url"),
                        external_id=item.get("external_id") or item.get("id"),
                        retrieved_at=item.get("retrieved_at") or now,
                        source_metadata=tuple((str(k), v) for k, v in item.get("metadata", {}).items()),
                    )
                else:
                    errors.append(f"Item #{idx}: Unsupported record type {type(item)}")
                    continue

                if since and payload.retrieved_at < since:
                    continue

                payloads.append(payload)
            except Exception as exc:
                errors.append(f"Item #{idx}: Failed to map manual payload: {exc}")

        if limit is not None and limit >= 0:
            payloads = payloads[:limit]

        status = IntakeStatus.SUCCESS if payloads else (IntakeStatus.PARTIAL if errors else IntakeStatus.SUCCESS)

        return SourceAdapterResult(
            source_name=self.source_name,
            source_type=self.source_type,
            adapter_version=self.adapter_version,
            status=status,
            payloads=tuple(payloads),
            retrieved_at=now,
            errors=tuple(errors),
        )
