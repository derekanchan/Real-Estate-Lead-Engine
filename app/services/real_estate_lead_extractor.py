from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field

from app.domain.evidence import Evidence, EvidenceCategory
from app.domain.raw_document import RawDocument

LeadIntent = Literal[
    "buy_end_use",
    "buy_investor",
    "rent",
    "commercial_buy",
    "commercial_lease",
    "low_intent",
    "unknown",
]

LeadPriority = Literal["high", "medium", "low"]

MIRA_ROAD_MICRO_MARKETS: tuple[str, ...] = (
    "Mira Road East",
    "Kanakia Road",
    "Beverly Park",
    "Shanti Park",
    "Hatkesh",
)

REAL_ESTATE_EXTRACTION_PROMPT = """You are a real-estate lead extraction engine for Indian property inquiries (focused on Mumbai / Thane and Mira Road micro-markets).

Extract the following structured JSON object from the raw lead text. Never invent facts not present in the message; use null when unknown.

Allowed intents:
- buy_end_use: buyer looking for personal residence / self-use flat or home
- buy_investor: buyer looking for investment, rental yield, ROI, pre-launch, or appreciation
- rent: residential tenant looking to rent/lease a flat
- commercial_buy: buyer seeking shop, office, showroom, plot, or commercial asset purchase
- commercial_lease: business/tenant seeking shop, office, showroom, or warehouse on lease/rent
- low_intent: casual browsing, spam, test message, no clear requirement, or "just checking"
- unknown: insufficient information to classify intent

Recognized Mira Road micro-markets (normalize casing exactly):
- Mira Road East
- Kanakia Road
- Beverly Park
- Shanti Park
- Hatkesh

Required JSON fields:
{
  "intent": "buy_end_use | buy_investor | rent | commercial_buy | commercial_lease | low_intent | unknown",
  "bhk": "string or null (e.g. '2 BHK', '1 BHK', '3 BHK', '1 RK')",
  "budget_text": "string or null (original budget phrase)",
  "budget_min_inr": "integer INR or null (e.g. 8500000 for 85L)",
  "budget_max_inr": "integer INR or null (e.g. 12000000 for 1.2 Cr)",
  "location_area": "string or null (prioritize Mira Road micro-markets)",
  "timeline": "string or null (e.g. 'within 2 months', 'ready to move', 'immediate')",
  "contact_name": "string or null (from greeting, signature like 'Regards, <Name>', or sender display name)",
  "contact_phone": "string or null",
  "contact_email": "string or null",
  "property_address": "string or null (full society/building/street/PIN address if present)"
}
"""

