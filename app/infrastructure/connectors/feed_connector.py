from __future__ import annotations

import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from typing import Any, Mapping
from urllib.parse import urlparse

from app.infrastructure.connectors.base import (
    ConnectorFetchResult,
    ConnectorRequest,
    ConnectorStatus,
    ExternalConnectorProtocol,
)
from app.infrastructure.connectors.exceptions import ConnectorError, ConnectorPayloadError
from app.infrastructure.connectors.http_transport import HttpTransport
from app.infrastructure.security.credentials import CredentialProviderProtocol


def _clean_text(val: str | None) -> str:
    if not val:
        return ""
    return str(val).strip()


def _sanitize_link(link: str | None) -> str:
    if not link:
        return ""
    cleaned = str(link).strip()
    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https"):
        return ""
    return cleaned


AMBIGUOUS_TITLE_PREFIXES: frozenset[str] = frozenset({
    "seo",
    "sem",
    "marketing",
    "digital marketing",
    "content",
    "copywriting",
    "growth",
    "sales",
    "remote",
    "hybrid",
    "full-time",
    "part-time",
    "contract",
    "freelance",
    "internship",
    "job",
    "hiring",
    "urgent",
    "lead",
    "manager",
    "director",
    "specialist",
    "engineer",
    "developer",
})


def parse_wwr_title(raw_title: str | None, is_wwr: bool = True) -> tuple[str | None, str]:
    """
    Deterministically extracts company and clean job title from a structured WWR RSS title.
    Expected format: "Company: Job Title".

    Guards:
    - If not a WWR feed or is_wwr is False, returns (None, raw_title).
    - If title has no colon, returns (None, raw_title).
    - If split produces an empty company or title side, returns (None, raw_title).
    - If prefix matches a known discipline/category tag (e.g. 'SEO: Technical Specialist'), returns (None, raw_title).
    - Splits strictly on the first colon; subsequent colons remain in the job title.
    - Normalizes surrounding whitespace while preserving internal punctuation.
    """
    if not raw_title or not str(raw_title).strip():
        return None, ""

    clean_raw = " ".join(str(raw_title).split())
    if not is_wwr or ":" not in clean_raw:
        return None, clean_raw

    parts = clean_raw.split(":", 1)
    company_part = " ".join(parts[0].split())
    title_part = " ".join(parts[1].split())

    if not company_part or not title_part or len(company_part) < 2:
        return None, clean_raw

    if company_part.lower() in AMBIGUOUS_TITLE_PREFIXES:
        return None, clean_raw

    return company_part, title_part


