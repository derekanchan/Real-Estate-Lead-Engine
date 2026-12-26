from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import MagicMock
import pytest

from app.domain.application_scope import ApplicationScope
from app.domain.opportunity_intake import (
    IntakeStatus,
    OpportunityIntakeResult,
    SourceOpportunityPayload,
)
from app.domain.opportunity_intake_result import IntakePipelineBatchSummary
from app.domain.raw_document import SourceType
from app.domain.source_adapter import SourceAdapterConfig
from app.domain.source_registry import (
    AdapterStatus,
    SourceAcquisitionCheckpoint,
    SourceRegistration,
)
from app.repositories.exceptions import RepositoryError
from app.repositories.source_registry_repository import SourceRegistryRepository
from app.services.controlled_opportunity_acquisition import (
    ControlledOpportunityAcquisitionService,
)
from app.services.source_adapters.company_careers import CompanyCareersSourceAdapter
from app.services.source_registry import SourceRegistry


from app.domain.source_adapter import SourceAdapterResult


class DummyAdapter:
    def __init__(self, name: str, source_type: SourceType = SourceType.COMPANY_WEBSITE, payloads=None) -> None:
        self._name = name
        self._source_type = source_type
        self._payloads = payloads or []
        self._config = SourceAdapterConfig(source_name=name, source_type=source_type)

    @property
    def source_name(self) -> str:
        return self._name

    @property
    def source_type(self) -> SourceType:
        return self._source_type

    @property
    def adapter_version(self) -> str:
        return "1.0.0"

    def fetch_opportunities(self, since: datetime | None = None, limit: int | None = None):
        return tuple(self._payloads)

    def fetch_with_result(self, since: datetime | None = None, limit: int | None = None) -> SourceAdapterResult:
        return SourceAdapterResult(
            source_name=self.source_name,
            source_type=self.source_type,
            adapter_version=self.adapter_version,
            status=IntakeStatus.SUCCESS,
            payloads=tuple(self._payloads),
        )


# ======================================================================
# Unit Tests for SourceRegistryRepository
# ======================================================================

def test_save_and_get_registration():
    mock_client = MagicMock()
    repo = SourceRegistryRepository(client=mock_client)

    now = datetime(2026, 8, 21, 12, 0, 0, tzinfo=timezone.utc)
    reg = SourceRegistration(
        source_name="greenhouse_openai",
        source_type=SourceType.COMPANY_WEBSITE,
        adapter_version="1.2.0",
        status=AdapterStatus.ENABLED,
        enabled=True,
        metadata={"board_token": "openai", "timeout": 30},
        registered_at=now,
    )

    mock_client.table.return_value.upsert.return_value.execute.return_value.data = [
        {
            "source_name": "greenhouse_openai",
            "source_type": "company_website",
            "adapter_version": "1.2.0",
            "enabled": True,
            "configuration_status": "enabled",
            "operational_health": "unavailable",
            "metadata": {"board_token": "openai", "timeout": 30},
            "registered_at": now.isoformat(),
            "updated_at": now.isoformat(),
        }
    ]

    saved = repo.save_registration(reg)
    assert saved.source_name == "greenhouse_openai"
    assert saved.source_type == SourceType.COMPANY_WEBSITE
    assert saved.adapter_version == "1.2.0"
    assert saved.enabled is True
    assert dict(saved.metadata) == {"board_token": "openai", "timeout": 30}

    # Test get
    mock_client.table.return_value.select.return_value.eq.return_value.execute.return_value.data = [
        {
            "source_name": "greenhouse_openai",
            "source_type": "company_website",
            "adapter_version": "1.2.0",
            "enabled": True,
            "configuration_status": "enabled",
            "operational_health": "unavailable",
            "metadata": {"board_token": "openai", "timeout": 30},
            "registered_at": now.isoformat(),
            "updated_at": now.isoformat(),
        }
    ]

    fetched = repo.get_registration("greenhouse_openai")
    assert fetched is not None
    assert fetched.source_name == "greenhouse_openai"
    assert fetched.enabled is True


def test_get_registration_not_found():
    mock_client = MagicMock()
    mock_client.table.return_value.select.return_value.eq.return_value.execute.return_value.data = []
    repo = SourceRegistryRepository(client=mock_client)

    assert repo.get_registration("nonexistent") is None