_LOCATION_PATTERNS: tuple[tuple[str, str], ...] = (
    # Mira Road micro-markets (priority order)
    ("Mira Road East", r"\bmira\s+road\s*(?:\(e\)|\be\.?|\beast)\b"),
    ("Kanakia Road", r"\bkanakia(?:\s+road)?\b"),
    ("Beverly Park", r"\bbeverly\s+park\b"),
    ("Shanti Park", r"\bshanti\s+park\b"),
    ("Hatkesh", r"\bhatkesh(?:\s+(?:udhyog|udyog)\s+nagar|\s+nagar)?\b"),
    # Adjacent corridors & broader markets
    ("Mira Road West", r"\bmira\s+road\s*(?:\(w\)|\bw\.?|\bwest)\b"),
    ("Mira Road", r"\bmira\s+road\b"),
    ("Mumbai / Thane Corridor", r"\bmumbai\s*/\s*thane\s+corridor\b"),
    ("Ghodbunder Road", r"\bghodbunder\s+road\b"),
    ("Thane West", r"\bthane\s+west\b"),
    ("Thane East", r"\bthane\s+east\b"),
    ("Lower Parel", r"\blower\s+parel\b"),
    ("Outer Ring Road", r"\bouter\s+ring\s+road\b"),
    ("Golf Course Extension", r"\bgolf\s+course\s+extension\b"),
    ("HITEC City", r"\bhitec\s+city\b"),
    ("Cyber City", r"\bcyber\s+city\b"),
    ("Sector 62", r"\bsector\s+62\b"),
    ("BKC", r"\bbkc\b"),
    ("Mumbai", r"\bmumbai\b"),
    ("Thane", r"\bthane\b"),
    ("Bengaluru", r"\bbengaluru\b|\bbangalore\b"),
    ("Whitefield", r"\bwhitefield\b"),
    ("Sarjapur", r"\bsarjapur\b"),
    ("Pune", r"\bpune\b"),
    ("Hinjewadi", r"\bhinjewadi\b"),
    ("Baner", r"\bbaner\b"),
    ("Hyderabad", r"\bhyderabad\b"),
    ("Gachibowli", r"\bgachibowli\b"),
    ("Gurugram", r"\bgurugram\b|\bgurgaon\b"),
    ("Noida", r"\bnoida\b"),
    ("Chennai", r"\bchennai\b"),
    ("Ahmedabad", r"\bahmedabad\b"),
    ("Downtown Austin", r"\bdowntown\s+austin\b"),
    ("Dallas-Fort Worth", r"\bdallas[\s-]+fort\s+worth\b"),
    ("Austin", r"\baustin\b"),
    ("Dallas", r"\bdallas\b"),
    ("Miami", r"\bmiami\b"),
    ("Brickell", r"\bbrickell\b"),
)

_UNIT_MULTIPLIERS: dict[str, int] = {
    "cr": 10_000_000,
    "crore": 10_000_000,
    "crores": 10_000_000,
    "l": 100_000,
    "lac": 100_000,
    "lacs": 100_000,
    "lakh": 100_000,
    "lakhs": 100_000,
    "k": 1_000,
    "thousand": 1_000,
}

_CURRENCY_PREFIX = r"(?:(?:inr|rs\.?|₹)\s*)"
_AMOUNT_UNIT = r"(cr(?:ores?)?|l(?:akhs?|acs?)?|k|thousand)"

_RANGE_BUDGET_RE = re.compile(
    rf"(?P<full>(?:{_CURRENCY_PREFIX})?(?P<min_num>\d+(?:,\d+)*(?:\.\d+)?)\s*(?P<min_unit>{_AMOUNT_UNIT})?"
    rf"\s*(?:to|–|—|-)\s*"
    rf"(?:{_CURRENCY_PREFIX})?(?P<max_num>\d+(?:,\d+)*(?:\.\d+)?)\s*(?P<max_unit>{_AMOUNT_UNIT})\b)",
    re.IGNORECASE,
)

_SINGLE_BUDGET_RE = re.compile(
    rf"(?P<full>(?:{_CURRENCY_PREFIX})?(?P<num>\d+(?:,\d+)*(?:\.\d+)?)\s*(?P<unit>{_AMOUNT_UNIT})\b)",
    re.IGNORECASE,
)

_EXPLICIT_RUPEE_RE = re.compile(
    rf"(?P<full>{_CURRENCY_PREFIX}(?P<num>\d[\d,]*(?:\.\d+)?)(?:\s*(?:per\s+month|/\s*mo(?:nth)?|pm))?)",
    re.IGNORECASE,
)

_BHK_RE = re.compile(
    r"\b((?:\d(?:\.\d)?\+?\s*(?:bhk|rk))|studio(?:\s+apartment)?)\b",
    re.IGNORECASE,
)

