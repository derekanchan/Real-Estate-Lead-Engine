from __future__ import annotations

import json
from pathlib import Path
import pytest

from app.connectors.community import (
    RESTRICTED_PORTAL_DOMAINS,
    CsvWebhookIntakeConnector,
    OpenDataRestConnector,
    register_community_connector,
)
from app.infrastructure.connectors.base import ConnectorRequest, ConnectorResponse, ConnectorStatus
from app.infrastructure.connectors.http_transport import HttpTransport, RateLimiter, RetryPolicy
from app.services.source_registry import SourceRegistry


def test_csv_webhook_connector_parses_csv_and_webhooks(tmp_path: Path) -> None:
    csv_file = tmp_path / "agency_leads.csv"
    csv_file.write_text(
        "id,title,location,zip_code,budget_usd,can_spam_consent\n"
        "csv-1,Multifamily Acquisition Inquiry,Austin TX,78701,1200000,true\n"
        "csv-2,No Consent Lead,Dallas TX,75201,500000,false\n",
        encoding="utf-8",
    )

    connector = CsvWebhookIntakeConnector(
        source_name="agency_crm_us",
        market="us",
        csv_path=csv_file,
        require_consent=True,
    )
    ingested = connector.ingest_webhook_payload({
        "leads": [
            {
                "id": "wh-1",
                "title": "Commercial Lease Lead",
                "location": "Miami, FL",
                "zip_code": "33131",
                "can_spam_consent": True,
            }
        ]
    })
    assert len(ingested) == 1

    res = connector.fetch_raw()
    assert res.record_count == 2
    assert {r["id"] for r in res.raw_records} == {"csv-1", "wh-1"}
    assert res.status == ConnectorStatus.PARTIAL  # 1 skipped due to missing consent


def test_csv_webhook_connector_registers_with_source_registry() -> None:
    csv_data = (
        "id,title,city,micro_market,pin_code,budget_inr_lakhs,rera_registration_id,dpdp_consent\n"
        "in-1,Ready to Move 3BHK Inquiry,Bengaluru,Whitefield,560066,145,PRM/KA/RERA/1251/446/PR/210219/003940,true\n"
    )
    connector = CsvWebhookIntakeConnector(
        source_name="agency_crm_india",
        market="india",
        csv_text=csv_data,
        require_consent=True,
    )
    registry = SourceRegistry()
    reg = register_community_connector(registry, connector)

    assert reg.source_name == "agency_crm_india"
    adapter = registry.get("agency_crm_india")
    assert adapter is not None
    payloads = adapter.fetch_opportunities()
    assert len(payloads) == 1
    assert payloads[0].external_id == "in-1"
    assert dict(payloads[0].source_metadata)["market"] == "india"


@pytest.mark.parametrize("domain", sorted(RESTRICTED_PORTAL_DOMAINS))
def test_open_data_connector_blocks_restricted_portals(domain: str) -> None:
    transport = HttpTransport(
        rate_limiter=RateLimiter(requests_per_minute=60.0),
        retry_policy=RetryPolicy(max_attempts=1),
        request_handler=lambda req: ConnectorResponse(status_code=200, body="[]"),
    )
    with pytest.raises(ValueError, match="Restricted portal scraping is prohibited"):
        OpenDataRestConnector(
            source_name="blocked_portal",
            endpoint_url=f"https://www.{domain}/api/listings",
            transport=transport,
        )


def test_open_data_us_permits_and_india_rera_presets() -> None:
    def mock_handler(req: ConnectorRequest) -> ConnectorResponse:
        if "austintexas.gov" in req.url:
            body = json.dumps([
                {
                    "permit_number": "BP-2026-991",
                    "address": "400 Congress Ave",
                    "city": "Austin",
                    "state": "TX",
                    "zip_code": "78701",
                    "estimated_cost": "$850,000",
                    "work_description": "Commercial office buildout",
                }
            ])
            return ConnectorResponse(status_code=200, body=body)

        body = json.dumps({
            "results": [
                {
                    "registration_no": "PRM/KA/RERA/1251/446/PR/210219/003940",
                    "project_name": "Whitefield Tech Park Phase II",
                    "promoter_name": "Prestige Commercial Dev",
                    "micro_market": "Whitefield",
                    "district": "Bengaluru",
                    "pincode": "560066",
                    "authority": "K-RERA",
                    "project_type": "commercial",
                }
            ]
        })
        return ConnectorResponse(status_code=200, body=body)

    transport = HttpTransport(
        rate_limiter=RateLimiter(requests_per_minute=60.0),
        retry_policy=RetryPolicy(max_attempts=1),
        request_handler=mock_handler,
    )

    us_conn = OpenDataRestConnector(
        source_name="austin_permits",
        endpoint_url="https://data.austintexas.gov/resource/permits.json",
        transport=transport,
        market="us",
        adapter_preset="us_building_permits",
    )
    us_res = us_conn.fetch_raw()
    assert us_res.status == ConnectorStatus.SUCCESS
    assert us_res.raw_records[0]["permit_value_usd"] == 850000.0
    assert us_res.raw_records[0]["zip_code"] == "78701"

    in_conn = OpenDataRestConnector(
        source_name="krera_public",
        endpoint_url="https://rera.karnataka.gov.in/api/projects.json",
        transport=transport,
        market="india",
        adapter_preset="india_rera_projects",
        items_path="results",
    )
    in_res = in_conn.fetch_raw()
    assert in_res.status == ConnectorStatus.SUCCESS
    assert in_res.raw_records[0]["pin_code"] == "560066"
    assert in_res.raw_records[0]["rera_authority"] == "K-RERA"
