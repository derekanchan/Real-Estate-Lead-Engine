from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

import yaml

DEFAULT_PROFILES_DIR = Path(__file__).resolve().parent.parent.parent / "profiles"


class ProfileConfigurationError(Exception):
    """Raised when a market YAML profile is missing or invalid."""


@dataclass(frozen=True, slots=True)
class MarketProfile:
    """Validated market configuration loaded from a YAML file in profiles/."""

    market: str
    name: str
    description: str
    currency: str
    postal_code_label: str
    postal_code_pattern: str
    property_types: tuple[str, ...]
    transaction_statuses: tuple[str, ...]
    locations: Mapping[str, tuple[str, ...]]
    high_intent_keywords: tuple[str, ...]
    property_signal_keywords: tuple[str, ...]
    negative_keywords: tuple[str, ...]
    required_fields: tuple[str, ...]
    optional_signal_fields: tuple[str, ...]
    scoring_weights: Mapping[str, float]
    thresholds: Mapping[str, float | int]
    compliance_fields: tuple[str, ...]
    rera_fields: Mapping[str, Any] = field(default_factory=dict)
    raw: Mapping[str, Any] = field(default_factory=dict)

    def matches_postal_code(self, code: str | None) -> bool:
        if not code:
            return False
        return bool(re.match(self.postal_code_pattern, str(code).strip()))

    def matches_rera_id(self, rera_id: str | None) -> bool:
        pattern = self.rera_fields.get("registration_pattern")
        if not pattern or not rera_id:
            return False
        return bool(re.match(str(pattern), str(rera_id).strip(), flags=re.IGNORECASE))


def _as_str_tuple(value: Any) -> tuple[str, ...]:
    if not value:
        return ()
    return tuple(str(item).strip() for item in value if str(item).strip())


def load_market_profile(
    profile_name: str | None = None,
    profiles_dir: Path | None = None,
) -> MarketProfile:
    """
    Load and validate a market profile from profiles/<profile_name>.yaml.
    Defaults to ACTIVE_PROFILE env var or 'us_real_estate'.
    """
    selected = (
        profile_name
        or os.getenv("ACTIVE_PROFILE", "").strip()
        or "us_real_estate"
    )
    base_dir = profiles_dir or DEFAULT_PROFILES_DIR
    candidate = base_dir / f"{selected}.yaml"
    if not candidate.exists():
        candidate_yml = base_dir / f"{selected}.yml"
        if candidate_yml.exists():
            candidate = candidate_yml
        else:
            raise ProfileConfigurationError(
                f"Market profile '{selected}' not found in {base_dir}."
            )

    with candidate.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)

    if not isinstance(data, Mapping):
        raise ProfileConfigurationError(
            f"Profile '{candidate.name}' must deserialize to a YAML mapping."
        )

    for required_key in ("market", "name", "currency", "keywords", "scoring_weights"):
        if required_key not in data:
            raise ProfileConfigurationError(
                f"Profile '{candidate.name}' missing required section '{required_key}'."
            )

    postal_pattern = str(data.get("postal_code_pattern") or ".*")
    try:
        re.compile(postal_pattern)
    except re.error as exc:
        raise ProfileConfigurationError(
            f"Invalid postal_code_pattern in '{candidate.name}': {exc}"
        ) from exc

    raw_weights = data.get("scoring_weights") or {}
    weights: dict[str, float] = {}
    for k, v in raw_weights.items():
        w = float(v)
        if w < 0.0:
            raise ProfileConfigurationError(
                f"Scoring weight '{k}' in '{candidate.name}' must be non-negative."
            )
        weights[str(k)] = w

    weight_sum = sum(weights.values())
    if not (0.99 <= weight_sum <= 1.01):
        raise ProfileConfigurationError(
            f"Scoring weights in '{candidate.name}' must sum to ~1.0 (got {weight_sum:.4f})."
        )

    raw_locations = data.get("locations") or {}
    locations = {
        str(k): _as_str_tuple(v)
        for k, v in raw_locations.items()
        if isinstance(v, (list, tuple))
    }

    keywords_section = data.get("keywords") or {}
    rera_section = data.get("rera_fields") or {}
    if isinstance(rera_section, Mapping) and rera_section.get("registration_pattern"):
        try:
            re.compile(str(rera_section["registration_pattern"]))
        except re.error as exc:
            raise ProfileConfigurationError(
                f"Invalid rera registration_pattern in '{candidate.name}': {exc}"
            ) from exc

    return MarketProfile(
        market=str(data["market"]).strip(),
        name=str(data["name"]).strip(),
        description=str(data.get("description") or "").strip(),
        currency=str(data["currency"]).strip().upper(),
        postal_code_label=str(data.get("postal_code_label") or "Postal code").strip(),
        postal_code_pattern=postal_pattern,
        property_types=_as_str_tuple(data.get("property_types")),
        transaction_statuses=_as_str_tuple(data.get("transaction_statuses")),
        locations=locations,
        high_intent_keywords=_as_str_tuple(keywords_section.get("high_intent")),
        property_signal_keywords=_as_str_tuple(keywords_section.get("property_signals")),
        negative_keywords=_as_str_tuple(keywords_section.get("negative_signals")),
        required_fields=_as_str_tuple(data.get("required_fields")) or ("id", "title", "location"),
        optional_signal_fields=_as_str_tuple(data.get("optional_signal_fields")),
        scoring_weights=weights,
        thresholds=dict(data.get("thresholds") or {}),
        compliance_fields=_as_str_tuple(data.get("compliance_fields")),
        rera_fields=dict(rera_section) if isinstance(rera_section, Mapping) else {},
        raw=dict(data),
    )
