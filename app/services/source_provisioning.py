from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from app.domain.raw_document import SourceType
from app.domain.source_adapter import SourceAdapterConfig
from app.domain.source_registry import SourceRegistration
from app.infrastructure.connectors.ashby import AshbyConnector
from app.infrastructure.connectors.base import ExternalConnectorProtocol
from app.infrastructure.connectors.feed_connector import RssFeedConnector
from app.infrastructure.connectors.greenhouse import GreenhouseConnector
from app.infrastructure.connectors.http_transport import HttpTransport, RateLimiter, RetryPolicy
from app.infrastructure.connectors.lever import LeverConnector
from app.infrastructure.connectors.structured_connector import StructuredApiConnector
from app.infrastructure.security.credentials import CredentialProviderProtocol
from app.services.source_adapter import SourceAdapter
from app.services.source_adapters.company_careers import CompanyCareersSourceAdapter
from app.services.source_adapters.feed import FeedSourceAdapter
from app.services.source_adapters.manual import ManualOpportunitySourceAdapter
from app.services.source_adapters.structured_api import StructuredApiSourceAdapter
from app.services.source_registry import SourceRegistry


@dataclass(frozen=True, slots=True)
class SourceProvisioningConfig:
    """
    Declarative configuration for provisioning a source adapter and its underlying connector.
    Contains no secrets or passwords—only secret names/references for runtime resolution.
    """
    source_name: str
    source_type: SourceType
    connector_type: str  # "greenhouse", "lever", "ashby", "rss", "structured_api", "manual"
    endpoint: str = ""   # board_token, site_name, org, feed_url, or API url
    secret_name: str | None = None
    items_path: str | None = None
    next_cursor_path: str | None = None
    custom_params: Mapping[str, str] = field(default_factory=dict)
    rate_limit_per_minute: float = 60.0
    timeout_seconds: float = 15.0
    max_retries: int = 3
    enabled: bool = True
    metadata: Mapping[str, Any] = field(default_factory=dict)


class SourceAdapterFactory:
    """
    Factory for instantiating concrete SourceAdapter and ExternalConnector pairs
    from declarative SourceProvisioningConfig without boilerplate.
    """

    def create_adapter(
        self,
        config: SourceProvisioningConfig,
        transport: HttpTransport | None = None,
        credential_provider: CredentialProviderProtocol | None = None,
    ) -> SourceAdapter:
        c_type = config.connector_type.strip().lower()

        metadata_dict = dict(config.metadata)
        metadata_dict.update({
            "connector_type": config.connector_type,
            "endpoint": config.endpoint,
            "secret_name": config.secret_name,
        })

        if c_type == "manual" or config.source_type == SourceType.MANUAL:
            adapter_config = SourceAdapterConfig(
                source_name=config.source_name,
                source_type=SourceType.MANUAL,
                enabled=config.enabled,
                metadata=metadata_dict,
            )
            return ManualOpportunitySourceAdapter(config=adapter_config)

        # Build default HttpTransport if not provided
        http_transport = transport or HttpTransport(
            rate_limiter=RateLimiter(requests_per_minute=config.rate_limit_per_minute),
            retry_policy=RetryPolicy(max_attempts=config.max_retries),
        )

        connector: ExternalConnectorProtocol
        if c_type == "greenhouse":
            connector = GreenhouseConnector(
                board_token=config.endpoint,
                transport=http_transport,
                credential_provider=credential_provider,
                api_key_secret_name=config.secret_name,
            )
            adapter_config = SourceAdapterConfig(
                source_name=config.source_name,
                source_type=config.source_type,
                enabled=config.enabled,
                metadata=metadata_dict,
            )
            return CompanyCareersSourceAdapter(config=adapter_config, connector=connector)

        elif c_type == "lever":
            connector = LeverConnector(
                site_name=config.endpoint,
                transport=http_transport,
                credential_provider=credential_provider,
                api_key_secret_name=config.secret_name,
            )
            adapter_config = SourceAdapterConfig(
                source_name=config.source_name,
                source_type=config.source_type,
                enabled=config.enabled,
                metadata=metadata_dict,
            )
            return CompanyCareersSourceAdapter(config=adapter_config, connector=connector)

        elif c_type == "ashby":
            connector = AshbyConnector(
                organization=config.endpoint,
                transport=http_transport,
                credential_provider=credential_provider,
                api_key_secret_name=config.secret_name,
            )
            adapter_config = SourceAdapterConfig(
                source_name=config.source_name,
                source_type=config.source_type,
                enabled=config.enabled,
                metadata=metadata_dict,
            )
            return CompanyCareersSourceAdapter(config=adapter_config, connector=connector)

        elif c_type in ("rss", "feed", "atom"):
            connector = RssFeedConnector(
                feed_url=config.endpoint,
                transport=http_transport,
                credential_provider=credential_provider,
                secret_name=config.secret_name,
            )
            adapter_config = SourceAdapterConfig(
                source_name=config.source_name,
                source_type=config.source_type,
                enabled=config.enabled,
                metadata=metadata_dict,
            )
            return FeedSourceAdapter(config=adapter_config, connector=connector)

        elif c_type in ("structured", "structured_api", "api"):
            connector = StructuredApiConnector(
                endpoint_url=config.endpoint,
                transport=http_transport,
                items_path=config.items_path,
                next_cursor_path=config.next_cursor_path,
                credential_provider=credential_provider,
                secret_name=config.secret_name,
                custom_params=config.custom_params,
            )
            adapter_config = SourceAdapterConfig(
                source_name=config.source_name,
                source_type=config.source_type,
                enabled=config.enabled,
                metadata=metadata_dict,
            )
            return StructuredApiSourceAdapter(config=adapter_config, connector=connector)

        else:
            raise ValueError(f"Unsupported connector_type: '{config.connector_type}'.")


class SourceProvisioningService:
    """
    Service coordinating declarative source adapter instantiation and automated
    registration into the authoritative SourceRegistry.
    """

    def __init__(
        self,
        registry: SourceRegistry,
        factory: SourceAdapterFactory | None = None,
        default_transport: HttpTransport | None = None,
        credential_provider: CredentialProviderProtocol | None = None,
    ) -> None:
        self._registry = registry
        self._factory = factory or SourceAdapterFactory()
        self._default_transport = default_transport
        self._credential_provider = credential_provider

    def provision_source(
        self,
        config: SourceProvisioningConfig,
        transport: HttpTransport | None = None,
    ) -> SourceRegistration:
        """
        Instantiates the appropriate SourceAdapter and registers it into SourceRegistry.
        """
        active_transport = transport or self._default_transport
        adapter = self._factory.create_adapter(
            config=config,
            transport=active_transport,
            credential_provider=self._credential_provider,
        )

        registration = self._registry.register(adapter=adapter)

        if not config.enabled:
            self._registry.disable(config.source_name)

        return self._registry.get_registration(config.source_name)

    def provision_sources(
        self,
        configs: Sequence[SourceProvisioningConfig],
        transport: HttpTransport | None = None,
    ) -> tuple[SourceRegistration, ...]:
        """
        Batch provisions multiple sources into the registry.
        """
        registrations: list[SourceRegistration] = []
        for cfg in configs:
            reg = self.provision_source(config=cfg, transport=transport)
            registrations.append(reg)
        return tuple(registrations)