def test_list_registrations():
    mock_client = MagicMock()
    now = datetime(2026, 8, 21, 12, 0, 0, tzinfo=timezone.utc)
    mock_client.table.return_value.select.return_value.execute.return_value.data = [
        {
            "source_name": "greenhouse_openai",
            "source_type": "company_website",
            "adapter_version": "1.0.0",
            "enabled": True,
            "configuration_status": "enabled",
            "operational_health": "healthy",
            "metadata": {},
            "registered_at": now.isoformat(),
        },
        {
            "source_name": "linkedin_feed",
            "source_type": "linkedin",
            "adapter_version": "1.0.0",
            "enabled": False,
            "configuration_status": "disabled",
            "operational_health": "unavailable",
            "metadata": {},
            "registered_at": now.isoformat(),
        },
    ]

    repo = SourceRegistryRepository(client=mock_client)
    registrations = repo.list_registrations()
    assert len(registrations) == 2
    assert registrations[0].source_name == "greenhouse_openai"
    assert registrations[0].status == AdapterStatus.HEALTHY
    assert registrations[1].source_name == "linkedin_feed"
    assert registrations[1].enabled is False


def test_update_status():
    mock_client = MagicMock()
    now = datetime(2026, 8, 21, 12, 0, 0, tzinfo=timezone.utc)
    mock_client.table.return_value.update.return_value.eq.return_value.execute.return_value.data = [
        {
            "source_name": "greenhouse_openai",
            "source_type": "company_website",
            "adapter_version": "1.0.0",
            "enabled": True,
            "configuration_status": "enabled",
            "operational_health": "degraded",
            "metadata": {},
            "registered_at": now.isoformat(),
            "updated_at": now.isoformat(),
        }
    ]

    repo = SourceRegistryRepository(client=mock_client)
    updated = repo.update_status(
        source_name="greenhouse_openai",
        operational_health=AdapterStatus.DEGRADED,
        enabled=True,
    )
    assert updated.source_name == "greenhouse_openai"
    assert updated.status == AdapterStatus.DEGRADED
    assert updated.enabled is True


def test_delete_registration():
    mock_client = MagicMock()
    mock_client.table.return_value.delete.return_value.eq.return_value.execute.return_value.data = [
        {"source_name": "greenhouse_openai"}
    ]
    repo = SourceRegistryRepository(client=mock_client)
    assert repo.delete_registration("greenhouse_openai") is True

    mock_client.table.return_value.delete.return_value.eq.return_value.execute.return_value.data = []
    assert repo.delete_registration("nonexistent") is False


def test_save_and_get_checkpoint():
    mock_client = MagicMock()
    repo = SourceRegistryRepository(client=mock_client)

    succ_time = datetime(2026, 8, 21, 10, 0, 0, tzinfo=timezone.utc)
    att_time = datetime(2026, 8, 21, 10, 5, 0, tzinfo=timezone.utc)
    cp = SourceAcquisitionCheckpoint(
        source_name="greenhouse_stripe",
        last_successful_retrieval_at=succ_time,
        last_attempted_retrieval_at=att_time,
        cursor="cur_12345",
        records_retrieved_last_run=25,
    )

    mock_client.table.return_value.upsert.return_value.execute.return_value.data = [
        {
            "source_name": "greenhouse_stripe",
            "last_successful_retrieval_at": succ_time.isoformat(),
            "last_attempted_retrieval_at": att_time.isoformat(),
            "cursor": "cur_12345",
            "records_retrieved_last_run": 25,
            "updated_at": att_time.isoformat(),
        }
    ]

    saved = repo.save_checkpoint(cp)
    assert saved.source_name == "greenhouse_stripe"
    assert saved.last_successful_retrieval_at == succ_time
    assert saved.last_attempted_retrieval_at == att_time
    assert saved.cursor == "cur_12345"
    assert saved.records_retrieved_last_run == 25

    mock_client.table.return_value.select.return_value.eq.return_value.execute.return_value.data = [
        {
            "source_name": "greenhouse_stripe",
            "last_successful_retrieval_at": succ_time.isoformat(),
            "last_attempted_retrieval_at": att_time.isoformat(),
            "cursor": "cur_12345",
            "records_retrieved_last_run": 25,
            "updated_at": att_time.isoformat(),
        }
    ]

    fetched = repo.get_checkpoint("greenhouse_stripe")
    assert fetched is not None
    assert fetched.cursor == "cur_12345"


