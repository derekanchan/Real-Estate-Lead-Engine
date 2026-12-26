from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Sequence

from app.domain.opportunity_intake import IntakeStatus, SourceOpportunityPayload
from app.domain.raw_document import SourceType
from app.domain.source_adapter import SourceAdapterConfig, SourceAdapterResult


class CompanyCareersSourceAdapter:
    """
    Adapter for company career pages and ATS-hosted career portals
    (e.g. Greenhouse, Lever, Ashby, Workday).

    Deterministic, operates via injected providers without live network I/O.
    """

    def __init__(
        self,
        config: SourceAdapterConfig | None = None,
        records_provider: Callable[[], Sequence[Mapping[str, Any]]]
        | Sequence[Mapping[str, Any]]
        | None = None,
        connector: Any | None = None,
    ) -> None:
        self._config = config or SourceAdapterConfig(
            source_name="company_careers",
            source_type=SourceType.COMPANY_WEBSITE,
            adapter_version="1.0.0",
        )
        self._provider = records_provider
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
        result = self.fetch_with_result(
            since=since,
            limit=limit,
            cursor=cursor,
        )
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
        raw_records: Sequence[Mapping[str, Any]] = ()
        next_cursor: str | None = None

        if self._connector is not None:
            try:
                conn_res = self._connector.fetch_raw(
                    since=since,
                    cursor=cursor,
                    limit=limit,
                )
                raw_records = conn_res.raw_records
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
                raw_records = self._provider()
            except Exception as exc:
                return SourceAdapterResult(
                    source_name=self.source_name,
                    source_type=self.source_type,
                    adapter_version=self.adapter_version,
                    status=IntakeStatus.SOURCE_UNAVAILABLE,
                    payloads=(),
                    cursor=cursor,
                    errors=(f"Careers provider failed: {exc}",),
                )

        elif self._provider is not None:
            raw_records = self._provider

        payloads: list[SourceOpportunityPayload] = []
        errors: list[str] = []

        for idx, rec in enumerate(raw_records):
            try:
                if not isinstance(rec, Mapping):
                    errors.append(
                        f"Record #{idx}: Invalid record type {type(rec)}"
                    )
                    continue

                content = (
                    rec.get("content")
                    or rec.get("description")
                    or rec.get("body")
                    or rec.get("raw_payload")
                    or rec
                )

                external_id = (
                    rec.get("id")
                    or rec.get("job_id")
                    or rec.get("external_id")
                )

                url = (
                    rec.get("url")
                    or rec.get("job_url")
                    or rec.get("source_url")
                )

                retrieved = rec.get("retrieved_at") or now

                metadata_dict = dict(rec.get("metadata", {}))

                for meta_key in (
                    "title",
                    "job_title",
                    "company",
                    "company_name",
                    "location",
                    "department",
                    "employment_type",
                ):
                    if meta_key in rec and meta_key not in metadata_dict:
                        metadata_dict[meta_key] = rec[meta_key]

                raw_data = (
                    rec
                    if "title" in rec or "job_title" in rec
                    else content
                )

                payload = SourceOpportunityPayload(
                    source_type=self.source_type,
                    source_name=self.source_name,
                    raw_payload=raw_data,
                    source_url=str(url).strip() if url else None,
                    external_id=(
                        str(external_id).strip()
                        if external_id
                        else None
                    ),
                    retrieved_at=retrieved,
                    source_metadata=tuple(
                        (str(k), v)
                        for k, v in metadata_dict.items()
                    ),
                )

                if since and payload.retrieved_at < since:
                    continue

                payloads.append(payload)

            except Exception as exc:
                errors.append(
                    f"Record #{idx}: Mapping error: {exc}"
                )

        # Only provider-backed adapters apply the local `limit`.
        # Connector-backed adapters receive the connector's complete
        # returned batch and must not truncate it here.
        if (
            self._connector is None
            and limit is not None
            and limit >= 0
        ):
            payloads = payloads[:limit]

        status = (
            IntakeStatus.SUCCESS
            if payloads
            else (
                IntakeStatus.PARTIAL
                if errors
                else IntakeStatus.SUCCESS
            )
        )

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