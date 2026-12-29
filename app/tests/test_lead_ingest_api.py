from __future__ import annotations

import base64
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from app.domain.evidence import EvidenceCategory
from app.domain.raw_document import DocumentType, SourceType
from app.main import (
    app,
    get_opportunity_repository,
    get_persistence_service,
)
from app.services.document_persistence_service import PersistedDocument
from app.services.real_estate_lead_extractor import (
    MIRA_ROAD_MICRO_MARKETS,
    REAL_ESTATE_EXTRACTION_PROMPT,
)


@pytest.fixture
def lead_ingest_client():
    mock_doc_service = MagicMock()
    mock_opp_repo = MagicMock()

    def fake_persist(document, evidence):
        return PersistedDocument(document=document, evidence=list(evidence), is_duplicate=False)

    def fake_save(opportunity):
        return opportunity

    mock_doc_service.persist_document_with_evidence.side_effect = fake_persist
    mock_opp_repo.get_by_source_document_id.return_value = []
    mock_opp_repo.save.side_effect = fake_save

    app.dependency_overrides[get_persistence_service] = lambda: mock_doc_service
    app.dependency_overrides[get_opportunity_repository] = lambda: mock_opp_repo

    try:
        yield TestClient(app), mock_doc_service, mock_opp_repo
    finally:
        app.dependency_overrides.clear()


def test_extraction_prompt_lists_mira_road_micro_markets() -> None:
    for market in MIRA_ROAD_MICRO_MARKETS:
        assert market in REAL_ESTATE_EXTRACTION_PROMPT


def _b64url(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode("utf-8")).decode("ascii").rstrip("=")


def test_ingest_mira_road_buyer_lead_schema(lead_ingest_client) -> None:
    client, mock_doc_service, mock_opp_repo = lead_ingest_client

    response = client.post(
        "/api/v1/leads/ingest",
        json={
            "source": "n8n",
            "subject": "2 BHK Inquiry - Beverly Park",
            "sender": "rajesh.sharma@example.com",
            "source_url": "https://mail.google.com/mail/u/0/#inbox/abc123",
            "raw_content": (
                "Hi, looking to buy a 2 BHK ready to move flat for self-use in "
                "Beverly Park, Kanakia Road, Mira Road East. Also open to Shanti Park "
                "and Hatkesh. MahaRERA registered project preferred. Budget 85L - 1.1 Cr. "
                "Property Address: B-402, Green Heights CHS, Beverly Park, Mira Road East 401107\n"
                "Need possession within 2 months.\n\n"
                "Regards,\n"
                "Rajesh Sharma\n"
                "+91 9820112345"
            ),
        },
    )

    assert response.status_code == 200
    body = response.json()

    assert "job_title" not in body
    assert body["document_id"]
    assert body["opportunity_id"]
    assert body["document_type"] == "email"
    assert body["intent"] == "buy_end_use"
    assert body["bhk"] == "2 BHK"
    assert body["budget_text"] == "85L - 1.1 Cr"
    assert body["budget_min_inr"] == 8_500_000
    assert body["budget_max_inr"] == 11_000_000
    for market in MIRA_ROAD_MICRO_MARKETS:
        assert market in body["location_area"]
    assert body["timeline"] == "within 2 months"
    assert body["contact_name"] == "Rajesh Sharma"
    assert body["contact_phone"] == "+91 9820112345"
    assert body["contact_email"] == "rajesh.sharma@example.com"
    assert body["property_address"] == "B-402, Green Heights CHS, Beverly Park, Mira Road East 401107"
    assert 0.0 <= body["stage_a_score"] <= 100.0
    assert body["stage_a_score"] >= 75.0
    assert body["stage_a_priority"] == "high"
    assert body["recommendation"] in ("apply", "review")
    assert body["status"] == "evaluated"

    persisted_doc = mock_doc_service.persist_document_with_evidence.call_args.kwargs["document"]
    persisted_ev = mock_doc_service.persist_document_with_evidence.call_args.kwargs["evidence"]
    assert persisted_doc.source == SourceType.MANUAL
    assert persisted_doc.document_type == DocumentType.EMAIL
    contact_rows = [e for e in persisted_ev if e.category == EvidenceCategory.CONTACT]
    assert {e.supporting_text for e in contact_rows} == {
        "Contact name: Rajesh Sharma",
        "Contact phone: +91 9820112345",
        "Contact email: rajesh.sharma@example.com",
    }
    mock_opp_repo.save.assert_called_once()


