from __future__ import annotations

import logging
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import MagicMock, patch
import pytest

import app.core.config as config_mod
import app.worker as worker
from app.core.config import DatabaseSettings
from app.domain.source_registry import SourceRegistration, AdapterStatus
from app.domain.raw_document import SourceType
from app.repositories.exceptions import RepositoryError


def test_dotenv_path_anchoring(monkeypatch):
    """Ensure DatabaseSettings loads .env even when CWD is an arbitrary foreign directory."""
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_KEY", raising=False)
    monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY", raising=False)
    with tempfile.TemporaryDirectory() as proj_dir, tempfile.TemporaryDirectory() as cwd_dir:
        (Path(proj_dir) / ".env").write_text(
            "SUPABASE_URL=https://example.supabase.co\nSUPABASE_KEY=test-anon-key-123456\n",
            encoding="utf-8",
        )
        monkeypatch.setattr(config_mod, "PROJECT_ROOT", Path(proj_dir))
        original_cwd = os.getcwd()
        try:
            os.chdir(cwd_dir)
            settings = DatabaseSettings.from_env()
            assert settings.supabase_url == "https://example.supabase.co"
            assert settings.supabase_key == "test-anon-key-123456"
        finally:
            os.chdir(original_cwd)


def test_startup_retry_recovers_after_transient_failure(monkeypatch):
    """Ensure worker startup retries upon transient network failure and recovers without Supabase writes."""
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_KEY", "test-key-1234567890")
    monkeypatch.setattr(worker, "INIT_RETRY_DELAY_SECONDS", 0.01)
    monkeypatch.setattr(worker, "MAX_INIT_ATTEMPTS", 3)
    monkeypatch.setattr(worker, "_running", True)

    attempt_counter = 0

    def mock_source_registry_init(self, repository=None):
        nonlocal attempt_counter
        attempt_counter += 1
        if attempt_counter == 1:
            raise RepositoryError("Simulated DNS / network connection failure on boot")
        # On success, populate dummy registrations to prevent live Supabase writes
        self._adapters = {}
        self._registrations = {
            "greenhouse_cloudflare": MagicMock(spec=SourceRegistration),
            "lever_leverdemo": MagicMock(spec=SourceRegistration),
            "ashby_linear": MagicMock(spec=SourceRegistration),
        }
        self._repository = MagicMock()
        # Stop worker after initialization to prevent continuous polling loop
        worker._running = False

    mock_db_client = MagicMock()
    mock_reg = MagicMock(spec=SourceRegistration)

    with patch("app.worker.get_supabase_client", return_value=mock_db_client), \
         patch("app.worker.SourceRegistry.__init__", mock_source_registry_init), \
         patch.object(worker.SourceProvisioningService, "provision_source", return_value=mock_reg), \
         patch("app.worker.load_all_identities", return_value=[]), \
         patch.object(worker.logger, "warning") as mock_warning, \
         patch.object(worker.logger, "info") as mock_info:

        worker.run_production_worker()

        assert attempt_counter == 2
        # Verify retry warning was logged with formatted message
        formatted_warnings = [c[0][0] % c[0][1:] for c in mock_warning.call_args_list]
        assert any("Worker initialization attempt 1/3 failed" in msg for msg in formatted_warnings)
        # Verify success log was reached
        info_calls = [c[0][0] for c in mock_info.call_args_list]
        assert any("Worker initialization complete" in msg for msg in info_calls)


def test_startup_retry_exhaustion_logs_traceback_and_exits(monkeypatch):
    """Ensure worker startup terminates cleanly with traceback after MAX_INIT_ATTEMPTS without infinite looping."""
    monkeypatch.setattr(worker, "INIT_RETRY_DELAY_SECONDS", 0.01)
    monkeypatch.setattr(worker, "MAX_INIT_ATTEMPTS", 3)
    monkeypatch.setattr(worker, "_running", True)

    with patch("app.worker.get_supabase_client", side_effect=RepositoryError("Permanent database outage")), \
         patch.object(worker.logger, "error") as mock_error:

        worker.run_production_worker()

        # Should log error with exc_info=True
        assert mock_error.called
        call_args, call_kwargs = mock_error.call_args
        formatted_message = call_args[0] % call_args[1:]
        assert "Worker initialization failed permanently after 3 attempt(s)" in formatted_message
        assert call_kwargs.get("exc_info") is True


