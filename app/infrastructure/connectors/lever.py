from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence
from urllib.parse import urlencode

from app.infrastructure.connectors.base import (
    ConnectorFetchResult,
    ConnectorRequest,
    ConnectorStatus,
    ExternalConnectorProtocol,
)
from app.infrastructure.connectors.exceptions import ConnectorError, ConnectorPayloadError
from app.infrastructure.connectors.http_transport import HttpTransport
from app.infrastructure.security.credentials import CredentialProviderProtocol


class LeverConnector:
    """
    Concrete connector for Lever Postings API.
    Endpoint format: https://api.lever.co/v0/postings/{site_name}?mode=json
    Deterministic, complies with ExternalConnectorProtocol, reuses HttpTransport.
    """

    def __init__(
        self,
        site_name: str,
        transport: HttpTransport,
        credential_provider: CredentialProviderProtocol | None = None,
        api_key_secret_name: str | None = None,
        base_url: str = "https://api.lever.co/v0/postings",
    ) -> None:
        if not site_name or not str(site_name).strip():
            raise ValueError("site_name must be a non-empty string.")
        self._site_name = str(site_name).strip()
        self._transport = transport
        self._credential_provider = credential_provider
        self._secret_name = api_key_secret_name
        self._base_url = base_url.rstrip("/")

    @property
    def site_name(self) -> str:
        return self._site_name

    def fetch_raw(
        self,
        since: datetime | None = None,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> ConnectorFetchResult:
        start_time = time.perf_counter()
        now = datetime.now(timezone.utc)

        params: list[tuple[str, str]] = [("mode", "json")]
        skip_offset = int(cursor) if cursor and cursor.isdigit() else 0
        if skip_offset > 0:
            params.append(("skip", str(skip_offset)))
        if limit is not None and limit > 0:
            params.append(("limit", str(limit)))

        url = f"{self._base_url}/{self._site_name}?{urlencode(params)}"

        headers: list[tuple[str, str]] = [
            ("Accept", "application/json"),
            ("User-Agent", "AIJobHunterBot/1.0"),
        ]

        if self._credential_provider and self._secret_name:
            secret = self._credential_provider.resolve_secret(self._secret_name)
            if secret:
                headers.append(("Authorization", f"Bearer {secret}"))

        req = ConnectorRequest(
            url=url,
            method="GET",
            headers=tuple(headers),
            cursor=cursor,
            timeout=15.0,
        )

        try:
            resp = self._transport.execute(req)
            data: Any = resp.raw_data
            if not data and resp.body:
                try:
                    data = json.loads(resp.body)
                except Exception as exc:
                    raise ConnectorPayloadError(f"Failed to parse Lever JSON response: {exc}") from exc

            # Lever format: Array of postings
            raw_postings: list[Mapping[str, Any]] = []
            if isinstance(data, Sequence) and not isinstance(data, (str, bytes)):
                raw_postings = list(data)
            elif isinstance(data, Mapping) and "data" in data:
                raw_postings = list(data.get("data", []))

            parsed_records: list[dict[str, Any]] = []
            for p in raw_postings:
                if not isinstance(p, Mapping):
                    continue

                categories = p.get("categories", {}) if isinstance(p.get("categories"), Mapping) else {}
                location_name = categories.get("location") or ""
                dept_name = categories.get("department") or categories.get("team") or ""
                commitment = categories.get("commitment") or ""

                content_parts = [
                    str(p.get("descriptionPlain") or p.get("description") or ""),
                    str(p.get("additionalPlain") or p.get("additional") or ""),
                ]
                content = "\n\n".join(part for part in content_parts if part.strip()) or str(p.get("text") or "")

                created_at_ts = p.get("createdAt")
                created_iso = (
                    datetime.fromtimestamp(created_at_ts / 1000.0, tz=timezone.utc).isoformat()
                    if isinstance(created_at_ts, (int, float))
                    else now.isoformat()
                )

                company_name = str(p.get("company") or self._site_name).strip()

                record: dict[str, Any] = {
                    "id": str(p.get("id") or "").strip(),
                    "title": p.get("text") or "",
                    "company": company_name,
                    "url": p.get("hostedUrl") or p.get("applyUrl") or "",
                    "content": content,
                    "location": location_name,
                    "department": dept_name,
                    "employment_type": commitment,
                    "updated_at": created_iso,
                    "metadata": {
                        "lever_id": p.get("id"),
                        "company": company_name,
                        "workplaceType": p.get("workplaceType"),
                        "categories": categories,
                    },
                }
                parsed_records.append(record)

            next_cursor = None
            if limit and len(parsed_records) >= limit:
                next_cursor = str(skip_offset + len(parsed_records))

            duration_ms = (time.perf_counter() - start_time) * 1000.0
            return ConnectorFetchResult(
                raw_records=tuple(parsed_records),
                status=ConnectorStatus.SUCCESS,
                next_cursor=next_cursor,
                duration_ms=duration_ms,
                retrieved_at=now,
            )
        except ConnectorError as exc:
            duration_ms = (time.perf_counter() - start_time) * 1000.0
            status = (
                ConnectorStatus.RATE_LIMITED
                if "rate limit" in str(exc).lower()
                else (ConnectorStatus.AUTH_FAILED if "auth" in str(exc).lower() else ConnectorStatus.UNAVAILABLE)
            )
            return ConnectorFetchResult(
                raw_records=(),
                status=status,
                errors=(str(exc),),
                duration_ms=duration_ms,
                retrieved_at=now,
            )
        except Exception as exc:
            duration_ms = (time.perf_counter() - start_time) * 1000.0
            return ConnectorFetchResult(
                raw_records=(),
                status=ConnectorStatus.UNAVAILABLE,
                errors=(f"Unexpected Lever fetch error: {exc}",),
                duration_ms=duration_ms,
                retrieved_at=now,
            )
