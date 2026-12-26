from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Mapping, Protocol, Sequence, runtime_checkable


class ConnectorStatus(str, Enum):
    """
    Status of an external connector execution.
    """

    SUCCESS = "success"
    PARTIAL = "partial"
    RATE_LIMITED = "rate_limited"
    AUTH_FAILED = "auth_failed"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True, slots=True)
class ConnectorRequest:
    """
    Immutable representation of an outbound HTTP/API request.
    Contains no secrets directly; headers are resolved dynamically.
    """

    url: str
    method: str = "GET"
    headers: tuple[tuple[str, str], ...] = ()
    params: tuple[tuple[str, str], ...] = ()
    body: str | bytes | None = None
    timeout: float = 10.0
    cursor: str | None = None

    @property
    def headers_dict(self) -> dict[str, str]:
        return dict(self.headers)

    @property
    def params_dict(self) -> dict[str, str]:
        return dict(self.params)


@dataclass(frozen=True, slots=True)
class ConnectorResponse:
    """
    Immutable representation of an external connector response.
    """

    status_code: int
    headers: tuple[tuple[str, str], ...] = ()
    body: str = ""
    raw_data: Sequence[Mapping[str, Any]] = ()
    next_cursor: str | None = None
    duration_ms: float = 0.0

    @property
    def is_success(self) -> bool:
        return 200 <= self.status_code < 300

    @property
    def is_rate_limited(self) -> bool:
        return self.status_code == 429

    @property
    def is_auth_failure(self) -> bool:
        return self.status_code in (401, 403)


@dataclass(frozen=True, slots=True)
class ConnectorFetchResult:
    """
    Standardized result emitted by an ExternalConnector for consumption by a SourceAdapter.
    """

    raw_records: tuple[Mapping[str, Any], ...]
    status: ConnectorStatus
    next_cursor: str | None = None
    errors: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    duration_ms: float = 0.0
    retrieved_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    @property
    def record_count(self) -> int:
        return len(self.raw_records)


@runtime_checkable
class ExternalConnectorProtocol(Protocol):
    """
    Protocol for external opportunity source connectors.
    Handles network communication, headers, pagination, and response decoding.
    Contains NO intelligence, scoring, or decision-making logic.
    """

    def fetch_raw(
        self,
        since: datetime | None = None,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> ConnectorFetchResult:
        """
        Execute external fetch and return raw dictionary records with pagination cursor.
        """
        ...
