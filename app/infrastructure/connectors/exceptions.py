from __future__ import annotations


class ConnectorError(Exception):
    """Base exception for all external connector failures."""

    def __init__(self, message: str, retryable: bool = False) -> None:
        super().__init__(message)
        self.message = message
        self.retryable = retryable


class ConnectorConnectionError(ConnectorError):
    """Network connection failure, DNS resolution failure, or socket error."""

    def __init__(self, message: str) -> None:
        super().__init__(message, retryable=True)


class ConnectorTimeoutError(ConnectorError):
    """Request or connection timeout."""

    def __init__(self, message: str) -> None:
        super().__init__(message, retryable=True)


class ConnectorRateLimitError(ConnectorError):
    """HTTP 429 or provider-enforced rate limit."""

    def __init__(self, message: str, retry_after: float | None = None) -> None:
        super().__init__(message, retryable=True)
        self.retry_after = retry_after


class ConnectorAuthenticationError(ConnectorError):
    """HTTP 401 or 403 authentication/authorization failure."""

    def __init__(self, message: str) -> None:
        super().__init__(message, retryable=False)


class ConnectorNotFoundError(ConnectorError):
    """HTTP 404 resource not found or invalid endpoint."""

    def __init__(self, message: str) -> None:
        super().__init__(message, retryable=False)


class ConnectorServerError(ConnectorError):
    """HTTP 5xx server-side error."""

    def __init__(self, message: str, status_code: int = 500) -> None:
        super().__init__(message, retryable=True)
        self.status_code = status_code


class ConnectorPayloadError(ConnectorError):
    """Malformed response body, unexpected format, or unparseable JSON/XML."""

    def __init__(self, message: str) -> None:
        super().__init__(message, retryable=False)
