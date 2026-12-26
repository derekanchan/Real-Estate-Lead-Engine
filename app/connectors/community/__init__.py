from __future__ import annotations

from app.domain.raw_document import SourceType
from app.domain.source_registry import SourceRegistration
from app.services.source_registry import SourceRegistry

from app.connectors.community.base import (
    RESTRICTED_PORTAL_DOMAINS,
    BaseLeadConnector,
    CommunityLeadSourceAdapter,
    validate_compliant_url,
)
from app.connectors.community.csv_webhook_connector import CsvWebhookIntakeConnector
from app.connectors.community.open_data_connector import OpenDataRestConnector


def register_community_connector(
    registry: SourceRegistry,
    connector: BaseLeadConnector,
    source_type: SourceType = SourceType.COMPANY_WEBSITE,
    enabled: bool = True,
) -> SourceRegistration:
    """Register any community BaseLeadConnector directly into an existing SourceRegistry."""
    adapter = CommunityLeadSourceAdapter(
        connector=connector,
        source_type=source_type,
        enabled=enabled,
    )
    return registry.register(adapter)


__all__ = [
    "RESTRICTED_PORTAL_DOMAINS",
    "BaseLeadConnector",
    "CommunityLeadSourceAdapter",
    "CsvWebhookIntakeConnector",
    "OpenDataRestConnector",
    "register_community_connector",
    "validate_compliant_url",
]