_TIMELINE_PATTERNS: tuple[str, ...] = (
    r"\b(?:immediate(?:ly)?|urgent(?:ly)?|asap|this\s+week|this\s+month)\b",
    r"\b(?:within|in)\s+(?:the\s+next\s+)?\d+(?:\s*[-–to]+\s*\d+)?\s*(?:days?|weeks?|months?|years?|yrs?)\b",
    r"\b\d+(?:\s*[-–to]+\s*\d+)?\s*(?:months?|weeks?)\s+(?:timeline|timeframe|horizon|possession)\b",
    r"\b(?:next\s+month|next\s+quarter|next\s+year|q[1-4]\s*20\d{2})\b",
    r"\b(?:ready[\s-]+to[\s-]+move|under[\s-]+construction|possession\s+(?:soon|by\s+\w+\s+\d{4}|\d{4}))\b",
)

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE_RE = re.compile(
    r"(?<!\w)(?:\+91[\s.-]?|91[\s.-]|0)?([6-9]\d{4}[\s.-]?\d{5}|[6-9]\d{2}[\s.-]?\d{3}[\s.-]?\d{4})(?!\w)"
)

_NAME_STOPWORDS: frozenset[str] = frozenset(
    {
        "admin",
        "team",
        "info",
        "support",
        "sales",
        "noreply",
        "no-reply",
        "buyer",
        "seller",
        "tenant",
        "owner",
        "sir",
        "madam",
        "hello",
        "hi",
        "hey",
        "dear",
        "regards",
        "thanks",
        "thank",
        "best",
        "cheers",
        "sincerely",
        "warm",
        "kind",
        "call",
        "phone",
        "mobile",
        "email",
        "mob",
        "contact",
        "budget",
        "timeline",
        "mira",
        "road",
        "east",
        "west",
        "kanakia",
        "beverly",
        "shanti",
        "park",
        "hatkesh",
        "thane",
        "mumbai",
        "looking",
        "interested",
        "calling",
        "writing",
        "reaching",
        "urgent",
        "property",
        "inquiry",
        "enquiry",
        "flat",
        "bhk",
    }
)

_SIGNOFF_RE = re.compile(
    r"^\s*(?:(?:warm|kind|best|with)\s+)?(?:regards|thanks(?:\s+(?:&|and)\s+regards|\s+a\s+lot)?|thank\s+you|sincerely|cheers|yours\s+(?:truly|sincerely)|best(?:\s+wishes)?)\s*[,:-]?\s*(.*)$",
    re.IGNORECASE,
)

_EXPLICIT_NAME_RE = re.compile(
    r"^\s*(?:contact\s+name|buyer\s+name|full\s+name|sender\s+name|name)\s*[:=-]\s*(.+)$",
    re.IGNORECASE,
)

_INTRO_NAME_RE = re.compile(
    r"\b(?:my\s+name\s+is|i\s+am|this\s+is)\s+([A-Z][a-z]{1,25}(?:\s+[A-Z][a-z]{1,25}){0,2})\b"
)

_EXPLICIT_ADDRESS_RE = re.compile(
    r"^\s*(?:property\s+address|site\s+address|full\s+address|location\s*/\s*address|address|society(?:\s+name)?|project(?:\s+name)?|building(?:\s+name)?)\s*[:=-]\s*(.+)$",
    re.IGNORECASE,
)

_ADDRESS_LINE_CUE_RE = re.compile(
    r"\b(?:flat\s*(?:no\.?|#)|shop\s*(?:no\.?|#)|office\s*(?:no\.?|#)|plot\s*(?:no\.?|#)|"
    r"unit\s*(?:no\.?|#)|wing\s+[a-z0-9]+|tower\s+[a-z0-9]+|floor\s+\d+|"
    r"building|residency|enclave|complex|arcade|heights|towers|apartment|apartments|"
    r"chs|co[\s-]?op|opp\.?|opposite|near\s+[A-Z]|behind\s+[A-Z]|sector\s*\d+|"
    r"pin(?:\s*code)?\s*[:=-]?\s*[1-9]\d{5})\b|\b40\d{4}\b",
    re.IGNORECASE,
)

_SENDER_DISPLAY_NAME_RE = re.compile(r'^\s*"?([^"<@]+?)"?\s*<[^>]+>')


