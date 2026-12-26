import pytest
from supabase import Client

from app.core.config import ConfigurationError, DatabaseSettings
from app.core.database import get_supabase_client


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
