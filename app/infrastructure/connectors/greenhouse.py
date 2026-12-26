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
from app.infrastructure.connectors.exceptions import (
    ConnectorError,
    ConnectorPayloadError,
)
from app.infrastructure.connectors.http_transport import HttpTransport
from app.infrastructure.security.credentials import CredentialProviderProtocol


class GreenhouseConnector:
    """
    Concrete connector for the Greenhouse Job Board API.

    Greenhouse's public Job Board endpoint is treated as a full-inventory
    endpoint. The endpoint returns the current board inventory rather than
    exposing the page-based pagination behavior previously assumed by this
    connector.

    Contract:
      - one GET request per fetch_raw() call
      - return the complete inventory supplied by the endpoint
      - do not manufacture pagination cursors
      - cursor and limit are accepted for protocol compatibility
        but are not used as Greenhouse pagination controls
    """

    def __init__(
        self,
        board_token: str,
        transport: HttpTransport,
        credential_provider: CredentialProviderProtocol | None = None,
        api_key_secret_name: str | None = None,
        base_url: str = "https://boards-api.greenhouse.io/v1/boards",
    ) -> None:
        if not board_token or not str(board_token).strip():
            raise ValueError("board_token must be a non-empty string.")

        self._board_token = str(board_token).strip()
        self._transport = transport
        self._credential_provider = credential_provider
        self._secret_name = api_key_secret_name
        self._base_url = base_url.rstrip("/")

    @property
    def board_token(self) -> str:
        return self._board_token

    def fetch_raw(
        self,
        since: datetime | None = None,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> ConnectorFetchResult:
        start_time = time.perf_counter()
        now = datetime.now(timezone.utc)

        # Greenhouse Job Board API is treated as a full-inventory endpoint.
        #
        # `cursor` and `limit` remain part of the connector protocol for
        # compatibility with the shared acquisition architecture, but they
        # are intentionally NOT translated into page/per_page parameters.
        params: list[tuple[str, str]] = [
            ("content", "true"),
        ]


        url = f"{self._base_url}/{self._board_token}/jobs?{urlencode(params)}"

        headers: list[tuple[str, str]] = [
            ("Accept", "application/json"),
            ("User-Agent", "AIJobHunterBot/1.0"),
        ]

        if self._credential_provider and self._secret_name:
            secret = self._credential_provider.resolve_secret(
                self._secret_name
            )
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
                    raise ConnectorPayloadError(
                        f"Failed to parse Greenhouse JSON response: {exc}"
                    ) from exc

            # Greenhouse format:
            #   {"jobs": [...]}
            # or a direct list of jobs.
            raw_jobs: list[Mapping[str, Any]] = []

            if isinstance(data, Mapping) and "jobs" in data:
                jobs_value = data.get("jobs", [])

                if isinstance(jobs_value, Sequence) and not isinstance(
                    jobs_value, (str, bytes)
                ):
                    raw_jobs = [
                        job
                        for job in jobs_value
                        if isinstance(job, Mapping)
                    ]

            elif isinstance(data, Sequence) and not isinstance(
                data, (str, bytes)
            ):
                raw_jobs = [
                    job
                    for job in data
                    if isinstance(job, Mapping)
                ]

            # Map Greenhouse fields into the standard connector record shape.
            parsed_records: list[dict[str, Any]] = []

            for job in raw_jobs:
                location_value = job.get("location")

                if isinstance(location_value, Mapping):
                    location_name = str(
                        location_value.get("name") or ""
                    ).strip()
                else:
                    location_name = str(
                        location_value or ""
                    ).strip()

                departments = job.get("departments") or []

                department_names = [
                    department.get("name")
                    for department in departments
                    if isinstance(department, Mapping)
                    and department.get("name")
                ]

                department_name = (
                    ", ".join(
                        str(name).strip()
                        for name in department_names
                        if str(name).strip()
                    )
                    or None
                )

                company_name = str(
                    job.get("company") or self._board_token
                ).strip()

                record: dict[str, Any] = {
                    "id": str(job.get("id") or "").strip(),
                    "title": job.get("title") or "",
                    "company": company_name,
                    "url": job.get("absolute_url") or "",
                    "content": (
                        job.get("content")
                        or job.get("title")
                        or ""
                    ),
                    "location": location_name,
                    "department": department_name,
                    "updated_at": (
                        job.get("updated_at")
                        or now.isoformat()
                    ),
                    "metadata": {
                        "greenhouse_id": job.get("id"),
                        "company": company_name,
                        "internal_job_id": job.get("internal_job_id"),
                        "requisition_id": job.get("requisition_id"),
                    },
                }

                parsed_records.append(record)

            next_cursor = None

            duration_ms = (
                time.perf_counter() - start_time
            ) * 1000.0

            return ConnectorFetchResult(
                raw_records=tuple(parsed_records),
                status=ConnectorStatus.SUCCESS,
                next_cursor=next_cursor,
                duration_ms=duration_ms,
                retrieved_at=now,
            )

        except ConnectorError as exc:
            duration_ms = (
                time.perf_counter() - start_time
            ) * 1000.0

            error_text = str(exc)

            status = (
                ConnectorStatus.RATE_LIMITED
                if "rate limit" in error_text.lower()
                else (
                    ConnectorStatus.AUTH_FAILED
                    if "auth" in error_text.lower()
                    else ConnectorStatus.UNAVAILABLE
                )
            )

            return ConnectorFetchResult(
                raw_records=(),
                status=status,
                errors=(error_text,),
                duration_ms=duration_ms,
                retrieved_at=now,
            )

        except Exception as exc:
            duration_ms = (
                time.perf_counter() - start_time
            ) * 1000.0

            return ConnectorFetchResult(
                raw_records=(),
                status=ConnectorStatus.UNAVAILABLE,
                errors=(
                    f"Unexpected Greenhouse fetch error: {exc}",
                ),
                duration_ms=duration_ms,
                retrieved_at=now,
            )
