from __future__ import annotations

import csv
from datetime import datetime, timezone
import io
from pathlib import Path
import time
from typing import Any, Mapping, Sequence

from app.connectors.community.base import BaseLeadConnector
from app.infrastructure.connectors.base import ConnectorFetchResult, ConnectorStatus


class CsvWebhookIntakeConnector(BaseLeadConnector):
    """
    First-party CRM CSV and inbound Webhook lead intake connector for US and India agencies.
    Reads agency-owned exports or webhook payloads without scraping external portals.
    """

    def __init__(
        self,
        source_name: str = "agency_csv_webhook_intake",
        market: str = "global",
        csv_path: Path | str | None = None,
        csv_text: str | None = None,
        webhook_records: Sequence[Mapping[str, Any]] | None = None,
        require_consent: bool = False,
    ) -> None:
        if not source_name or not source_name.strip():
            raise ValueError("source_name must be non-empty.")
        self._source_name = source_name.strip()
        self._market = market.strip().lower() or "global"
        self._csv_path = Path(csv_path) if csv_path is not None else None
        self._csv_text = csv_text
        self._webhook_records: list[dict[str, Any]] = [
            dict(r) for r in (webhook_records or ())
        ]
        self._require_consent = require_consent

    @property
    def source_name(self) -> str:
        return self._source_name

    @property
    def market(self) -> str:
        return self._market

    def ingest_webhook_payload(
        self,
        payload: Mapping[str, Any] | Sequence[Mapping[str, Any]],
    ) -> list[dict[str, Any]]:
        """Accept a webhook JSON body (single dict, enveloped leads/records, or list) and normalize."""
        if isinstance(payload, Mapping):
            if isinstance(payload.get("leads"), Sequence) and not isinstance(payload.get("leads"), (str, bytes)):
                items = payload["leads"]
            elif isinstance(payload.get("records"), Sequence) and not isinstance(payload.get("records"), (str, bytes)):
                items = payload["records"]
            else:
                items = [payload]
        elif isinstance(payload, Sequence) and not isinstance(payload, (str, bytes)):
            items = list(payload)
        else:
            raise ValueError("Webhook payload must be a JSON object or list of objects.")

        normalized: list[dict[str, Any]] = []
        for idx, item in enumerate(items):
            if not isinstance(item, Mapping):
                continue
            rec = self._normalize_row(item, idx)
            if rec is not None:
                self._webhook_records.append(rec)
                normalized.append(rec)
        return normalized

    def fetch_raw(
        self,
        since: datetime | None = None,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> ConnectorFetchResult:
        t0 = time.perf_counter()
        warnings: list[str] = []
        records: list[dict[str, Any]] = []

        if self._csv_path is not None:
            if not self._csv_path.exists():
                return ConnectorFetchResult(
                    raw_records=(),
                    status=ConnectorStatus.UNAVAILABLE,
                    errors=(f"CSV intake file not found: {self._csv_path}",),
                    duration_ms=(time.perf_counter() - t0) * 1000.0,
                )
            text = self._csv_path.read_text(encoding="utf-8-sig")
            records.extend(self._parse_csv_text(text, warnings))

        if self._csv_text is not None:
            records.extend(self._parse_csv_text(self._csv_text, warnings))

        for idx, item in enumerate(self._webhook_records):
            rec = self._normalize_row(item, idx)
            if rec is None:
                warnings.append(f"Skipped webhook record #{idx} due to missing consent.")
            else:
                records.append(rec)

        offset = int(cursor) if cursor and cursor.isdigit() else 0
        sliced = records[offset:]
        next_cursor: str | None = None
        if limit is not None and limit > 0 and len(sliced) > limit:
            sliced = sliced[:limit]
            next_cursor = str(offset + limit)

        return ConnectorFetchResult(
            raw_records=tuple(sliced),
            status=ConnectorStatus.SUCCESS if not warnings else ConnectorStatus.PARTIAL,
            next_cursor=next_cursor,
            warnings=tuple(warnings),
            duration_ms=(time.perf_counter() - t0) * 1000.0,
            retrieved_at=datetime.now(timezone.utc),
        )

    def _parse_csv_text(self, text: str, warnings: list[str]) -> list[dict[str, Any]]:
        reader = csv.DictReader(io.StringIO(text))
        out: list[dict[str, Any]] = []
        for idx, row in enumerate(reader):
            clean_row = {str(k).strip(): (v.strip() if isinstance(v, str) else v) for k, v in row.items() if k}
            rec = self._normalize_row(clean_row, idx)
            if rec is None:
                warnings.append(f"Skipped CSV row #{idx + 1} due to missing consent.")
            else:
                out.append(rec)
        return out

    def _normalize_row(self, row: Mapping[str, Any], idx: int) -> dict[str, Any] | None:
        if self._require_consent and not self._has_consent(row):
            return None

        lead_id = str(row.get("id") or row.get("lead_id") or f"{self._source_name}-{idx + 1}").strip()
        title = str(
            row.get("title")
            or row.get("inquiry_subject")
            or row.get("property_type")
            or row.get("full_name")
            or row.get("name")
            or f"Lead {lead_id}"
        ).strip()
        location = str(
            row.get("location")
            or ", ".join(p for p in (str(row.get("micro_market") or "").strip(), str(row.get("city") or "").strip(), str(row.get("state") or "").strip()) if p)
        ).strip()

        normalized = dict(row)
        normalized.update({
            "id": lead_id,
            "title": title,
            "location": location,
            "market": str(row.get("market") or self._market).strip().lower(),
            "intake_channel": "csv_webhook",
        })
        if row.get("zip_code"):
            normalized["zip_code"] = str(row["zip_code"]).strip()
        if row.get("pin_code"):
            normalized["pin_code"] = str(row["pin_code"]).strip()
        if row.get("rera_registration_id"):
            normalized["rera_registration_id"] = str(row["rera_registration_id"]).strip()
        return normalized

    @staticmethod
    def _has_consent(row: Mapping[str, Any]) -> bool:
        for field in ("consent", "dpdp_consent", "can_spam_consent", "tcpa_consent", "consent_timestamp"):
            val = row.get(field)
            if isinstance(val, bool) and val:
                return True
            if isinstance(val, str) and val.strip().lower() in ("true", "yes", "1", "y"):
                return True
            if field == "consent_timestamp" and isinstance(val, str) and val.strip():
                return True
        return False
