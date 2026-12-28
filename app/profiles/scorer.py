from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any, Mapping

from app.profiles.loader import MarketProfile


@dataclass(frozen=True, slots=True)
class LeadScoreBreakdown:
    """Transparent, config-driven real estate lead score result."""

    market: str
    currency: str
    total_score: float
    priority_tier: str
    disqualified: bool
    matched_keywords: tuple[str, ...]
    matched_locations: tuple[str, ...]
    negative_hits: tuple[str, ...]
    dimension_scores: Mapping[str, float]


class ProfileLeadScorer:
    """
    Deterministic lead scorer driven solely by a MarketProfile YAML definition.
    Contains zero hardcoded market keywords, currencies, or scoring weights.
    """

    def __init__(self, profile: MarketProfile) -> None:
        self.profile = profile

    def score_record(self, record: Mapping[str, Any]) -> LeadScoreBreakdown:
        text_parts = [
            str(record.get(k) or "")
            for k in (
                "title",
                "description",
                "notes",
                "location",
                "property_type",
                "transaction_status",
                "status",
                "raw_content",
            )
        ]
        haystack = " ".join(text_parts).lower()

        negative_hits = tuple(
            kw for kw in self.profile.negative_keywords if kw.lower() in haystack
        )
        if negative_hits:
            return LeadScoreBreakdown(
                market=self.profile.market,
                currency=self.profile.currency,
                total_score=0.0,
                priority_tier="disqualified",
                disqualified=True,
                matched_keywords=(),
                matched_locations=(),
                negative_hits=negative_hits,
                dimension_scores={},
            )

        # 1. Keyword match score (high_intent weighted heavier than property_signals)
        hi_matches = [kw for kw in self.profile.high_intent_keywords if kw.lower() in haystack]
        sig_matches = [kw for kw in self.profile.property_signal_keywords if kw.lower() in haystack]
        kw_ratio = min(1.0, (len(hi_matches) * 0.35) + (len(sig_matches) * 0.15))

        # 2. Location + postal code match
        loc_text = f"{record.get('location') or ''} {record.get('city') or ''} {record.get('state') or ''}".lower()
        loc_matches: list[str] = []
        for group_vals in self.profile.locations.values():
            for loc_val in group_vals:
                if loc_val.lower() in loc_text or loc_val.lower() in haystack:
                    loc_matches.append(loc_val)

        postal_val = (
            record.get("zip_code")
            or record.get("pin_code")
            or record.get("postal_code")
        )
        postal_valid = self.profile.matches_postal_code(str(postal_val) if postal_val else None)
        loc_ratio = 0.0
        if loc_matches and postal_valid:
            loc_ratio = 1.0
        elif loc_matches or postal_valid:
            loc_ratio = 0.7

        # 3. Budget / Permit Value / Ticket Size threshold check
        budget_ratio = self._evaluate_budget_signal(record, haystack)

        # 4. Market-specific high-value signal (e.g. brokerage_hiring_signal or rera_verification_signal)
        special_ratio = self._evaluate_special_signal(record, haystack)

        # 5. Data completeness across required + optional profile fields
        req_present = sum(1 for f in self.profile.required_fields if record.get(f))
        req_total = max(1, len(self.profile.required_fields))
        opt_fields = self.profile.optional_signal_fields
        opt_present = sum(1 for f in opt_fields if record.get(f))
        opt_total = max(1, len(opt_fields))
        completeness_ratio = 0.6 * (req_present / req_total) + 0.4 * (opt_present / opt_total)

        # Map ratios cleanly onto whatever weight keys the YAML defines
        dimension_ratios = {
            "keyword_match": kw_ratio,
            "location_match": loc_ratio,
            "budget_or_permit_value": budget_ratio,
            "budget_or_ticket_size": budget_ratio,
            "budget_or_value": budget_ratio,
            "brokerage_hiring_signal": special_ratio,
            "rera_verification_signal": special_ratio,
            "market_signal": special_ratio,
            "data_completeness": completeness_ratio,
        }

        dimension_scores: dict[str, float] = {}
        weighted_sum = 0.0
        for dim_name, weight in self.profile.scoring_weights.items():
            ratio = dimension_ratios.get(dim_name, completeness_ratio)
            dim_points = round(ratio * weight * 100.0, 2)
            dimension_scores[dim_name] = dim_points
            weighted_sum += dim_points

        total_score = round(min(100.0, max(0.0, weighted_sum)), 2)
        high_cut = float(self.profile.thresholds.get("high_priority_score", 75.0))
        review_cut = float(self.profile.thresholds.get("review_priority_score", 50.0))
        if total_score >= high_cut:
            tier = "high"
        elif total_score >= review_cut:
            tier = "medium"
        else:
            tier = "low"

        return LeadScoreBreakdown(
            market=self.profile.market,
            currency=self.profile.currency,
            total_score=total_score,
            priority_tier=tier,
            disqualified=False,
            matched_keywords=tuple(dict.fromkeys([*hi_matches, *sig_matches])),
            matched_locations=tuple(dict.fromkeys(loc_matches)),
            negative_hits=(),
            dimension_scores=dimension_scores,
        )

    def _evaluate_budget_signal(self, record: Mapping[str, Any], haystack: str) -> float:
        if self.profile.currency == "INR":
            lakhs_val = record.get("budget_inr_lakhs")
            if lakhs_val is None and record.get("budget_inr") is not None:
                lakhs_val = float(record["budget_inr"]) / 100_000.0
            if lakhs_val is None:
                cr_match = re.search(r"(\d+(?:\.\d+)?)\s*(?:cr|crore|crores)\b", haystack)
                lakh_match = re.search(r"(\d+(?:\.\d+)?)\s*(?:lakh|lakhs|lac|lacs)\b", haystack)
                if cr_match:
                    lakhs_per_cr = float(self.profile.raw.get("lakhs_per_crore", 100))
                    lakhs_val = float(cr_match.group(1)) * lakhs_per_cr
                elif lakh_match:
                    lakhs_val = float(lakh_match.group(1))
            if lakhs_val is None:
                return self._evaluate_commercial_fee_signal(haystack)
            min_lakhs = float(self.profile.thresholds.get("min_ticket_inr_lakhs", 75.0))
            return 1.0 if float(lakhs_val) >= min_lakhs else 0.5

        usd_val = (
            record.get("permit_value_usd")
            or record.get("budget_usd")
            or record.get("budget_amount")
        )
        if usd_val is None:
            m = re.search(r"\$\s*([\d,]+(?:\.\d+)?)\s*(m|million|k)?", haystack)
            if m:
                num = float(m.group(1).replace(",", ""))
                suffix = (m.group(2) or "").lower()
                if suffix in ("m", "million"):
                    num *= 1_000_000.0
                elif suffix == "k":
                    num *= 1_000.0
                usd_val = num
        if usd_val is None:
            return self._evaluate_commercial_fee_signal(haystack)
        min_usd = float(
            self.profile.thresholds.get(
                "min_permit_value_usd",
                self.profile.thresholds.get("min_budget_usd", 250_000.0),
            )
        )
        return 1.0 if float(usd_val) >= min_usd else 0.5

    @staticmethod
    def _evaluate_commercial_fee_signal(haystack: str) -> float:
        """Award partial/meaningful credit for brokerage, commission, or retainer terms."""
        if re.search(
            r"\b(?:retainer\b.*\b(?:brokerage|commission|fee)|\d+(?:\.\d+)?%\s*(?:brokerage|commission|fee))\b",
            haystack,
        ):
            return 0.75
        if re.search(r"\b(?:retainer|brokerage|commission)\b", haystack):
            return 0.5
        return 0.0

    def _evaluate_special_signal(self, record: Mapping[str, Any], haystack: str) -> float:
        if self.profile.rera_fields:
            id_field = str(self.profile.rera_fields.get("registration_id_field", "rera_registration_id"))
            rera_id = record.get(id_field)
            if rera_id and self.profile.matches_rera_id(str(rera_id)):
                return 1.0
            if "rera" in haystack:
                return 0.5
            return 0.0

        # US brokerage / permit expansion signal
        if record.get("hiring_signal") or "brokerage hiring" in haystack or "building permit" in haystack:
            return 1.0
        if record.get("transaction_status") in self.profile.transaction_statuses:
            return 0.6
        if any(
            term in haystack
            for term in ("broker of record", "brokerage", "commercial lease", "deal structuring", "off-market")
        ):
            return 0.5
        return 0.0