class RssFeedConnector:
    """
    Concrete connector for RSS 2.0 and Atom syndication feeds.
    Parses standard XML item and entry nodes into raw opportunity mappings.
    Deterministic, complies with ExternalConnectorProtocol, reuses HttpTransport.
    """

    def __init__(
        self,
        feed_url: str,
        transport: HttpTransport,
        credential_provider: CredentialProviderProtocol | None = None,
        secret_name: str | None = None,
    ) -> None:
        if not feed_url or not str(feed_url).strip():
            raise ValueError("feed_url must be a non-empty string.")
        self._feed_url = str(feed_url).strip()
        self._transport = transport
        self._credential_provider = credential_provider
        self._secret_name = secret_name

    @property
    def feed_url(self) -> str:
        return self._feed_url

    def fetch_raw(
        self,
        since: datetime | None = None,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> ConnectorFetchResult:
        start_time = time.perf_counter()
        now = datetime.now(timezone.utc)

        headers: list[tuple[str, str]] = [
            ("Accept", "application/rss+xml, application/atom+xml, application/xml, text/xml"),
            ("User-Agent", "AIJobHunterBot/1.0"),
        ]

        if self._credential_provider and self._secret_name:
            secret = self._credential_provider.resolve_secret(self._secret_name)
            if secret:
                headers.append(("Authorization", f"Bearer {secret}"))

        req = ConnectorRequest(
            url=self._feed_url,
            method="GET",
            headers=tuple(headers),
            cursor=cursor,
            timeout=15.0,
        )

        try:
            resp = self._transport.execute(req)
            xml_text = resp.body
            if not xml_text:
                return ConnectorFetchResult(
                    raw_records=(),
                    status=ConnectorStatus.SUCCESS,
                    duration_ms=(time.perf_counter() - start_time) * 1000.0,
                    retrieved_at=now,
                )

            try:
                root = ET.fromstring(xml_text)
            except Exception as exc:
                raise ConnectorPayloadError(f"XML parse error in feed: {exc}") from exc

            records: list[dict[str, Any]] = []

            is_wwr_feed = "weworkremotely.com" in (self._feed_url or "").lower()

            # Check if RSS 2.0: <rss><channel><item>...
            channel_items = root.findall("./channel/item")
            if channel_items:
                for idx, item in enumerate(channel_items):
                    raw_title = _clean_text(item.findtext("title"))
                    link = _sanitize_link(item.findtext("link"))
                    guid = _clean_text(item.findtext("guid")) or link or f"item_{idx}"
                    pub_date = _clean_text(item.findtext("pubDate"))
                    desc = _clean_text(item.findtext("description")) or raw_title
                    author = _clean_text(item.findtext("author"))
                    company = _clean_text(item.findtext("company")) or author or ""
                    category = _clean_text(item.findtext("category"))

                    # WWR title extraction: "Company: Job Title"
                    item_is_wwr = is_wwr_feed or ("weworkremotely.com" in (link or "").lower())
                    title = raw_title
                    original_title = raw_title
                    if not company and item_is_wwr:
                        extracted_co, clean_title = parse_wwr_title(raw_title, is_wwr=True)
                        if extracted_co:
                            company = extracted_co
                            title = clean_title

                    rec: dict[str, Any] = {
                        "id": guid,
                        "title": title,
                        "company": company,
                        "url": link,
                        "content": desc,
                        "retrieved_at": now,
                        "metadata": {
                            "pubDate": pub_date,
                            "author": author,
                            "company": company,
                            "original_title": original_title,
                            "category": category,
                            "feed_format": "rss_2.0",
                        },
                    }
                    records.append(rec)
            else:
                # Check if Atom: <feed><entry>... (handle optional XML namespace)
                # Strip namespace tag prefix
                for child in root:
                    tag_name = child.tag.split("}")[-1] if "}" in child.tag else child.tag
                    if tag_name == "entry":
                        title = ""
                        link = ""
                        entry_id = ""
                        published = ""
                        content = ""
                        author = ""
                        company = ""

                        for sub in child:
                            sub_tag = sub.tag.split("}")[-1] if "}" in sub.tag else sub.tag
                            if sub_tag == "title":
                                title = _clean_text(sub.text)
                            elif sub_tag == "link":
                                link = _sanitize_link(sub.attrib.get("href") or sub.text)
                            elif sub_tag == "id":
                                entry_id = _clean_text(sub.text)
                            elif sub_tag in ("published", "updated"):
                                published = _clean_text(sub.text)
                            elif sub_tag in ("content", "summary"):
                                content = _clean_text(sub.text)
                            elif sub_tag == "author":
                                author = _clean_text(sub.findtext("name") or sub.text)
                            elif sub_tag == "company":
                                company = _clean_text(sub.text)

                        rec = {
                            "id": entry_id or link or f"atom_entry_{len(records)}",
                            "title": title,
                            "company": company or author,
                            "url": link,
                            "content": content or title,
                            "retrieved_at": now,
                            "metadata": {
                                "published": published,
                                "author": author,
                                "company": company or author,
                                "feed_format": "atom",
                            },
                        }
                        records.append(rec)

            if limit is not None and limit >= 0:
                records = records[:limit]

            duration_ms = (time.perf_counter() - start_time) * 1000.0
            return ConnectorFetchResult(
                raw_records=tuple(records),
                status=ConnectorStatus.SUCCESS,
                duration_ms=duration_ms,
                retrieved_at=now,
            )
        except ConnectorError as exc:
            duration_ms = (time.perf_counter() - start_time) * 1000.0
            status = (
                ConnectorStatus.RATE_LIMITED
                if "rate limit" in str(exc).lower()
                else (ConnectorStatus.AUTH_FAILED if "auth" in str(exc).lower() else ConnectorStatus.UNAVAILABLE)
            )
            return ConnectorFetchResult(
                raw_records=(),
                status=status,
                errors=(str(exc),),
                duration_ms=duration_ms,
                retrieved_at=now,
            )
        except Exception as exc:
            duration_ms = (time.perf_counter() - start_time) * 1000.0
            return ConnectorFetchResult(
                raw_records=(),
                status=ConnectorStatus.UNAVAILABLE,
                errors=(f"Unexpected feed connector error: {exc}",),
                duration_ms=duration_ms,
                retrieved_at=now,
            )
