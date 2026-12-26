from __future__ import annotations

import pytest

from app.domain.raw_document import SourceType
from app.domain.source_registry import AdapterStatus
from app.infrastructure.connectors.ashby import AshbyConnector
from app.infrastructure.connectors.base import ConnectorResponse
from app.infrastructure.connectors.feed_connector import RssFeedConnector
from app.infrastructure.connectors.greenhouse import GreenhouseConnector
from app.infrastructure.connectors.http_transport import HttpTransport
from app.infrastructure.connectors.lever import LeverConnector
from app.infrastructure.connectors.structured_connector import StructuredApiConnector
from app.infrastructure.security.credentials import InMemoryCredentialProvider
from app.services.source_adapters.company_careers import CompanyCareersSourceAdapter
from app.services.source_adapters.feed import FeedSourceAdapter
from app.services.source_adapters.manual import ManualOpportunitySourceAdapter
from app.services.source_adapters.structured_api import StructuredApiSourceAdapter
from app.services.source_provisioning import (
    SourceAdapterFactory,
    SourceProvisioningConfig,
    SourceProvisioningService,
)
from app.services.source_registry import SourceRegistry


def _dummy_handler(req) -> ConnectorResponse:
    return ConnectorResponse(status_code=200, body="[]", raw_data=[])


def test_factory_creates_greenhouse_adapter() -> None:
    factory = SourceAdapterFactory()
    transport = HttpTransport(request_handler=_dummy_handler, allow_local_urls=True)
    cred_provider = InMemoryCredentialProvider({"GREENHOUSE_SECRET": "token_123"})

    config = SourceProvisioningConfig(
        source_name="greenhouse_stripe",
        source_type=SourceType.COMPANY_WEBSITE,
        connector_type="greenhouse",
        endpoint="stripe",
        secret_name="GREENHOUSE_SECRET",
    )

    adapter = factory.create_adapter(config, transport=transport, credential_provider=cred_provider)
    assert isinstance(adapter, CompanyCareersSourceAdapter)
    assert adapter.source_name == "greenhouse_stripe"
    assert isinstance(getattr(adapter, "_connector"), GreenhouseConnector)


def test_factory_creates_lever_adapter() -> None:
    factory = SourceAdapterFactory()
    transport = HttpTransport(request_handler=_dummy_handler, allow_local_urls=True)

    config = SourceProvisioningConfig(
        source_name="lever_netflix",
        source_type=SourceType.COMPANY_WEBSITE,
        connector_type="lever",
        endpoint="netflix",
    )

    adapter = factory.create_adapter(config, transport=transport)
    assert isinstance(adapter, CompanyCareersSourceAdapter)
    assert isinstance(getattr(adapter, "_connector"), LeverConnector)


def test_factory_creates_ashby_adapter() -> None:
    factory = SourceAdapterFactory()
    transport = HttpTransport(request_handler=_dummy_handler, allow_local_urls=True)

    config = SourceProvisioningConfig(
        source_name="ashby_anthropic",
        source_type=SourceType.COMPANY_WEBSITE,
        connector_type="ashby",
        endpoint="anthropic",
    )

    adapter = factory.create_adapter(config, transport=transport)
    assert isinstance(adapter, CompanyCareersSourceAdapter)
    assert isinstance(getattr(adapter, "_connector"), AshbyConnector)


def test_factory_creates_feed_adapter() -> None:
    factory = SourceAdapterFactory()
    transport = HttpTransport(request_handler=_dummy_handler, allow_local_urls=True)

    config = SourceProvisioningConfig(
        source_name="tech_feed",
        source_type=SourceType.COMPANY_WEBSITE,
        connector_type="rss",
        endpoint="https://example.com/rss.xml",
    )

    adapter = factory.create_adapter(config, transport=transport)
    assert isinstance(adapter, FeedSourceAdapter)
    assert isinstance(getattr(adapter, "_connector"), RssFeedConnector)


def test_factory_creates_structured_api_adapter() -> None:
    factory = SourceAdapterFactory()
    transport = HttpTransport(request_handler=_dummy_handler, allow_local_urls=True)

    config = SourceProvisioningConfig(
        source_name="custom_api",
        source_type=SourceType.COMPANY_WEBSITE,
        connector_type="structured_api",
        endpoint="https://api.example.com/jobs",
        items_path="data.jobs",
        next_cursor_path="data.next_token",
    )

    adapter = factory.create_adapter(config, transport=transport)
    assert isinstance(adapter, StructuredApiSourceAdapter)
    assert isinstance(getattr(adapter, "_connector"), StructuredApiConnector)


def test_factory_creates_manual_adapter() -> None:
    factory = SourceAdapterFactory()
    config = SourceProvisioningConfig(
        source_name="manual_source",
        source_type=SourceType.MANUAL,
        connector_type="manual",
    )

    adapter = factory.create_adapter(config)
    assert isinstance(adapter, ManualOpportunitySourceAdapter)


def test_factory_unsupported_connector_raises() -> None:
    factory = SourceAdapterFactory()
    config = SourceProvisioningConfig(
        source_name="invalid_source",
        source_type=SourceType.COMPANY_WEBSITE,
        connector_type="unknown_unsupported",
    )

    with pytest.raises(ValueError, match="Unsupported connector_type"):
        factory.create_adapter(config)


def test_provisioning_service_registers_and_initializes_state() -> None:
    registry = SourceRegistry()
    transport = HttpTransport(request_handler=_dummy_handler, allow_local_urls=True)
    service = SourceProvisioningService(registry=registry, default_transport=transport)

    cfg1 = SourceProvisioningConfig(
        source_name="src_enabled",
        source_type=SourceType.COMPANY_WEBSITE,
        connector_type="greenhouse",
        endpoint="airbnb",
        enabled=True,
    )
    cfg2 = SourceProvisioningConfig(
        source_name="src_disabled",
        source_type=SourceType.COMPANY_WEBSITE,
        connector_type="lever",
        endpoint="figma",
        enabled=False,
    )

    regs = service.provision_sources([cfg1, cfg2])
    assert len(regs) == 2

    reg1 = registry.get_registration("src_enabled")
    reg2 = registry.get_registration("src_disabled")

    assert reg1 is not None
    assert reg1.enabled is True
    assert reg1.status == AdapterStatus.ENABLED
    assert dict(reg1.metadata).get("connector_type") == "greenhouse"

    assert reg2 is not None
    assert reg2.enabled is False
    assert reg2.status == AdapterStatus.DISABLED
