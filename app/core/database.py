from __future__ import annotations

from supabase import Client, create_client

from app.core.config import DatabaseSettings


def get_supabase_client(settings: DatabaseSettings | None = None) -> Client:
    """
    Construct and return a Supabase Client instance.

    If settings are not explicitly passed, loads them from environment variables
    via DatabaseSettings.from_env().

    Does not open or maintain persistent network connections upon module import.
    """
    if settings is None:
        settings = DatabaseSettings.from_env()

    return create_client(settings.supabase_url, settings.supabase_key)
