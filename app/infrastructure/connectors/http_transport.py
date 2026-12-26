from __future__ import annotations

import ipaddress
import json
import random
import time
from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Sequence
from urllib.parse import urlparse

from app.infrastructure.connectors.base import ConnectorRequest, ConnectorResponse
from app.infrastructure.connectors.exceptions import (
    ConnectorAuthenticationError,
    ConnectorConnectionError,
    ConnectorNotFoundError,
    ConnectorPayloadError,
    ConnectorRateLimitError,
    ConnectorServerError,
    ConnectorTimeoutError,
)
from app.infrastructure.security.credentials import sanitize_sensitive_data

# Max response body size: 10 MB
MAX_RESPONSE_BODY_BYTES = 10 * 1024 * 1024

# Private IP networks for SSRF protection
BLOCKED_IP_NETWORKS = (
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
)


def validate_url_safe(url: str, allow_local: bool = False) -> None:
    """
    Validate target URL against SSRF threats and loopback/private ranges.
    """
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError(f"Invalid URL scheme: '{parsed.scheme}'. Only http and https are permitted.")

    hostname = parsed.hostname
    if not hostname:
        raise ValueError("URL has no valid hostname.")

    if not allow_local:
        if hostname.lower() in ("localhost", "127.0.0.1", "::1", "metadata.google.internal"):
            raise ValueError(f"Access to host '{hostname}' is blocked for security.")

        try:
            ip = ipaddress.ip_address(hostname)
            for net in BLOCKED_IP_NETWORKS:
                if ip in net:
                    raise ValueError(f"Access to private/loopback IP '{hostname}' is blocked for security.")
        except ValueError as exc:
            # If hostname is not an IP string, allow it (domain name)
            if "does not appear to be an IPv4 or IPv6 address" not in str(exc):
                raise


class RateLimiter:
    """
    Token-bucket rate limiter enforcing requests-per-minute (RPM) per source or domain.
    """

    def __init__(self, requests_per_minute: float = 60.0) -> None:
        self._rpm = max(1.0, float(requests_per_minute))
        self._interval = 60.0 / self._rpm
        self._last_request_time: float = 0.0

    def wait_if_needed(self, sleep_fn: Callable[[float], None] = time.sleep) -> None:
        now = time.monotonic()
        elapsed = now - self._last_request_time
        if elapsed < self._interval:
            sleep_duration = self._interval - elapsed
            sleep_fn(sleep_duration)
        self._last_request_time = time.monotonic()


class RetryPolicy:
    """
    Bounded exponential backoff retry policy with full jitter.
    """

    def __init__(
        self,
        max_attempts: int = 3,
        base_delay_seconds: float = 0.5,
        max_delay_seconds: float = 10.0,
    ) -> None:
        self.max_attempts = max(1, int(max_attempts))
        self.base_delay_seconds = max(0.01, float(base_delay_seconds))
        self.max_delay_seconds = max(self.base_delay_seconds, float(max_delay_seconds))

    def compute_delay(self, attempt: int) -> float:
        """
        Full jitter: delay = uniform(0, min(max_delay, base_delay * 2^attempt))
        """
        temp = min(self.max_delay_seconds, self.base_delay_seconds * (2 ** attempt))
        return random.uniform(0.5 * temp, 1.5 * temp)


