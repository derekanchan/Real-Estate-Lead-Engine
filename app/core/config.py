from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
load_dotenv(PROJECT_ROOT / ".env")


class ConfigurationError(Exception):
    """Raised when application configuration is missing or invalid."""

    pass


@dataclass(frozen=True, slots=True)
class DatabaseSettings:
    """Database configuration for Supabase integration."""

    supabase_url: str
    supabase_key: str

    @classmethod
    def from_env(cls) -> DatabaseSettings:
        """
        Load DatabaseSettings from environment variables.

        Prioritizes SUPABASE_SERVICE_ROLE_KEY for server-side backend operations,
        falling back to SUPABASE_KEY.
        """
        load_dotenv(PROJECT_ROOT / ".env")
        supabase_url = os.getenv("SUPABASE_URL", "").strip()
        supabase_key = (
            os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
            or os.getenv("SUPABASE_KEY", "").strip()
        )

        if not supabase_url:
            raise ConfigurationError(
                "Missing required environment variable: SUPABASE_URL"
            )
        if not supabase_key:
            raise ConfigurationError(
                "Missing required environment variable: SUPABASE_KEY (or SUPABASE_SERVICE_ROLE_KEY)"
            )

        return cls(
            supabase_url=supabase_url,
            supabase_key=supabase_key,
        )


@dataclass(frozen=True, slots=True)
class ProfileSettings:
    """Configuration for selecting the active market YAML profile."""

    active_profile: str = "us_real_estate"

    @classmethod
    def from_env(cls) -> ProfileSettings:
        load_dotenv(PROJECT_ROOT / ".env")
        active = os.getenv("ACTIVE_PROFILE", "").strip() or "us_real_estate"
        return cls(active_profile=active)
