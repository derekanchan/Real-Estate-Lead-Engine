import httpx
import pytest
from supabase import Client

from app.core.config import ConfigurationError, DatabaseSettings
from app.core.database import execute_with_retry, get_supabase_client


@pytest.fixture(autouse=True)
def _disable_dotenv_loading(monkeypatch):
    """Prevent DatabaseSettings.from_env() from re-loading .env on disk during unit tests."""
    monkeypatch.setattr("app.core.config.load_dotenv", lambda *args, **kwargs: False)


def test_database_settings_from_env_valid(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_KEY", "test-anon-key")
    monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY", raising=False)

    settings = DatabaseSettings.from_env()

    assert settings.supabase_url == "https://example.supabase.co"
    assert settings.supabase_key == "test-anon-key"


def test_database_settings_service_role_key_priority(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_KEY", "test-anon-key")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "test-service-role-key")

    settings = DatabaseSettings.from_env()

    assert settings.supabase_url == "https://example.supabase.co"
    assert settings.supabase_key == "test-service-role-key"


def test_database_settings_missing_url(monkeypatch):
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.setenv("SUPABASE_KEY", "test-key")

    with pytest.raises(ConfigurationError, match="Missing required environment variable: SUPABASE_URL"):
        DatabaseSettings.from_env()


def test_database_settings_missing_key(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.delenv("SUPABASE_KEY", raising=False)
    monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY", raising=False)

    with pytest.raises(ConfigurationError, match="Missing required environment variable: SUPABASE_KEY"):
        DatabaseSettings.from_env()


def test_get_supabase_client_instantiation():
    settings = DatabaseSettings(
        supabase_url="https://example.supabase.co",
        supabase_key="mock-api-key",
    )

    client = get_supabase_client(settings)

    assert isinstance(client, Client)
    assert str(client.supabase_url).rstrip("/") == "https://example.supabase.co"
    assert client.supabase_key == "mock-api-key"


def test_get_supabase_client_uses_env(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://env-example.supabase.co")
    monkeypatch.setenv("SUPABASE_KEY", "env-mock-key")
    monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY", raising=False)

    client = get_supabase_client()

    assert isinstance(client, Client)
    assert str(client.supabase_url).rstrip("/") == "https://env-example.supabase.co"
    assert client.supabase_key == "env-mock-key"


def test_get_supabase_client_configures_http11_and_no_keepalive():
    settings = DatabaseSettings(
        supabase_url="https://example.supabase.co",
        supabase_key="mock-api-key",
    )

    client = get_supabase_client(settings)
    httpx_client = client.options.httpx_client

    assert httpx_client is not None
    assert getattr(client.options, "postgrest_client_retry", True) is True
    assert httpx_client.timeout.connect == 5.0
    assert httpx_client.timeout.read == 20.0
    assert httpx_client._transport._pool._http2 is False
    assert httpx_client._transport._pool._max_keepalive_connections == 0
    assert httpx_client._transport._pool._retries == 3


def test_execute_with_retry_retries_transient_winerror_10060(monkeypatch):
    monkeypatch.setattr("app.core.database.time.sleep", lambda _s: None)
    attempts = 0

    def flaky_query():
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise httpx.ConnectTimeout("[WinError 10060] Connection attempt failed")
        return "ok"

    assert execute_with_retry(flaky_query, max_attempts=3, base_delay=0.01) == "ok"
    assert attempts == 3


def test_execute_with_retry_does_not_retry_non_transient_errors(monkeypatch):
    monkeypatch.setattr("app.core.database.time.sleep", lambda _s: None)
    attempts = 0

    def non_transient_query():
        nonlocal attempts
        attempts += 1
        raise ValueError("invalid uuid syntax")

    with pytest.raises(ValueError, match="invalid uuid syntax"):
        execute_with_retry(non_transient_query, max_attempts=3, base_delay=0.01)
    assert attempts == 1