class ExtractedRealEstateLead(BaseModel):
    """Structured real-estate lead payload extracted and scored by /api/v1/leads/ingest."""

    intent: LeadIntent = "unknown"
    bhk: str | None = None
    budget_text: str | None = None
    budget_min_inr: int | None = None
    budget_max_inr: int | None = None
    location_area: str | None = None
    timeline: str | None = None
    contact_name: str | None = None
    contact_phone: str | None = None
    contact_email: str | None = None
    property_address: str | None = None
    stage_a_score: float = Field(ge=0.0, le=100.0)
    stage_a_priority: LeadPriority
    recommendation: str


class RealEstateLeadExtractor:
    """Deterministic rule-based extractor for real-estate lead fields (prompt-ready for LLM swap-in)."""

    prompt_template: str = REAL_ESTATE_EXTRACTION_PROMPT

    def extract_fields(
        self,
        raw_content: str,
        *,
        subject: str | None = None,
        sender: str | None = None,
    ) -> dict[str, str | int | None]:
        combined = "\n".join(part for part in (subject or "", raw_content) if part).strip()

        intent = self._extract_intent(combined)
        bhk = self._extract_bhk(combined)
        budget_text, budget_min_inr, budget_max_inr = self._extract_budget(combined)
        location_area = self._extract_location_area(combined)
        timeline = self._extract_timeline(combined)
        contact_phone = self._extract_phone(combined)
        contact_email = self._extract_email(combined) or (self._extract_email(sender) if sender else None)
        contact_name = self._extract_contact_name(raw_content, sender=sender)
        property_address = self._extract_property_address(combined)

        return {
            "intent": intent,
            "bhk": bhk,
            "budget_text": budget_text,
            "budget_min_inr": budget_min_inr,
            "budget_max_inr": budget_max_inr,
            "location_area": location_area,
            "timeline": timeline,
            "contact_name": contact_name,
            "contact_phone": contact_phone,
            "contact_email": contact_email,
            "property_address": property_address,
        }

    def build_supplemental_evidence(
        self,
        document: RawDocument,
        extracted_fields: dict[str, str | int | None],
        existing_evidence: list[Evidence],
    ) -> list[Evidence]:
        """Convert extracted real-estate lead fields into DB-safe Evidence rows."""
        additions: list[Evidence] = []
        existing_keys = {(e.category, e.value.lower()) for e in existing_evidence}

        def _add(category: EvidenceCategory, value: str | None, supporting: str) -> None:
            if not value or not value.strip():
                return
            clean = value.strip()
            key = (category, clean.lower())
            if key in existing_keys:
                return
            existing_keys.add(key)
            additions.append(
                Evidence(
                    category=category,
                    value=clean,
                    supporting_text=supporting[:500],
                    source_document_id=document.id,
                    extracted_by="RealEstateLeadExtractor",
                )
            )

        intent = str(extracted_fields.get("intent") or "")
        if intent and intent != "unknown":
            _add(EvidenceCategory.SKILL, f"intent:{intent}", f"Classified lead intent: {intent}")

        bhk = extracted_fields.get("bhk")
        if isinstance(bhk, str):
            _add(EvidenceCategory.SKILL, bhk, f"Configuration requirement: {bhk}")

        budget_text = extracted_fields.get("budget_text")
        budget_max_inr = extracted_fields.get("budget_max_inr")
        if isinstance(budget_text, str):
            if isinstance(budget_max_inr, int) and budget_max_inr >= 100_000:
                lakhs = budget_max_inr / 100_000.0
                supporting_budget = f"Budget stated: {budget_text} ({lakhs:.1f} lakhs)"
            else:
                supporting_budget = f"Budget stated: {budget_text}"
            _add(EvidenceCategory.SALARY, budget_text, supporting_budget)

        location_area = extracted_fields.get("location_area")
        if isinstance(location_area, str):
            for loc in [part.strip() for part in location_area.split(",") if part.strip()]:
                _add(EvidenceCategory.LOCATION, loc, f"Location area: {location_area}")

        timeline = extracted_fields.get("timeline")
        if isinstance(timeline, str):
            _add(EvidenceCategory.SKILL, f"timeline:{timeline}", f"Timeline: {timeline}")

        contact_name = extracted_fields.get("contact_name")
        if isinstance(contact_name, str):
            _add(EvidenceCategory.CONTACT, contact_name, f"Contact name: {contact_name}")

        phone = extracted_fields.get("contact_phone")
        if isinstance(phone, str):
            _add(EvidenceCategory.CONTACT, phone, f"Contact phone: {phone}")

        email = extracted_fields.get("contact_email")
        if isinstance(email, str):
            _add(EvidenceCategory.CONTACT, email, f"Contact email: {email}")

        property_address = extracted_fields.get("property_address")
        if isinstance(property_address, str):
            _add(EvidenceCategory.LOCATION, property_address, f"Property address: {property_address}")

        return additions

    @staticmethod
    def _extract_intent(text: str) -> LeadIntent:
        lowered = text.lower()

        if re.search(
            r"\b(?:just\s+browsing|just\s+checking|not\s+looking\s+right\s+now|no\s+requirement|"
            r"test\s+entry|test\s+email|spam|unsubscribe|window\s+shopping|maybe\s+next\s+year)\b",
            lowered,
        ):
            return "low_intent"

        is_commercial = bool(
            re.search(
                r"\b(?:commercial|offices?|shops?|showrooms?|retail\s+space|warehouses?|"
                r"logistics|it\s+park|grade[\s-]+a|co[\s-]?working|workspace)\b",
                lowered,
            )
        )
        is_rent_or_lease = bool(
            re.search(
                r"\b(?:rent|rental|on\s+rent|for\s+rent|lease|leasing|on\s+lease|tenants?|"
                r"pg|paying\s+guest|monthly\s+rent|per\s+month)\b|/\s*mo(?:nth)?\b",
                lowered,
            )
        )
        is_investor = bool(
            re.search(
                r"\b(?:invest(?:or|ment|ing)?|roi|rental\s+yield|appreciation|"
                r"pre[\s-]+launch|portfolio|off[\s-]+market|bulk\s+deal|development\s+plots?|"
                r"resale\s+gain)\b",
                lowered,
            )
        )
        is_explicit_buy = bool(
            re.search(
                r"\b(?:buy(?:ing)?|purchase|for\s+sale|resale|acquisition|"
                r"own\s+use|self[\s-]+use|end[\s-]+use)\b",
                lowered,
            )
        )
        is_buy = bool(
            is_explicit_buy
            or re.search(
                r"\b(?:family|reside|flats?|apartments?|homes?|bhk|1\s*rk|"
                r"ready[\s-]+to[\s-]+move|under[\s-]+construction|possession|"
                r"down\s+payment|home\s+loan)\b",
                lowered,
            )
        )

        if is_commercial:
            if is_rent_or_lease and not is_explicit_buy:
                return "commercial_lease"
            return "commercial_buy"

        # Distinguish "rental yield" / investor language from residential tenant inquiries
        if is_investor and not re.search(
            r"\b(?:for\s+rent|on\s+rent|want\s+to\s+rent|looking\s+to\s+rent|tenants?)\b",
            lowered,
        ):
            return "buy_investor"

        if is_rent_or_lease and not is_explicit_buy:
            return "rent"

        if is_buy:
            return "buy_end_use"

        return "unknown"

    @staticmethod
    def _extract_bhk(text: str) -> str | None:
        match = _BHK_RE.search(text)
        if not match:
            return None
        raw = re.sub(r"\s+", " ", match.group(1)).strip().upper()
        if "STUDIO" in raw:
            return "Studio"
        return re.sub(r"(\d(?:\.\d)?\+?)\s*(BHK|RK)", r"\1 \2", raw)

    @staticmethod
    def _to_inr(num_str: str, unit: str | None) -> int | None:
        try:
            value = float(num_str.replace(",", ""))
        except ValueError:
            return None
        if unit:
            mult = _UNIT_MULTIPLIERS.get(unit.lower())
            if mult is None:
                return None
            return int(round(value * mult))
        return int(round(value))

    def _extract_budget(self, text: str) -> tuple[str | None, int | None, int | None]:
        # 1. Range match (e.g. "85L - 1.2 Cr", "80 lakh to 95 lakh", "₹25k-35k")
        range_match = _RANGE_BUDGET_RE.search(text)
        if range_match:
            budget_text = re.sub(r"\s+", " ", range_match.group("full")).strip()
            max_unit = range_match.group("max_unit")
            min_unit = range_match.group("min_unit") or max_unit
            min_val = self._to_inr(range_match.group("min_num"), min_unit)
            max_val = self._to_inr(range_match.group("max_num"), max_unit)
            if min_val is not None and max_val is not None and min_val > max_val:
                min_val, max_val = max_val, min_val
            return budget_text, min_val, max_val

        # 2. Single amount with unit (e.g. "1.5 Cr", "85 Lakhs", "35k")
        single_match = _SINGLE_BUDGET_RE.search(text)
        if single_match:
            unit = single_match.group("unit").lower()
            # Guard against matching stray "2026 k" / false positives: require unit context for bare 'k'
            if unit == "k":
                ctx_start = max(0, single_match.start() - 20)
                context = text[ctx_start : single_match.end()].lower()
                if not any(tok in context for tok in ("budget", "rent", "₹", "rs", "inr", "price", "pm", "month")):
                    single_match = None
            if single_match is not None:
                budget_text = re.sub(r"\s+", " ", single_match.group("full")).strip()
                val = self._to_inr(single_match.group("num"), single_match.group("unit"))
                return budget_text, val, val

        # 3. Explicit currency number (e.g. "₹35,000/month", "Rs. 45000")
        rupee_match = _EXPLICIT_RUPEE_RE.search(text)
        if rupee_match:
            budget_text = re.sub(r"\s+", " ", rupee_match.group("full")).strip()
            val = self._to_inr(rupee_match.group("num"), None)
            if val is not None and val >= 1_000:
                return budget_text, val, val

        return None, None, None

    @staticmethod
    def _extract_location_area(text: str) -> str | None:
        matched: list[str] = []
        for label, pattern in _LOCATION_PATTERNS:
            if re.search(pattern, text, flags=re.IGNORECASE):
                if label == "Mira Road" and any(m.startswith("Mira Road ") for m in matched):
                    continue
                if label == "Thane" and any(m.startswith("Thane ") for m in matched):
                    continue
                if label not in matched:
                    matched.append(label)

        if not matched:
            return None
        return ", ".join(matched)

    @staticmethod
    def _extract_timeline(text: str) -> str | None:
        for pattern in _TIMELINE_PATTERNS:
            match = re.search(pattern, text, flags=re.IGNORECASE)
            if match:
                return re.sub(r"\s+", " ", match.group(0)).strip()
        return None

    @staticmethod
    def _extract_phone(text: str) -> str | None:
        match = _PHONE_RE.search(text)
        if not match:
            return None
        digits = re.sub(r"\D", "", match.group(0))
        if len(digits) == 12 and digits.startswith("91"):
            return f"+91 {digits[2:]}"
        if len(digits) == 11 and digits.startswith("0"):
            return digits[1:]
        if len(digits) == 10:
            return digits
        return match.group(0).strip()

    @staticmethod
    def _extract_email(text: str) -> str | None:
        match = _EMAIL_RE.search(text)
        return match.group(0).lower() if match else None

    @staticmethod
    def _clean_candidate_name(raw: str) -> str | None:
        if not raw:
            return None
        # Strip inline email/phone/brackets/separators that often share a signature line
        cleaned = _EMAIL_RE.sub("", raw)
        cleaned = _PHONE_RE.sub("", cleaned)
        cleaned = re.split(r"[|<(\r\n]", cleaned, maxsplit=1)[0]
        cleaned = re.sub(r"^(?:mr|mrs|ms|dr|shri|smt)\.?\s+", "", cleaned.strip(), flags=re.IGNORECASE)
        cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,.;:-–—\t\"'")
        if not cleaned or len(cleaned) < 2 or len(cleaned) > 60:
            return None
        if re.search(r"\d", cleaned):
            return None
        tokens = cleaned.split()
        if len(tokens) > 4:
            return None
        if not all(re.fullmatch(r"[A-Za-z][A-Za-z'.-]*", tok) for tok in tokens):
            return None
        lowered_tokens = [t.lower().strip("'.") for t in tokens]
        if any(t in _NAME_STOPWORDS for t in lowered_tokens):
            return None
        # Reject single lowercase word (e.g. prose fragment), preserve normal proper names
        if len(tokens) == 1 and cleaned.islower():
            return None
        return cleaned

    def _extract_contact_name(self, text: str, *, sender: str | None = None) -> str | None:
        lines = [line.strip() for line in text.splitlines() if line.strip()]

        # 1. Explicit labelled field (e.g. "Name: Rajesh Sharma")
        for line in lines:
            match = _EXPLICIT_NAME_RE.match(line)
            if match:
                name = self._clean_candidate_name(match.group(1))
                if name:
                    return name

        # 2. Signature / sign-off line (scan from bottom up so trailing signature wins)
        for idx in range(len(lines) - 1, -1, -1):
            match = _SIGNOFF_RE.match(lines[idx])
            if not match:
                continue
            same_line = match.group(1).strip()
            if same_line:
                name = self._clean_candidate_name(same_line)
                if name:
                    return name
            # Look at the next 1-2 non-empty lines after "Regards,"
            for offset in (1, 2):
                if idx + offset < len(lines):
                    candidate = self._clean_candidate_name(lines[idx + offset])
                    if candidate:
                        return candidate

        # 3. Greeting / self-introduction (e.g. "My name is Priya Nair", "I am Amit Patel")
        intro_match = _INTRO_NAME_RE.search(text)
        if intro_match:
            name = self._clean_candidate_name(intro_match.group(1))
            if name:
                return name

        # 4. Sender header display name (e.g. "Rajesh Sharma <rajesh@example.com>")
        if sender:
            sender_match = _SENDER_DISPLAY_NAME_RE.match(sender)
            if sender_match:
                name = self._clean_candidate_name(sender_match.group(1))
                if name:
                    return name

        return None

    @staticmethod
    def _extract_property_address(text: str) -> str | None:
        lines = [line.strip() for line in text.splitlines() if line.strip()]

        # 1. Explicit address/project/society label line
        for line in lines:
            match = _EXPLICIT_ADDRESS_RE.match(line)
            if match:
                val = re.sub(r"\s+", " ", match.group(1)).strip(" ,.;:-")
                if len(val) >= 5:
                    return val[:250]

        # 2. Fallback: first line containing clear street/building/society/PIN cues
        for line in lines:
            if _EMAIL_RE.search(line) and len(line) < 60:
                continue
            if re.match(r"^\s*(?:from|to|subject|cc|bcc|date|phone|mobile|call|budget|timeline|regards|thanks)\s*[:,-]", line, re.IGNORECASE):
                continue
            if _ADDRESS_LINE_CUE_RE.search(line):
                cleaned = _PHONE_RE.sub("", _EMAIL_RE.sub("", line))
                cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,.;:-")
                if 10 <= len(cleaned) <= 250:
                    return cleaned

        return None