def test_startup_retry_respects_shutdown_signal_during_backoff(monkeypatch):
    """Ensure that setting _running = False during backoff aborts retry immediately."""
    monkeypatch.setattr(worker, "INIT_RETRY_DELAY_SECONDS", 5.0)
    monkeypatch.setattr(worker, "MAX_INIT_ATTEMPTS", 5)
    monkeypatch.setattr(worker, "_running", True)

    def mock_time_sleep(duration):
        # Simulate signal arriving during first sleep
        worker._running = False

    with patch("app.worker.get_supabase_client", side_effect=RepositoryError("Network not ready")), \
         patch("time.sleep", side_effect=mock_time_sleep), \
         patch.object(worker.logger, "warning") as mock_warning:

        worker.run_production_worker()

        # Should have attempted only once before signal interrupted it
        assert mock_warning.call_count == 1
        assert worker._running is False


def test_unhandled_exception_hook(monkeypatch):
    """Ensure top-level sys.excepthook logs CRITICAL with full traceback."""
    with patch.object(worker.logger, "critical") as mock_critical, \
         patch.object(sys, "__excepthook__") as mock_sys_hook:

        fake_exc = RuntimeError("Simulated crash")
        worker._unhandled_exception_handler(RuntimeError, fake_exc, None)

        assert mock_critical.called
        assert "Unhandled exception terminated worker process" in mock_critical.call_args[0][0]
        assert mock_sys_hook.called


def test_startup_transient_dns_retries_past_max_attempts_with_exponential_backoff(monkeypatch):
    """Transient getaddrinfo/socket failures must retry past MAX_INIT_ATTEMPTS with capped exponential backoff."""
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_KEY", "test-key-1234567890")
    monkeypatch.setattr(worker, "INIT_RETRY_DELAY_SECONDS", 0.5)
    monkeypatch.setattr(worker, "MAX_INIT_RETRY_DELAY_SECONDS", 4.0)
    monkeypatch.setattr(worker, "MAX_INIT_ATTEMPTS", 2)
    monkeypatch.setattr(worker, "_running", True)

    attempt_counter = 0
    sleep_calls: list[float] = []

    def mock_sleep(duration: float) -> None:
        sleep_calls.append(duration)

    def mock_source_registry_init(self, repository=None):
        nonlocal attempt_counter
        attempt_counter += 1
        if attempt_counter <= 4:
            raise RepositoryError(
                "Database error while listing SourceRegistrations: [Errno 11001] getaddrinfo failed"
            )
        self._adapters = {}
        self._registrations = {
            "greenhouse_cloudflare": MagicMock(spec=SourceRegistration),
            "lever_leverdemo": MagicMock(spec=SourceRegistration),
            "ashby_linear": MagicMock(spec=SourceRegistration),
        }
        self._repository = MagicMock()
        worker._running = False

    with patch("app.worker.get_supabase_client", return_value=MagicMock()), \
         patch("app.worker.SourceRegistry.__init__", mock_source_registry_init), \
         patch.object(worker.SourceProvisioningService, "provision_source", return_value=MagicMock(spec=SourceRegistration)), \
         patch("app.worker.load_all_identities", return_value=[]), \
         patch("time.sleep", side_effect=mock_sleep), \
         patch.object(worker.logger, "error") as mock_error:

        worker.run_production_worker()

        assert attempt_counter == 5
        assert mock_error.call_count == 0
        # 4 backoffs: 0.5s, 1.0s (1 chunk), 2.0s (2x1.0s), 4.0s (4x1.0s capped)
        assert sleep_calls == [0.5, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0]