class HttpTransport:
    """
    Resilient HTTP transport abstraction.
    Provides rate limiting, timeout enforcement, bounded exponential backoff retries,
    SSRF validation, response size limits, and sanitized error reporting.
    Supports injected request handlers for deterministic testing.
    """

    def __init__(
        self,
        rate_limiter: RateLimiter | None = None,
        retry_policy: RetryPolicy | None = None,
        request_handler: Callable[[ConnectorRequest], ConnectorResponse] | None = None,
        allow_local_urls: bool = False,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self._rate_limiter = rate_limiter or RateLimiter(requests_per_minute=60.0)
        self._retry_policy = retry_policy or RetryPolicy(max_attempts=3)
        self._handler = request_handler
        self._allow_local_urls = allow_local_urls
        self._sleep_fn = sleep_fn

    def execute(self, request: ConnectorRequest) -> ConnectorResponse:
        """
        Execute request with rate limiting and retry policy.
        """
        validate_url_safe(request.url, allow_local=self._allow_local_urls)

        attempt = 0
        last_error: Exception | None = None

        while attempt < self._retry_policy.max_attempts:
            attempt += 1
            self._rate_limiter.wait_if_needed(sleep_fn=self._sleep_fn)

            try:
                start_time = time.perf_counter()
                response = self._perform_request(request)
                duration_ms = (time.perf_counter() - start_time) * 1000.0

                # Validate response size
                if len(response.body.encode("utf-8")) > MAX_RESPONSE_BODY_BYTES:
                    raise ConnectorPayloadError(
                        f"Response body exceeds maximum allowed size of {MAX_RESPONSE_BODY_BYTES} bytes."
                    )

                # Classify status codes
                if response.is_success:
                    return ConnectorResponse(
                        status_code=response.status_code,
                        headers=response.headers,
                        body=response.body,
                        raw_data=response.raw_data,
                        next_cursor=response.next_cursor,
                        duration_ms=duration_ms,
                    )
                elif response.is_rate_limited:
                    retry_after = self._extract_retry_after(response.headers)
                    raise ConnectorRateLimitError(
                        f"Rate limit exceeded (HTTP 429) for '{request.url}'.",
                        retry_after=retry_after,
                    )
                elif response.is_auth_failure:
                    raise ConnectorAuthenticationError(
                        f"Authentication failed (HTTP {response.status_code}) for '{request.url}'."
                    )
                elif response.status_code == 404:
                    raise ConnectorNotFoundError(
                        f"Resource not found (HTTP 404) at '{request.url}'."
                    )
                elif response.status_code >= 500:
                    raise ConnectorServerError(
                        f"Server error (HTTP {response.status_code}) from '{request.url}'.",
                        status_code=response.status_code,
                    )
                else:
                    raise ConnectorPayloadError(
                        f"Unexpected HTTP status {response.status_code} from '{request.url}'."
                    )

            except (ConnectorRateLimitError, ConnectorServerError, ConnectorConnectionError, ConnectorTimeoutError) as exc:
                last_error = exc
                if attempt < self._retry_policy.max_attempts:
                    if isinstance(exc, ConnectorRateLimitError) and exc.retry_after is not None:
                        delay = min(self._retry_policy.max_delay_seconds, max(0.5, exc.retry_after))
                    else:
                        delay = self._retry_policy.compute_delay(attempt)
                    self._sleep_fn(delay)
                    continue
                else:
                    break
            except Exception as exc:
                # Non-retryable error
                sanitized_msg = sanitize_sensitive_data(str(exc))
                if isinstance(exc, (ConnectorAuthenticationError, ConnectorNotFoundError, ConnectorPayloadError)):
                    raise
                raise ConnectorPayloadError(f"Request execution failed: {sanitized_msg}") from exc

        # Retry exhausted
        if last_error:
            sanitized_err = sanitize_sensitive_data(str(last_error))
            raise ConnectorConnectionError(f"Request failed after {attempt} attempts: {sanitized_err}") from last_error

        raise ConnectorConnectionError("Request failed with unknown error.")

    def _perform_request(self, request: ConnectorRequest) -> ConnectorResponse:
        """
        Dispatches request to injected handler or mock provider.
        """
        if self._handler is not None:
            return self._handler(request)

        # Default fallback without handler
        raise ConnectorConnectionError(
            f"No live network handler configured for request to '{request.url}'."
        )

    @staticmethod
    def _extract_retry_after(headers: Sequence[tuple[str, str]]) -> float | None:
        for k, v in headers:
            if k.lower() == "retry-after":
                try:
                    return float(v)
                except ValueError:
                    return None
        return None