def test_repository_error_handling():
    mock_client = MagicMock()
    mock_client.table.side_effect = Exception("Connection lost to database")
    repo = SourceRegistryRepository(client=mock_client)

    with pytest.raises(RepositoryError, match="Database error"):
        repo.get_registration("any_source")

    with pytest.raises(RepositoryError, match="Database error"):
        repo.save_registration(
            SourceRegistration("test", SourceType.COMPANY_WEBSITE)
        )

    with pytest.raises(RepositoryError, match="Database error"):
        repo.save_checkpoint(
            SourceAcquisitionCheckpoint("test")
        )


# ======================================================================
# Integration Tests with SourceRegistry & Acquisition Service
# ======================================================================

def test_source_registry_hydration_on_startup():
    mock_client = MagicMock()
    now = datetime(2026, 8, 21, 12, 0, 0, tzinfo=timezone.utc)
    mock_client.table.return_value.select.return_value.execute.return_value.data = [
        {
            "source_name": "greenhouse_openai",
            "source_type": "company_website",
            "adapter_version": "1.0.0",
            "enabled": False,
            "configuration_status": "disabled",
            "operational_health": "healthy",
            "metadata": {"custom_key": "val"},
            "registered_at": now.isoformat(),
        }
    ]

    repo = SourceRegistryRepository(client=mock_client)
    registry = SourceRegistry(repository=repo)

    # In-memory registry hydrated with disabled status
    reg = registry.get_registration("greenhouse_openai")
    assert reg is not None
    assert reg.enabled is False
    assert reg.status == AdapterStatus.HEALTHY
    assert dict(reg.metadata) == {"custom_key": "val"}

    # Registering adapter preserves hydrated state (disabled)
    adapter = DummyAdapter("greenhouse_openai")
    registered = registry.register(adapter)
    assert registered.enabled is False
    assert registry.list_enabled() == ()


def test_source_registry_mutation_persists_to_repository():
    mock_client = MagicMock()
    mock_client.table.return_value.select.return_value.execute.return_value.data = []
    
    # Mock upsert return data
    mock_client.table.return_value.upsert.return_value.execute.return_value.data = [
        {
            "source_name": "company_acme",
            "source_type": "company_website",
            "adapter_version": "1.0.0",
            "enabled": True,
            "configuration_status": "enabled",
            "operational_health": "unavailable",
            "metadata": {},
            "registered_at": datetime.now(timezone.utc).isoformat(),
        }
    ]

    repo = SourceRegistryRepository(client=mock_client)
    registry = SourceRegistry(repository=repo)

    adapter = DummyAdapter("company_acme")
    registry.register(adapter)
    mock_client.table.return_value.upsert.assert_called()

    # Disable
    registry.disable("company_acme")
    assert mock_client.table.return_value.upsert.call_count == 2


