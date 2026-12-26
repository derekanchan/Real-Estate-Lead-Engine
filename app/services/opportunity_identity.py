from __future__ import annotations

import hashlib
import re
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse


# Common marketing and click-tracking query parameters to strip safely
TRACKING_PARAMS: frozenset[str] = frozenset({
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "ref",
    "fbclid",
    "gclid",
    "trk",
    "trackingid",
    "src",
    "mc_cid",
    "mc_eid",
    "_hsenc",
    "_hsmi",
})


def normalize_canonical_url(url: str | None) -> str | None:
    """
    Deterministic canonical URL normalization:
    - Strips whitespace.
    - Lowercases scheme and hostname.
    - Strips default ports (:80 for http, :443 for https).
    - Removes URL fragments (#...).
    - Removes trailing slashes from path (except single '/').
    - Removes known tracking query parameters while preserving meaningful query parameters sorted alphabetically.
    - Returns None for empty/whitespace/malformed URLs without raising exceptions.
    """
    if not url or not str(url).strip():
        return None

    cleaned = str(url).strip()

    try:
        parsed = urlparse(cleaned)
        scheme = parsed.scheme.lower()
        if not scheme:
            # If no scheme, default to https for parsing
            parsed = urlparse("https://" + cleaned)
            scheme = "https"

        netloc = parsed.netloc.lower()

        # Remove default ports
        if (scheme == "http" and netloc.endswith(":80")) or (scheme == "https" and netloc.endswith(":443")):
            netloc = netloc.rsplit(":", 1)[0]

        # Path normalization: strip trailing slash if length > 1
        path = parsed.path
        if len(path) > 1 and path.endswith("/"):
            path = path.rstrip("/")

        # Query param normalization: remove tracking params, sort remainder
        query_pairs = parse_qsl(parsed.query, keep_blank_values=True)
        filtered_pairs = [
            (k, v) for k, v in query_pairs
            if k.lower() not in TRACKING_PARAMS
        ]
        filtered_pairs.sort(key=lambda x: x[0])
        clean_query = urlencode(filtered_pairs)

        # Rebuild without fragment
        canonical = urlunparse((
            scheme,
            netloc,
            path or "/",
            "",
            clean_query,
            "",
        ))

        return canonical
    except Exception:
        # If parsing fails for any reason, safely return cleaned string without query/fragment
        return cleaned.split("#", 1)[0].split("?", 1)[0].rstrip("/")


def compute_canonical_fingerprint(
    title: str | None,
    company: str | None,
    location: str | None = None,
    employment_type: str | None = None,
) -> str:
    """
    Deterministic canonical fingerprint computation:
    - Normalizes title, company, location, and employment type.
    - Strips excessive whitespace and punctuation variations.
    - Computes SHA-256 over stable canonical key-value string.
    """
    norm_title = _normalize_text_field(title)
    norm_company = _normalize_company_name(company)
    norm_location = _normalize_text_field(location)
    norm_type = _normalize_text_field(employment_type)

    canonical_repr = (
        f"title={norm_title}|"
        f"company={norm_company}|"
        f"location={norm_location}|"
        f"type={norm_type}"
    )

    return hashlib.sha256(canonical_repr.encode("utf-8")).hexdigest()


def _normalize_text_field(val: str | None) -> str:
    if not val:
        return "none"
    s = str(val).strip().lower()
    # Replace multiple spaces/hyphens with single space
    s = re.sub(r"[\s\-_]+", " ", s)
    return s if s else "none"


def _normalize_company_name(val: str | None) -> str:
    if not val:
        return "none"
    s = str(val).strip().lower()
    # Strip common corporate suffixes for matching
    s = re.sub(r"\b(inc|llc|corp|corporation|ltd|limited|co|technologies|tech)\b\.?", "", s)
    s = re.sub(r"[\s\-_,.]+", " ", s).strip()
    return s if s else "none"
