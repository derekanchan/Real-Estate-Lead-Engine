from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Mapping
import re

from app.domain.opportunity_intake import (
    IntakeStatus,
    NormalizedOpportunity,
    OpportunityIntakeResult,
    SourceOpportunityPayload,
    SourceProvenance,
)
from app.domain.raw_document import SourceType


class OpportunityIntakeNormalizer:
    """
    Normalizes external source payloads (str, bytes, or dict) into standardized, sanitized
    NormalizedOpportunity and RawDocument domain entities with immutable provenance and prompt-injection safety boundaries.
    """

    ADAPTER_VERSION: str = "1.0.0"
    FUTURE_TIME_TOLERANCE_HOURS: int = 24

    def normalize(
        self,
        payload: SourceOpportunityPayload,
        title: str | None = None,
        company_name: str | None = None,
        location_raw: str | None = None,
        employment_type_raw: str | None = None,
        published_at: datetime | None = None,
        ingested_at: datetime | None = None,
    ) -> OpportunityIntakeResult:
        """
        Validate and normalize a raw source payload into an internal opportunity representation.
        """
        validation_errors: list[str] = []
        now = ingested_at or datetime.now(timezone.utc)

        # 1. Source Identity Validation
        if not payload.source_name or not str(payload.source_name).strip():
            validation_errors.append("Source name identifier must be specified.")
            return OpportunityIntakeResult(
                status=IntakeStatus.INVALID,
                validation_errors=tuple(validation_errors),
            )

        if not isinstance(payload.source_type, SourceType):
            validation_errors.append(f"Invalid source_type: {payload.source_type}")
            return OpportunityIntakeResult(
                status=IntakeStatus.INVALID,
                validation_errors=tuple(validation_errors),
            )

        # 2. Temporal Consistency Validation
        if payload.retrieved_at and payload.retrieved_at > now + timedelta(hours=self.FUTURE_TIME_TOLERANCE_HOURS):
            validation_errors.append("retrieved_at timestamp cannot be in the future.")

        if published_at and published_at > now + timedelta(hours=self.FUTURE_TIME_TOLERANCE_HOURS):
            validation_errors.append("published_at timestamp cannot be in the future.")

        if validation_errors:
            return OpportunityIntakeResult(
                status=IntakeStatus.INVALID,
                validation_errors=tuple(validation_errors),
            )

        # 3. Payload Conversion & Text Normalization (str, bytes, or dict)
        extracted_metadata: dict[str, Any] = dict(payload.source_metadata)
        raw_text, conversion_errors = self._convert_payload_to_text(payload.raw_payload, extracted_metadata)
        if conversion_errors:
            return OpportunityIntakeResult(
                status=IntakeStatus.INVALID,
                validation_errors=tuple(conversion_errors),
            )

        if not raw_text or not raw_text.strip():
            validation_errors.append("Raw payload content is empty or contains only whitespace.")
            return OpportunityIntakeResult(
                status=IntakeStatus.INVALID,
                validation_errors=tuple(validation_errors),
            )

        # 4. Canonical Text Sanitization (Control characters, null bytes, line endings)
        sanitized_content = self._sanitize_and_canonicalize_text(raw_text)
        if not sanitized_content.strip():
            validation_errors.append("Content was entirely stripped during sanitization.")
            return OpportunityIntakeResult(
                status=IntakeStatus.INVALID,
                validation_errors=tuple(validation_errors),
            )

        # 5. Metadata Extraction & Normalization
        final_title = self._clean_string(
            title
            or extracted_metadata.get("title")
            or extracted_metadata.get("job_title")
            or extracted_metadata.get("jobTitle")
        )
        final_company = self._clean_string(
            company_name
            or extracted_metadata.get("company")
            or extracted_metadata.get("company_name")
            or extracted_metadata.get("companyName")
        )
        final_location = self._clean_string(
            location_raw
            or extracted_metadata.get("location")
            or extracted_metadata.get("jobGeo")
        )
        final_emp_type = self._clean_string(
            employment_type_raw
            or extracted_metadata.get("employment_type")
            or extracted_metadata.get("jobType")
            or extracted_metadata.get("work_arrangement")
        )
        final_url = self._clean_string(
            payload.source_url
            or extracted_metadata.get("url")
            or extracted_metadata.get("source_url")
        )
        final_external_id = self._clean_string(
            payload.external_id
            or extracted_metadata.get("id")
            or extracted_metadata.get("external_id")
            or extracted_metadata.get("jobSlug")
        )

        # 6. Calculate Immutable Provenance (Deterministic SHA-256 of canonical text)
        provenance = SourceProvenance.create(
            source_type=payload.source_type,
            source_name=payload.source_name.strip(),
            raw_content=sanitized_content,
            retrieved_at=payload.retrieved_at,
            discovered_at=payload.retrieved_at,
            ingested_at=now,
            source_url=final_url,
            external_id=final_external_id,
            adapter_version=self.ADAPTER_VERSION,
        )

        # 7. Quality Status Classification (SUCCESS vs PARTIAL)
        is_partial = False
        if not final_title or not final_company:
            is_partial = True

        # 8. Build NormalizedOpportunity & Bridge to RawDocument
        normalized = NormalizedOpportunity(
            source_type=payload.source_type,
            source_name=payload.source_name.strip(),
            raw_content=sanitized_content,
            provenance=provenance,
            external_id=final_external_id,
            source_url=final_url,
            title=final_title,
            company_name=final_company,
            location_raw=final_location,
            employment_type_raw=final_emp_type,
            published_at=published_at,
            discovered_at=payload.retrieved_at,
            ingested_at=now,
            source_metadata=payload.source_metadata,
        )

        raw_doc = normalized.to_raw_document()
        status = IntakeStatus.PARTIAL if is_partial else IntakeStatus.SUCCESS

        return OpportunityIntakeResult(
            status=status,
            normalized_opportunity=normalized,
            raw_document=raw_doc,
            validation_errors=(),
            is_partial=is_partial,
        )

    def _convert_payload_to_text(
        self,
        raw_payload: str | bytes | Mapping[str, Any],
        extracted_metadata: dict[str, Any],
    ) -> tuple[str, list[str]]:
        """
        Convert str, bytes, or mapping payloads into raw text deterministically.
        """
        if isinstance(raw_payload, str):
            return raw_payload, []

        if isinstance(raw_payload, (bytes, bytearray)):
            try:
                decoded = raw_payload.decode("utf-8")
                return decoded, []
            except UnicodeDecodeError:
                try:
                    decoded = raw_payload.decode("latin-1")
                    return decoded, []
                except Exception as exc:
                    return "", [f"Raw bytes payload could not be decoded: {exc}"]

        if isinstance(raw_payload, Mapping):
            if not raw_payload:
                return "", ["Dictionary payload is empty."]

            # Extract common metadata keys into metadata dict
            for k in (
                "title", "job_title", "jobTitle",
                "company", "company_name", "companyName",
                "location", "jobGeo",
                "employment_type", "jobType",
                "url", "id", "external_id", "jobSlug",
            ):
                if k in raw_payload and k not in extracted_metadata:
                    extracted_metadata[k] = raw_payload[k]

            # Assemble clean text representation
            description_keys = ("description", "job_description", "jobDescription", "body", "content", "details")
            desc_text = None
            for dk in description_keys:
                if dk in raw_payload and str(raw_payload[dk]).strip():
                    desc_text = str(raw_payload[dk]).strip()
                    break

            lines: list[str] = []
            if any(k in raw_payload for k in ("title", "job_title", "jobTitle")):
                t = raw_payload.get("title") or raw_payload.get("job_title") or raw_payload.get("jobTitle")
                lines.append(f"Job Title: {t}")
            if any(k in raw_payload for k in ("company", "company_name", "companyName")):
                c = raw_payload.get("company") or raw_payload.get("company_name") or raw_payload.get("companyName")
                lines.append(f"Company: {c}")
            if "location" in raw_payload or "jobGeo" in raw_payload:
                loc = raw_payload.get("location") or raw_payload.get("jobGeo")
                lines.append(f"Location: {loc}")
            if "employment_type" in raw_payload or "jobType" in raw_payload:
                et = raw_payload.get("employment_type") or raw_payload.get("jobType")
                lines.append(f"Employment Type: {et}")

            if desc_text:
                if lines:
                    lines.append("")
                lines.append(desc_text)
            else:
                # Deterministic fallback: sort other keys alphabetically
                for k in sorted(raw_payload.keys()):
                    if k not in (
                        "title", "job_title", "jobTitle",
                        "company", "company_name", "companyName",
                        "location", "jobGeo",
                        "employment_type", "jobType",
                    ):
                        lines.append(f"{k}: {raw_payload[k]}")

            return "\n".join(lines), []

        return "", [f"Unsupported payload type: {type(raw_payload)}"]

    def _sanitize_and_canonicalize_text(self, text: str) -> str:
        """
        Deterministic canonical text sanitization:
        - Strips null bytes (\x00) and dangerous control characters (ASCII 0-8, 11-12, 14-31, 127).
        - Normalizes CRLF (\r\n) and CR (\r) to standard LF (\n).
        - Collapses 3+ consecutive blank lines down to 2 (\n\n).
        - Trims leading/trailing whitespace.
        """
        # Remove null bytes and invalid control characters
        cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", text)

        # Normalize line endings
        cleaned = cleaned.replace("\r\n", "\n").replace("\r", "\n")

        # Collapse excessive blank lines (3 or more consecutive newlines -> 2)
        cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)

        # Trim leading and trailing whitespace
        return cleaned.strip()

    @staticmethod
    def _clean_string(value: Any) -> str | None:
        if value is None:
            return None
        s = str(value).strip()
        return s if s else None