def test_ingest_decodes_gmail_payload_parts_plain_and_html(lead_ingest_client) -> None:
    client, _mock_doc_service, _mock_opp_repo = lead_ingest_client

    plain_body = (
        "Looking to buy a 2 BHK in Kanakia Road, Mira Road East.\n"
        "Budget: 90 Lakhs. Possession within 3 months.\n"
        "Regards, Priya Nair\n"
        "Call: 9876543210\n"
        "Email: priya.nair@example.com"
    )
    response = client.post(
        "/api/v1/leads/ingest",
        json={
            "source": "email",
            "snippet": "Truncated snippet without phone...",
            "payload": {
                "mimeType": "multipart/alternative",
                "headers": [
                    {"name": "Subject", "value": "2 BHK Enquiry Mira Road"},
                    {"name": "From", "value": "Priya Nair <priya.nair@example.com>"},
                ],
                "parts": [
                    {"mimeType": "text/plain", "body": {"data": _b64url(plain_body)}},
                    {"mimeType": "text/html", "body": {"data": _b64url("<p>HTML copy</p>")}},
                ],
            },
        },
    )
    assert response.status_code == 200
    b = response.json()
    assert b["contact_name"] == "Priya Nair"
    assert b["contact_phone"] == "9876543210"
    assert b["contact_email"] == "priya.nair@example.com"
    assert b["bhk"] == "2 BHK"
    assert b["budget_min_inr"] == 9_000_000
    assert "Kanakia Road" in b["location_area"]

    html_only = (
        "<div>Need 1 BHK on rent in Hatkesh, Mira Road East.<br>"
        "Budget Rs. 25,000/month.<br>"
        "<script>bad()</script>"
        "Thanks, Amit Patel<br>Phone: 9123456789</div>"
    )
    r_html = client.post(
        "/api/v1/leads/ingest",
        json={
            "source": "email",
            "payload": {
                "mimeType": "multipart/mixed",
                "parts": [
                    {"mimeType": "text/html", "body": {"data": _b64url(html_only)}},
                ],
            },
        },
    )
    assert r_html.status_code == 200
    bh = r_html.json()
    assert bh["intent"] == "rent"
    assert bh["contact_name"] == "Amit Patel"
    assert bh["contact_phone"] == "9123456789"
    assert "bad()" not in bh["location_area"] if bh["location_area"] else True


def test_ingest_body_fallback_priority(lead_ingest_client) -> None:
    client, _mock_doc_service, _mock_opp_repo = lead_ingest_client

    r1 = client.post(
        "/api/v1/leads/ingest",
        json={
            "raw_content": "2 BHK in Beverly Park. Regards, One User 9820000001",
            "text": "1 BHK in Hatkesh",
            "textPlain": "3 BHK in Shanti Park",
            "snippet": "4 BHK",
        },
    )
    assert r1.status_code == 200 and r1.json()["bhk"] == "2 BHK"

    r2 = client.post(
        "/api/v1/leads/ingest",
        json={
            "text": "1 BHK in Hatkesh. Regards, Two User 9820000002",
            "textPlain": "3 BHK in Shanti Park",
            "snippet": "4 BHK",
        },
    )
    assert r2.status_code == 200 and r2.json()["bhk"] == "1 BHK"

    r3 = client.post(
        "/api/v1/leads/ingest",
        json={"textPlain": "3 BHK in Shanti Park", "snippet": "4 BHK"},
    )
    assert r3.status_code == 200 and r3.json()["bhk"] == "3 BHK"

    r4 = client.post("/api/v1/leads/ingest", json={"snippet": "4 BHK in Kanakia Road"})
    assert r4.status_code == 200 and r4.json()["bhk"] == "4 BHK"


@pytest.mark.parametrize(
    ("text", "expected_intent"),
    [
        ("Looking for 2 BHK for investment with strong rental yield in Shanti Park, budget 95 Lakhs.", "buy_investor"),
        ("Need a 1 BHK flat on rent in Hatkesh, Mira Road East. Budget ₹22,000/month.", "rent"),
        ("Want to purchase a commercial shop near Kanakia Road for 1.5 Crore.", "commercial_buy"),
        ("Seeking Grade A office space on commercial lease in BKC Mumbai.", "commercial_lease"),
        ("Hi, just browsing flats for now, maybe next year.", "low_intent"),
        ("Please share more details.", "unknown"),
    ],
)
def test_ingest_intent_classification(lead_ingest_client, text: str, expected_intent: str) -> None:
    client, _mock_doc_service, _mock_opp_repo = lead_ingest_client

    response = client.post(
        "/api/v1/leads/ingest",
        json={"source": "email", "raw_content": text},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["intent"] == expected_intent
    assert body["stage_a_priority"] in ("high", "medium", "low")
    assert 0.0 <= body["stage_a_score"] <= 100.0


def test_ingest_rejects_empty_content(lead_ingest_client) -> None:
    client, _mock_doc_service, _mock_opp_repo = lead_ingest_client

    response = client.post(
        "/api/v1/leads/ingest",
        json={"source": "n8n", "raw_content": "   "},
    )
    assert response.status_code == 422


def test_health_endpoint_preserved(lead_ingest_client) -> None:
    client, _mock_doc_service, _mock_opp_repo = lead_ingest_client

    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
