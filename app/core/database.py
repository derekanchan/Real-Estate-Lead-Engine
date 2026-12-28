from __future__ import annotations

import ssl
import time
from collections.abc import Callable
from typing import TypeVar

import httpx
from supabase import Client, ClientOptions, create_client

from app.core.config import DatabaseSettings

_T = TypeVar("_T")

_TRANSIENT_MESSAGE_MARKERS = (
    "10060",
    "10054",
    "10053",
    "timed out",
    "connecttimeout",
    "readtimeout",
    "connection reset",
    "remote protocol error",
    "server disconnected",
    "temporarily unavailable",
)

_SSL_CONTEXT: ssl.SSLContext | None = None


def _get_ssl_context() -> ssl.SSLContext:
    """Lazily initialize and reuse a default SSLContext so per-request clients skip reloading CA bundles."""
    global _SSL_CONTEXT
    if _SSL_CONTEXT is None:
        _SSL_CONTEXT = ssl.create_default_context()
    return _SSL_CONTEXT


def _build_supabase_httpx_client() -> httpx.Client:
    """Build a short-connect, HTTP/1.1-only httpx client without stale keep-alive reuse."""
    transport = httpx.HTTPTransport(
        verify=_get_ssl_context(),
        http1=True,
        http2=False,
        limits=httpx.Limits(max_keepalive_connections=0),
        retries=3,
    )
    return httpx.Client(
        timeout=httpx.Timeout(timeout=20.0, connect=5.0),
        transport=transport,
        follow_redirects=True,
    )


def _is_transient_transport_error(exc: Exception) -> bool:
    """Return True for transient socket/HTTP transport timeouts and resets that are safe to retry."""
    if isinstance(exc, (httpx.TimeoutException, httpx.NetworkError, TimeoutError)):
        return True
    if isinstance(exc, OSError):
        winerror = getattr(exc, "winerror", None)
        if winerror in (10053, 10054, 10060):
            return True
    msg = str(exc).lower()
    return any(marker in msg for marker in _TRANSIENT_MESSAGE_MARKERS)


def execute_with_retry(
    operation: Callable[[], _T],
    *,
    max_attempts: int = 3,
    base_delay: float = 0.25,
) -> _T:
    """Execute a synchronous Supabase query with bounded exponential backoff on transient transport errors."""
    attempts = max(1, max_attempts)
    for attempt in range(1, attempts + 1):
        try:
            return operation()
        except Exception as exc:
            if attempt >= attempts or not _is_transient_transport_error(exc):
                raise
            time.sleep(base_delay * (2 ** (attempt - 1)))
    raise RuntimeError("execute_with_retry exhausted attempts unexpectedly")


def get_supabase_client(settings: DatabaseSettings | None = None) -> Client:
    """
    Construct and return a Supabase Client instance.

    If settings are not explicitly passed, loads them from environment variables
    via DatabaseSettings.from_env().

    Configures HTTP/1.1 with a bounded 5s connect timeout, transport-level connect
    retries, and disabled keep-alive pooling to avoid stale Windows sockets
    across FastAPI worker threads.
    """
    if settings is None:
        settings = DatabaseSettings.from_env()

    options = ClientOptions(
        httpx_client=_build_supabase_httpx_client(),
    )
    return create_client(settings.supabase_url, settings.supabase_key, options=options)
