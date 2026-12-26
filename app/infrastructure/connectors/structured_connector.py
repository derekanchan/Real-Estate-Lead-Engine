from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

from app.infrastructure.connectors.base import (
    ConnectorFetchResult,
    ConnectorRequest,
    ConnectorStatus,
    ExternalConnectorProtocol,
)
from app.infrastructure.connectors.exceptions import ConnectorError, ConnectorPayloadError
from app.infrastructure.connectors.http_transport import HttpTransport
from app.infrastructure.security.credentials import CredentialProviderProtocol


def _extract_by_path(data: Any, path: str | None) -> Any:
    if not path or not str(path).strip():
        return data
    parts = path.strip().split(".")
    curr = data
    for p in parts:
        if isinstance(curr, Mapping) and p in curr:
            curr = curr[p]
        else:
            return None
    return curr


class StructuredApiConnector:
    """
    Generic configurable connector for structured REST/JSON API endpoints.
    Extracts item records from root list or enveloped JSON structures (e.g. data.items, results).
    Deterministic, complies with ExternalConnectorProtocol, reuses HttpTransport.
    """

    def __init__(
        self,
        endpoint_url: str,
        transport: HttpTransport,
        items_path: str | None = None,
        next_cursor_path: str | None = None,
        credential_provider: CredentialProviderProtocol | None = None,
        secret_name: str | None = None,
        auth_header: str = "Authorization",
        custom_params: Mapping[str, str] | None = None,
    ) -> None:
        if not endpoint_url or not str(endpoint_url).strip():
            raise ValueError("endpoint_url must be a non-empty string.")
        self._endpoint_url = str(endpoint_url).strip()
        self._transport = transport
        self._items_path = items_path
        self._next_cursor_path = next_cursor_path
        self._credential_provider = credential_provider
        self._secret_name = secret_name
        self._auth_header = auth_header
        self._custom_params = dict(custom_params) if custom_params is not None else {}

    @property
    def endpoint_url(self) -> str:
        return self._endpoint_url

    def fetch_raw(
        self,
        since: datetime | None = None,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> ConnectorFetchResult:
        start_time = time.perf_counter()
        now = datetime.now(timezone.utc)

        # Merge query params
        parsed_url = urlparse(self._endpoint_url)
        query_dict = parse_qs(parsed_url.query)
        for k, v in self._custom_params.items():
            query_dict[k] = [v]

        if cursor:
            query_dict["cursor"] = [str(cursor)]
        if limit is not None and limit > 0:
            query_dict["limit"] = [str(limit)]
        if since is not None:
            query_dict["since"] = [since.isoformat()]

        flat_query = []
        for k, vals in query_dict.items():
            for v in vals:
                flat_query.append((k, v))

        rebuilt_url = urlunparse((
            parsed_url.scheme,
            parsed_url.netloc,
            parsed_url.path,
            parsed_url.params,
            urlencode(flat_query),
            parsed_url.fragment,
        ))

        headers: list[tuple[str, str]] = [
            ("Accept", "application/json"),
            ("User-Agent", "AIJobHunterBot/1.0"),
        ]

        if self._credential_provider and self._secret_name:
            secret = self._credential_provider.resolve_secret(self._secret_name)
            if secret:
                if self._auth_header.lower() == "authorization" and not secret.lower().startswith("bearer "):
                    headers.append((self._auth_header, f"Bearer {secret}"))
                else:
                    headers.append((self._auth_header, secret))

        req = ConnectorRequest(
            url=rebuilt_url,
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
                    raise ConnectorPayloadError(f"Failed to parse API JSON response: {exc}") from exc

            # Extract raw item list
            extracted_items = _extract_by_path(data, self._items_path)
            raw_records: list[Mapping[str, Any]] = []

            if isinstance(extracted_items, Sequence) and not isinstance(extracted_items, (str, bytes)):
                raw_records = [item for item in extracted_items if isinstance(item, Mapping)]
            elif isinstance(extracted_items, Mapping):
                raw_records = [extracted_items]

            # Extract next cursor
            next_cursor = None
            if self._next_cursor_path:
                cursor_val = _extract_by_path(data, self._next_cursor_path)
                if cursor_val is not None:
                    next_cursor = str(cursor_val).strip()

            duration_ms = (time.perf_counter() - start_time) * 1000.0
            return ConnectorFetchResult(
                raw_records=tuple(raw_records),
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
                errors=(f"Unexpected API connector error: {exc}",),
                duration_ms=duration_ms,
                retrieved_at=now,
            )
