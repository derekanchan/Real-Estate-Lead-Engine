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


class AshbyConnector:
    """
    Concrete connector for Ashby Job Board API.
    Endpoint format: https://api.ashbyhq.com/posting-api/job-board/{organization}
    Deterministic, complies with ExternalConnectorProtocol, reuses HttpTransport.
    """

    def __init__(
        self,
        organization: str,
        transport: HttpTransport,
        credential_provider: CredentialProviderProtocol | None = None,
        api_key_secret_name: str | None = None,
        base_url: str = "https://api.ashbyhq.com/posting-api/job-board",
    ) -> None:
        if not organization or not str(organization).strip():
            raise ValueError("organization must be a non-empty string.")
        self._organization = str(organization).strip()
        self._transport = transport
        self._credential_provider = credential_provider
        self._secret_name = api_key_secret_name
        self._base_url = base_url.rstrip("/")

    @property
    def organization(self) -> str:
        return self._organization

    def fetch_raw(
        self,
        since: datetime | None = None,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> ConnectorFetchResult:
        start_time = time.perf_counter()
        now = datetime.now(timezone.utc)

        params: list[tuple[str, str]] = [("includeCompensation", "true")]
        if cursor:
            params.append(("cursor", str(cursor)))
        if limit is not None and limit > 0:
            params.append(("limit", str(limit)))

        url = f"{self._base_url}/{self._organization}?{urlencode(params)}"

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
                    raise ConnectorPayloadError(f"Failed to parse Ashby JSON response: {exc}") from exc

            raw_jobs: list[Mapping[str, Any]] = []
            next_cursor_token: str | None = None

            if isinstance(data, Mapping):
                if "jobs" in data:
                    raw_jobs = list(data.get("jobs", []))
                    next_cursor_token = data.get("nextCursor")
                elif "data" in data and isinstance(data["data"], Mapping):
                    inner_data = data["data"]
                    raw_jobs = list(inner_data.get("jobs", []))
                    next_cursor_token = inner_data.get("nextCursor") or data.get("nextCursor")
            elif isinstance(data, Sequence) and not isinstance(data, (str, bytes)):
                raw_jobs = list(data)

            parsed_records: list[dict[str, Any]] = []
            for j in raw_jobs:
                if not isinstance(j, Mapping):
                    continue

                location_name = j.get("locationName") or j.get("location") or ""
                department_name = j.get("departmentName") or j.get("department") or ""
                employment_type = j.get("employmentType") or ""

                content = (
                    j.get("descriptionPlain")
                    or j.get("descriptionHtml")
                    or j.get("description")
                    or j.get("title")
                    or ""
                )

                company_name = str(j.get("company") or self._organization).strip()

                record: dict[str, Any] = {
                    "id": str(j.get("id") or "").strip(),
                    "title": j.get("title") or "",
                    "company": company_name,
                    "url": j.get("jobUrl") or j.get("applyUrl") or "",
                    "content": content,
                    "location": location_name,
                    "department": department_name,
                    "employment_type": employment_type,
                    "updated_at": j.get("publishedAt") or j.get("updatedAt") or now.isoformat(),
                    "metadata": {
                        "ashby_id": j.get("id"),
                        "company": company_name,
                        "isRemote": j.get("isRemote"),
                        "compensation": j.get("compensation"),
                    },
                }
                parsed_records.append(record)

            duration_ms = (time.perf_counter() - start_time) * 1000.0
            return ConnectorFetchResult(
                raw_records=tuple(parsed_records),
                status=ConnectorStatus.SUCCESS,
                next_cursor=str(next_cursor_token).strip() if next_cursor_token else None,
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
                errors=(f"Unexpected Ashby fetch error: {exc}",),
                duration_ms=duration_ms,
                retrieved_at=now,
            )