def test_controlled_acquisition_persists_and_restores_checkpoints():
    mock_client = MagicMock()
    succ_time = datetime(2026, 8, 21, 9, 0, 0, tzinfo=timezone.utc)
    
    tables_data = {
        "source_registrations": [],
        "source_acquisition_checkpoints": [],
    }

    def mock_table(table_name):
        tbl = MagicMock()
        
        def mock_select(*args, **kwargs):
            sel = MagicMock()
            sel.execute.return_value.data = list(tables_data.get(table_name, []))
            
            def mock_eq(col, val):
                eq_mock = MagicMock()
                matched = [r for r in tables_data.get(table_name, []) if r.get(col) == val]
                eq_mock.execute.return_value.data = matched
                return eq_mock
                
            sel.eq.side_effect = mock_eq
            return sel

        def mock_upsert(payload):
            up = MagicMock()
            data_list = tables_data.setdefault(table_name, [])
            # Update or insert
            key = payload.get("source_name")
            found = False
            for i, item in enumerate(data_list):
                if item.get("source_name") == key:
                    data_list[i] = payload
                    found = True
                    break
            if not found:
                data_list.append(payload)
            up.execute.return_value.data = [payload]
            return up

        tbl.select.side_effect = mock_select
        tbl.upsert.side_effect = mock_upsert
        return tbl

    mock_client.table.side_effect = mock_table

    # Seed checkpoint in database
    tables_data["source_acquisition_checkpoints"].append({
        "source_name": "greenhouse_openai",
        "last_successful_retrieval_at": succ_time.isoformat(),
        "last_attempted_retrieval_at": succ_time.isoformat(),
        "cursor": None,
        "records_retrieved_last_run": 10,
        "updated_at": succ_time.isoformat(),
    })

    repo = SourceRegistryRepository(client=mock_client)
    registry = SourceRegistry(repository=repo)
    adapter = DummyAdapter("greenhouse_openai", payloads=[
        SourceOpportunityPayload(
            source_type=SourceType.COMPANY_WEBSITE,
            source_name="greenhouse_openai",
            raw_payload={
                "title": "Senior Backend Engineer",
                "company": "OpenAI",
                "raw_text": "Build high scale AI platforms in Python FastAPI",
            },
            external_id="job_1",
        )
    ])
    registry.register(adapter)

    service = ControlledOpportunityAcquisitionService(registry=registry, repository=repo)

    # Initial checkpoint restored from repo
    cp = service.get_checkpoint("greenhouse_openai")
    assert cp is not None
    assert cp.last_successful_retrieval_at == succ_time

    # Run acquisition
    scope = ApplicationScope()
    report = service.acquire_from_source("greenhouse_openai", scope=scope)

    assert report.is_successful is True
    assert report.checkpoint_advanced is True
    assert report.status == AdapterStatus.HEALTHY
    
    # Verify updated checkpoint saved to mock repo
    saved_cp = repo.get_checkpoint("greenhouse_openai")
    assert saved_cp is not None
    assert saved_cp.last_successful_retrieval_at > succ_time


def test_failed_acquisition_preserves_successful_checkpoint_in_repo():
    mock_client = MagicMock()
    succ_time = datetime(2026, 8, 21, 9, 0, 0, tzinfo=timezone.utc)
    
    tables_data = {
        "source_registrations": [],
        "source_acquisition_checkpoints": [{
            "source_name": "failing_source",
            "last_successful_retrieval_at": succ_time.isoformat(),
            "last_attempted_retrieval_at": succ_time.isoformat(),
            "cursor": None,
            "records_retrieved_last_run": 5,
            "updated_at": succ_time.isoformat(),
        }],
    }

    def mock_table(table_name):
        tbl = MagicMock()
        
        def mock_select(*args, **kwargs):
            sel = MagicMock()
            sel.execute.return_value.data = list(tables_data.get(table_name, []))
            
            def mock_eq(col, val):
                eq_mock = MagicMock()
                matched = [r for r in tables_data.get(table_name, []) if r.get(col) == val]
                eq_mock.execute.return_value.data = matched
                return eq_mock
                
            sel.eq.side_effect = mock_eq
            return sel

        def mock_upsert(payload):
            up = MagicMock()
            data_list = tables_data.setdefault(table_name, [])
            key = payload.get("source_name")
            found = False
            for i, item in enumerate(data_list):
                if item.get("source_name") == key:
                    data_list[i] = payload
                    found = True
                    break
            if not found:
                data_list.append(payload)
            up.execute.return_value.data = [payload]
            return up

        tbl.select.side_effect = mock_select
        tbl.upsert.side_effect = mock_upsert
        return tbl

    mock_client.table.side_effect = mock_table

    repo = SourceRegistryRepository(client=mock_client)
    registry = SourceRegistry(repository=repo)
    
    # Adapter returning invalid item causing UNAVAILABLE
    adapter = DummyAdapter("failing_source", payloads=[
        SourceOpportunityPayload(
            source_type=SourceType.COMPANY_WEBSITE,
            source_name="failing_source",
            raw_payload={},  # Empty payload -> invalid
            external_id=None,
        )
    ])
    registry.register(adapter)

    service = ControlledOpportunityAcquisitionService(registry=registry, repository=repo)
    scope = ApplicationScope()
    report = service.acquire_from_source("failing_source", scope=scope)

    assert report.status == AdapterStatus.UNAVAILABLE
    assert report.checkpoint_advanced is False
    assert report.checkpoint.last_successful_retrieval_at == succ_time
    assert report.checkpoint.last_attempted_retrieval_at is not None
    assert report.checkpoint.last_attempted_retrieval_at > succ_time
