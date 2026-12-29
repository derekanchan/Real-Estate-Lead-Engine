from __future__ import annotations

import os


def pytest_configure() -> None:
    """Provide safe placeholder env vars in .env-free checkouts for FastAPI TestClient DI."""
    os.environ.setdefault("SUPABASE_URL", "https://test-project.supabase.co")
    os.environ.setdefault("SUPABASE_KEY", "test-key")
