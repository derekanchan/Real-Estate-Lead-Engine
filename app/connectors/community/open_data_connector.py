from __future__ import annotations

from datetime import datetime
from typing import Any, Mapping

from app.connectors.community.base import BaseLeadConnector, validate_compliant_url
from app.infrastructure.connectors.base import ConnectorFetchResult, ConnectorStatus
from app.infrastructure.connectors.http_transport import HttpTransport
from app.infrastructure.connectors.structured_connector import StructuredApiConnector
from app.infrastructure.security.credentials import CredentialProviderProtocol


class OpenDataRestConnector(BaseLeadConnector):
    """
    Configurable Open-Data JSON/REST connector template supporting public municipal
    US building permit feeds and India state RERA public project JSON feeds.
    """

    SUPPORTED_PRESETS = ("us_building_permits", "india_rera_projects", "custom")

    def __init__(
        self,
        source_name: str,
        endpoint_url: str,
        transport: HttpTransport,
        market: str = "us",
        adapter_preset: str = "us_building_permits",
        items_path: str | None = None,
        next_cursor_path: str | None = None,
        credential_provider: CredentialProviderProtocol | None = None,
        secret_name: str | None = None,
        custom_params: Mapping[str, str] | None = None,
    ) -> None:
        validate_compliant_url(endpoint_url)
        if adapter_preset not in self.SUPPORTED_PRESETS:
            raise ValueError(
                f"Unsupported adapter_preset '{adapter_preset}'. Must be one of {self.SUPPORTED_PRESETS}."
            )

        self._source_name = source_name.strip()
        self._market = market.strip().lower()
        self._preset = adapter_preset
        self._delegate = StructuredApiConnector(
            endpoint_url=endpoint_url,
            transport=transport,
            items_path=items_path,
            next_cursor_path=next_cursor_path,
            credential_provider=credential_provider,
            secret_name=secret_name,
            custom_params=custom_params,
        )

    @property
    def source_name(self) -> str:
        return self._source_name

    @property
    def market(self) -> str:
        return self._market

    def fetch_raw(
        self,
        since: datetime | None = None,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> ConnectorFetchResult:
        raw_res = self._delegate.fetch_raw(since=since, cursor=cursor, limit=limit)
        if raw_res.status != ConnectorStatus.SUCCESS and not raw_res.raw_records:
            return raw_res

        normalized = tuple(self._normalize_record(rec) for rec in raw_res.raw_records)
        return ConnectorFetchResult(
            raw_records=normalized,
            status=raw_res.status,
            next_cursor=raw_res.next_cursor,
            errors=raw_res.errors,
            warnings=raw_res.warnings,
            duration_ms=raw_res.duration_ms,
            retrieved_at=raw_res.retrieved_at,
        )

    def _normalize_record(self, rec: Mapping[str, Any]) -> dict[str, Any]:
        if self._preset == "us_building_permits":
            return self._normalize_us_permit(rec)
        if self._preset == "india_rera_projects":
            return self._normalize_india_rera(rec)
        out = dict(rec)
        out.setdefault("market", self._market)
        return out

    @staticmethod
    def _normalize_us_permit(rec: Mapping[str, Any]) -> dict[str, Any]:
        permit_id = str(rec.get("permit_number") or rec.get("permit_num") or rec.get("id") or "").strip()
        address = str(rec.get("address") or rec.get("original_address") or rec.get("location") or "").strip()
        city = str(rec.get("city") or "").strip()
        state = str(rec.get("state") or "").strip()
        zip_code = str(rec.get("zip_code") or rec.get("zip") or "").strip()
        location = ", ".join(p for p in (address, city, state, zip_code) if p)

        raw_val = rec.get("permit_value_usd") or rec.get("estimated_cost") or rec.get("valuation")
        permit_val: float | None = None
        if raw_val is not None:
            try:
                permit_val = float(str(raw_val).replace("$", "").replace(",", "").strip())
            except ValueError:
                permit_val = None

        work_desc = str(rec.get("work_description") or rec.get("description") or "").strip()
        title = str(rec.get("title") or f"Building Permit {permit_id}: {work_desc or address}").strip()

        out = dict(rec)
        out.update({
            "id": permit_id or str(rec.get("id") or ""),
            "title": title,
            "location": location,
            "zip_code": zip_code,
            "permit_value_usd": permit_val,
            "property_type": str(rec.get("property_type") or rec.get("permit_type") or "commercial").lower(),
            "transaction_status": "permit_issued",
            "description": work_desc,
            "market": "us",
            "intake_channel": "us_open_data_permits",
        })
        return out

    @staticmethod
    def _normalize_india_rera(rec: Mapping[str, Any]) -> dict[str, Any]:
        rera_id = str(rec.get("rera_registration_id") or rec.get("registration_no") or rec.get("id") or "").strip()
        project_name = str(rec.get("project_name") or rec.get("title") or "").strip()
        promoter = str(rec.get("promoter_name") or rec.get("promoter") or "").strip()
        micro = str(rec.get("micro_market") or rec.get("taluka") or "").strip()
        city = str(rec.get("city") or rec.get("district") or "").strip()
        pin_code = str(rec.get("pin_code") or rec.get("pincode") or "").strip()
        location = ", ".join(p for p in (micro, city, pin_code) if p)

        out = dict(rec)
        out.update({
            "id": rera_id or str(rec.get("id") or ""),
            "title": project_name or f"RERA Project {rera_id}",
            "promoter": promoter,
            "location": location,
            "city": city,
            "micro_market": micro,
            "pin_code": pin_code,
            "rera_registration_id": rera_id,
            "rera_authority": str(rec.get("rera_authority") or rec.get("authority") or "").strip(),
            "property_type": str(rec.get("property_type") or rec.get("project_type") or "residential").lower(),
            "transaction_status": str(rec.get("transaction_status") or "under_construction").lower(),
            "market": "india",
            "intake_channel": "india_rera_open_data",
        })
        return out
