from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from typing import Sequence


class CapabilityTier(Enum):
    """Tier hierarchy for operator professional capabilities."""

    PRIMARY = "primary"
    SECONDARY = "secondary"
    TECHNICAL_SUPPORT = "technical_support"


class RoleFitClassification(Enum):
    """Classification of professional role alignment."""

    CORE_FIT = "core_fit"
    ADJACENT_FIT = "adjacent_fit"
    SUPPORT_FIT = "support_fit"
    LOW_FIT_TECHNICAL = "low_fit_technical"
    DISQUALIFIED = "disqualified"


# Canonical definition of the operator's professional capability hierarchy
PRIMARY_CAPABILITIES: tuple[str, ...] = (
    "Digital Marketing",
    "SEO",
    "AI Marketing",
    "Marketing Automation",
    "WordPress",
)

SECONDARY_CAPABILITIES: tuple[str, ...] = (
    "Content Strategy",
    "Copywriting",
    "AI-Assisted Marketing Operations",
)

TECHNICAL_SUPPORT_CAPABILITIES: tuple[str, ...] = (
    "HTML",
    "CSS",
    "JavaScript",
    "Python",
)

# Deterministic patterns for technical engineering roles that lack marketing/SEO/growth context
# Deterministic patterns for technical engineering roles that lack marketing/SEO/growth context
TECHNICAL_ENGINEERING_TITLE_PATTERNS: tuple[str, ...] = (
    r"\b(?:software|backend|frontend|full[\s-]stack|python|javascript|react|golang|rust|ruby|rails|node|c\+\+|java|php|mobile|ios|android|web)\s+(?:software\s+)?(?:engineer|developer)\b",
    r"\b(?:software\s+engineer|software\s+developer|web\s+developer|backend\s+developer|frontend\s+developer|full[\s-]stack\s+developer)\b",
    r"\b(?:golang|python|react|rails|node|rust|ruby)\s+developer\b",
    r"\b(?:devops|devops\s+engineer|site\s+reliability\s+engineer|sre|systems?\s+engineer|infrastructure\s+engineer|platform\s+engineer|cloud\s+engineer)\b",
    r"\b(?:data\s+engineer|machine\s+learning\s+engineer|ml\s+engineer|ai\s+engineer|senior\s+ai\s+engineer|data\s+scientist)\b",
    r"\b(?:solutions?\s+architect|enterprise\s+architect|cloud\s+architect|software\s+architect|systems?\s+architect|data\s+architect)\b",
    r"\b(?:qa\s+engineer|quality\s+assurance\s+engineer|quality\s+assurance|test\s+engineer)\b",
    r"\b(?:security\s+(?:software\s+)?engineer|support\s+(?:software\s+)?engineer|engineering\s+manager)\b",
    r"\b(?:kernel|firmware|embedded\s+software|storage\s+systems|distributed\s+systems)\b",
    r"\b(?:programmer|coder|sysadmin|system\s+administrator)\b",
    r"\b(?:senior\s+|junior\s+|lead\s+|principal\s+|staff\s+|core\s+|web\s+|software\s+)?developer\b(?!\s+(?:documentation|portal|dashboard|experience|relations|advocate|community|tools\s+writer))\b",
    r"\bseo\s+(?:software\s+)?(?:engineer|developer)\b",
    r"\bseo\s+platform\s+developer\b",
    r"\bwordpress\s+(?:software\s+)?(?:engineer|developer)\b",
    r"\bmartech\s+engineer\b",
    r"\bmarketing\s+automation\s+engineer\b",
    r"\b(?:martech|marketing\s+technology|ai\s+marketing|digital\s+marketing)\s+(?:software\s+)?(?:engineer|developer)\b",
    r"\bdeveloper\s*[-—]\s*(?:seo|marketing|martech|wordpress|ai|geo|aeo)\b",
    r"\b(?:seo|marketing|martech)\s+(?:software\s+)?architect\b",
    # Solutions engineering / technical implementation / customer engineering
    r"\b(?:customer\s+engineer|senior\s+customer\s+engineer)\b",
    r"\b(?:solutions?\s+engineer|solution\s+lead|technical\s+solutions?\s+lead)\b",
    r"\b(?:implementation\s+engineer|integration\s+engineer|technical\s+implementation\s+lead)\b",
    r"\b(?:technical\s+account\s+manager)\b",
)

# Deterministic patterns for genuine functional marketing role occupations
FUNCTIONAL_MARKETING_ROLE_PATTERNS: tuple[str, ...] = (
    r"\b(?:marketing\s+manager|marketing\s+specialist|marketing\s+lead|marketing\s+director|marketing\s+strategist|marketing\s+consultant|marketing\s+coordinator|marketing\s+associate|marketing\s+team\s+lead)\b",
    r"\b(?:product\s+marketing\s+manager|product\s+marketing\s+specialist|product\s+marketing\s+lead|product\s+marketing\s+director|product\s+marketing|pmm)\b",
    r"\b(?:technical\s+product\s+marketing\s+manager|technical\s+product\s+marketing)\b",
    r"\b(?:partner\s+marketing\s+manager|partner\s+marketing\s+specialist|partner\s+marketing\s+lead|partner\s+marketing)\b",
    r"\b(?:marketing\s+communications\s+manager|marketing\s+communications\s+specialist|marketing\s+communications|marketing\s+comms)\b",
    r"\b(?:seo\s+manager|seo\s+specialist|seo\s+lead|seo\s+strategist|seo\s+consultant|seo\s+director|technical\s+seo\s+specialist|technical\s+seo\s+manager)\b",
    r"\b(?:growth\s+manager|growth\s+specialist|growth\s+lead|growth\s+strategist|growth\s+director|growth\s+marketing\s+manager|growth\s+marketing\s+specialist|growth\s+marketing\s+lead)\b",
    r"\b(?:performance\s+marketing\s+manager|performance\s+marketing\s+specialist|performance\s+marketing\s+lead)\b",
    r"\b(?:content\s+manager|content\s+strategist|content\s+lead|content\s+director|content\s+marketing\s+manager|content\s+marketing\s+specialist|content\s+marketing\s+lead)\b",
    r"\b(?:head\s+of\s+marketing|head\s+of\s+growth|head\s+of\s+seo|head\s+of\s+content)\b",
    r"\b(?:digital\s+marketing\s+manager|digital\s+marketing\s+specialist|digital\s+marketing\s+director|digital\s+marketing\s+lead|digital\s+marketing\s+coordinator)\b",
    r"\b(?:ai\s+marketing(?:\s*(?:&|and)?\s*automation)?\s+(?:manager|specialist|lead|strategist|consultant|director))\b",
    r"\b(?:marketing\s+automation\s+manager|marketing\s+automation\s+specialist|marketing\s+automation\s+lead|marketing\s+automation\s+consultant)\b",
    r"\b(?:lifecycle\s+marketing\s+manager|lifecycle\s+marketing\s+specialist|email\s+marketing\s+manager|email\s+marketing\s+specialist|crm\s+marketing\s+manager|crm\s+marketing\s+specialist)\b",
    r"\b(?:wordpress\s+seo\s+specialist|wordpress\s+marketing\s+specialist|wordpress\s+content\s+manager|wordpress\s+manager|wordpress\s+content\s+specialist)\b",
    r"\b(?:ai\s+workflow\s+specialist|ai\s+workflow\s+consultant|ai\s+workflows\s+consultant)\b",
    r"\b(?:copywriter|conversion\s+copywriter|seo\s+copywriter)\b",
    r"\b(?:marketing\s+operations\s+specialist|marketing\s+operations\s+manager|marketing\s+ops)\b",
    r"\b(?:geo\s+specialist|geo\s+manager|geo\s+strategist|generative\s+engine\s+optimization\s+specialist|generative\s+search\s+optimization\s+specialist|ai\s+search\s+optimization\s+specialist|ai\s+search\s+optimization\s+manager|answer\s+engine\s+optimization\s+consultant|aeo\s+specialist|martech\s+specialist|marketing\s+technology\s+specialist|marketing\s+technology\s+manager)\b",
    # Stage 7.2 refinements for authentic marketing specializations
    r"\b(?:gtm\s+(?:operations|specialist|lead|manager|product\s+manager)|go-to-market\s+operations)\b",
    r"\b(?:performance\s+media\s+analyst|media\s+analyst|paid\s+media\s+analyst)\b",
    r"\b(?:public\s+relations\s+specialist|digital\s+media\s+public\s+relations|pr\s+specialist)\b",
    r"\b(?:product\s+manager\s*[-—,]\s*growth|growth\s+product\s+manager|senior\s+product\s+manager\s*[-—,]\s*growth)\b",
    r"\b(?:events?\s+marketing\s+manager|events?\s+marketing\s+specialist|event\s+marketing)\b",
)

# Deterministic patterns for non-marketing occupational domains (HR, payroll, finance, sales, CS)
NON_MARKETING_OCCUPATION_PATTERNS: tuple[str, ...] = (
    r"\b(?:benefits\s+operations|benefits\s+specialist|payroll|mobility\s+specialist|relocation|human\s+resources|\bhr\b|people\s+operations|time\s+and\s+attendance|talent\s+acquisition|recruiter)\b",
    r"\b(?:commercial\s+finance|finance\s+manager|financial\s+analyst|fp&a|accounting|accountant|billing|accounts\s+payable|accounts\s+receivable)\b",
    r"\b(?:account\s+manager|account\s+management|sales\s+manager|sales\s+director|sales\s+executive|business\s+development|bdr|sdr)\b",
    r"\b(?:customer\s+success|client\s+services|customer\s+support|customer\s+experience|support\s+specialist)\b",
    r"\b(?:facilities|office\s+manager|receptionist|administrative\s+assistant|admin\s+assistant|executive\s+assistant|operations\s+coordinator)\b",
    r"\b(?:product\s+designer|ux\s+designer|ui\s+designer|visual\s+designer|graphic\s+designer|ux\s+researcher)\b",
    r"\b(?:product\s+manager|technical\s+product\s+manager|group\s+product\s+manager|principal\s+product\s+manager)\b",
)

# Deterministic patterns for IT / Business Systems Analyst roles
SYSTEMS_ANALYST_PATTERNS: tuple[str, ...] = (
    r"\b(?:business\s+systems\s+analyst|systems?\s+analyst|crm\s+analyst|crm\s+administrator|salesforce\s+administrator)\b",
)

# Explicit patterns for prohibited non-marketing occupations
EXCLUDED_ROLE_PATTERNS: tuple[str, ...] = (
    r"\baccount\s+executive\b",
    r"\brecruiter\b",
    r"\btalent\s+acquisition\b",
    r"\bsales\s+manager\b",
    r"\bcorporate\s+counsel\b",
    r"\bsales\s+operations\b",
    r"\bsales\s+executive\b",
    r"\baccountant\b",
    r"\baccounts\s+payable\b",
    r"\baccounts\s+receivable\b",
)

# Backward-compatible marketing identity pattern collection
MARKETING_IDENTITY_PATTERNS: tuple[str, ...] = FUNCTIONAL_MARKETING_ROLE_PATTERNS


@dataclass(frozen=True, slots=True)
class CapabilityMatchResult:
    """Detailed breakdown of matched capability groups and role classification."""

    role_fit: RoleFitClassification
    primary_matched: tuple[str, ...]
    secondary_matched: tuple[str, ...]
    technical_support_matched: tuple[str, ...]
    primary_score: float
    secondary_score: float
    technical_support_score: float
    weighted_capability_score: float
    is_pure_technical_role: bool
    explanation: str
    is_marketing_identity: bool = False


def classify_role_and_capabilities(
    job_title: str,
    job_content: str,
    extracted_skills: Sequence[str],
    is_disqualified: bool = False,
) -> CapabilityMatchResult:
    """
    Deterministically classify role fit and compute weighted capability scores.
    Weights: PRIMARY = 50%, SECONDARY = 30%, TECHNICAL SUPPORT = 20%.
    Enforces Role-Fit Gate: Pure technical engineering roles are capped as LOW_FIT_TECHNICAL.
    """
    title_lower = job_title.lower()
    has_explicit_exclusion = is_disqualified or any(re.search(pat, title_lower) for pat in EXCLUDED_ROLE_PATTERNS)

    if has_explicit_exclusion:
        return CapabilityMatchResult(
            role_fit=RoleFitClassification.DISQUALIFIED,
            primary_matched=(),
            secondary_matched=(),
            technical_support_matched=(),
            primary_score=0.0,
            secondary_score=0.0,
            technical_support_score=0.0,
            weighted_capability_score=0.0,
            is_pure_technical_role=False,
            explanation=f"Role ({job_title}) is disqualified due to explicit exclusions.",
            is_marketing_identity=False,
        )

    all_text = f"{job_title} {job_content}".lower()
    skills_lower = {s.lower() for s in extracted_skills}

    # Check for technical engineering identity vs genuine functional marketing occupation
    has_tech_engineering_title = any(re.search(pat, title_lower) for pat in TECHNICAL_ENGINEERING_TITLE_PATTERNS)
    has_functional_marketing_role = any(re.search(pat, title_lower) for pat in FUNCTIONAL_MARKETING_ROLE_PATTERNS)

    # Hybrid / Mixed Title Handling
    if re.search(r"\btechnical\s+product\s+marketing\b", title_lower):
        has_functional_marketing_role = True
        has_tech_engineering_title = False

    is_wordpress_dev = bool(re.search(r"\bwordpress\s+(?:software\s+)?(?:engineer|developer)\b", title_lower))
    if is_wordpress_dev:
        content_lower = job_content.lower()
        has_mkt_cms_resp = any(k in content_lower for k in ("seo", "content", "marketing", "analytics", "landing page", "conversion", "cms management", "blog"))
        has_pure_php_eng = any(k in content_lower for k in ("php rest", "custom plugins", "plugin development", "backend php", "theme engineering", "core php", "php endpoints"))
        if has_mkt_cms_resp and not has_pure_php_eng:
            has_functional_marketing_role = True
            has_tech_engineering_title = False
        else:
            has_tech_engineering_title = True
            has_functional_marketing_role = False

    is_mkt_auto_eng = bool(re.search(r"\bmarketing\s+automation\s+engineer\b", title_lower))
    if is_mkt_auto_eng:
        content_lower = job_content.lower()
        if any(k in content_lower for k in ("crm", "lead lifecycle", "email workflows", "hubspot", "marketo", "campaign automation")):
            has_functional_marketing_role = True
            has_tech_engineering_title = False

    is_seo_dev = bool(re.search(r"\bseo\s+(?:software\s+)?(?:engineer|developer)\b", title_lower))
    if is_seo_dev:
        content_lower = job_content.lower()
        if any(k in content_lower for k in ("seo audit", "search strategy", "on-page", "technical seo", "organic visibility", "keyword")):
            has_functional_marketing_role = True
            has_tech_engineering_title = False

    has_non_marketing_occupation = any(re.search(pat, title_lower) for pat in NON_MARKETING_OCCUPATION_PATTERNS) and not has_functional_marketing_role
    has_systems_analyst_title = any(re.search(pat, title_lower) for pat in SYSTEMS_ANALYST_PATTERNS) and not has_functional_marketing_role

    is_pure_technical_role = has_tech_engineering_title and not has_functional_marketing_role
    is_marketing_identity = has_functional_marketing_role

    # Match Primary Capabilities (Quarantined for pure technical and non-marketing roles)
    primary_matched: list[str] = []
    if not is_pure_technical_role and not has_non_marketing_occupation:
        for cap in PRIMARY_CAPABILITIES:
            cap_l = cap.lower()
            if cap_l in skills_lower or any(re.search(rf"\b{re.escape(k)}\b", all_text) for k in _get_capability_keywords(cap)):
                primary_matched.append(cap)

    # Match Secondary Capabilities (Quarantined for pure technical and non-marketing roles)
    secondary_matched: list[str] = []
    if not is_pure_technical_role and not has_non_marketing_occupation:
        for cap in SECONDARY_CAPABILITIES:
            cap_l = cap.lower()
            if cap_l in skills_lower or any(re.search(rf"\b{re.escape(k)}\b", all_text) for k in _get_capability_keywords(cap)):
                secondary_matched.append(cap)

    # Match Technical Support Capabilities
    tech_matched: list[str] = []
    for cap in TECHNICAL_SUPPORT_CAPABILITIES:
        cap_l = cap.lower()
        if cap_l in skills_lower or any(re.search(rf"\b{re.escape(k)}\b", all_text) for k in _get_capability_keywords(cap)):
            tech_matched.append(cap)

    # Group scores (normalized 0-100 within group)
    p_score = (len(primary_matched) / len(PRIMARY_CAPABILITIES)) * 100.0 if primary_matched else 0.0
    s_score = (len(secondary_matched) / len(SECONDARY_CAPABILITIES)) * 100.0 if secondary_matched else 0.0
    t_score = (len(tech_matched) / len(TECHNICAL_SUPPORT_CAPABILITIES)) * 100.0 if tech_matched else 0.0

    # Role Classification & Weighting
    if is_pure_technical_role:
        role_fit = RoleFitClassification.LOW_FIT_TECHNICAL
        weighted_score = min(50.0, round(t_score * 0.20 + 35.0, 2))
        explanation = (
            f"Pure technical engineering role ({job_title}) without core marketing/SEO/growth context. "
            f"Role-fit capped as LOW_FIT_TECHNICAL."
        )
    elif has_non_marketing_occupation:
        role_fit = RoleFitClassification.SUPPORT_FIT
        weighted_score = 45.0
        explanation = f"Non-marketing occupation ({job_title}). Capped as SUPPORT_FIT."
    elif has_systems_analyst_title:
        role_fit = RoleFitClassification.ADJACENT_FIT
        weighted_score = min(75.0, round(50.0 + (len(primary_matched) * 10.0) + (len(tech_matched) * 5.0), 2))
        explanation = f"Systems/IT Analyst role ({job_title}) with marketing-platform alignment. Capped as ADJACENT_FIT."
    elif primary_matched and has_functional_marketing_role:
        role_fit = RoleFitClassification.CORE_FIT
        # Weighted calculation: 50% Primary, 30% Secondary, 20% Technical Support
        p_weight_pts = min(50.0, (len(primary_matched) / 2.0) * 50.0)
        s_weight_pts = min(30.0, (len(secondary_matched) / 1.0) * 30.0)
        t_weight_pts = min(20.0, (len(tech_matched) / 1.0) * 20.0)
        
        base_core = 50.0
        weighted_score = min(100.0, round(base_core + (p_weight_pts * 0.60) + (s_weight_pts * 0.50) + (t_weight_pts * 0.60) + (10.0 if len(primary_matched) >= 2 or (primary_matched and tech_matched) else 0.0), 2))
        
        explanation = (
            f"Core Fit: Matched primary capabilities ({', '.join(primary_matched)}). "
            f"Supporting tech: ({', '.join(tech_matched) or 'none'})."
        )
    elif primary_matched:
        # Ambiguous title with primary capability evidence: ADJACENT_FIT
        role_fit = RoleFitClassification.ADJACENT_FIT
        weighted_score = min(75.0, round(50.0 + (len(primary_matched) * 10.0), 2))
        explanation = f"Adjacent Fit: Ambiguous title ({job_title}) with primary capability evidence."
    elif secondary_matched:
        role_fit = RoleFitClassification.ADJACENT_FIT
        s_weight_pts = min(40.0, (len(secondary_matched) / 1.0) * 40.0)
        t_weight_pts = min(20.0, (len(tech_matched) / 1.0) * 20.0)
        weighted_score = min(88.0, round(45.0 + s_weight_pts + t_weight_pts, 2))
        explanation = (
            f"Adjacent Fit: Matched secondary capabilities ({', '.join(secondary_matched)})."
        )
    elif is_marketing_identity:
        # General Marketing role with sparse specialized capability evidence (approved range 65.0 - 72.0)
        role_fit = RoleFitClassification.SUPPORT_FIT
        t_weight_pts = min(10.0, (len(tech_matched) / 1.0) * 10.0)
        weighted_score = round(65.0 + t_weight_pts, 2)
        explanation = f"General Marketing role ({job_title}) with sparse specialized capability evidence."
    elif tech_matched:
        role_fit = RoleFitClassification.SUPPORT_FIT
        weighted_score = 60.0
        explanation = "Support Fit: Non-marketing role with technical capability."
    else:
        role_fit = RoleFitClassification.SUPPORT_FIT
        weighted_score = 50.0
        explanation = "Baseline capability alignment (non-marketing)."

    return CapabilityMatchResult(
        role_fit=role_fit,
        primary_matched=tuple(primary_matched),
        secondary_matched=tuple(secondary_matched),
        technical_support_matched=tuple(tech_matched),
        primary_score=round(p_score, 2),
        secondary_score=round(s_score, 2),
        technical_support_score=round(t_score, 2),
        weighted_capability_score=weighted_score,
        is_pure_technical_role=is_pure_technical_role,
        explanation=explanation,
        is_marketing_identity=is_marketing_identity,
    )


def _get_capability_keywords(capability: str) -> tuple[str, ...]:
    """Helper keyword dictionary for capability pattern matching."""
    mapping: dict[str, tuple[str, ...]] = {
        "Digital Marketing": ("digital marketing", "performance marketing", "growth marketing", "online marketing", "digital strategy"),
        "SEO": ("seo", "search engine optimization", "technical seo", "on-page seo", "search strategy", "organic search", "generative engine optimization", "generative search optimization", "ai search optimization", "aeo", "answer engine optimization", "geo optimization", "geo search"),
        "AI Marketing": ("ai marketing", "generative ai marketing", "ai content", "marketing ai"),
        "Marketing Automation": ("marketing automation", "workflow automation", "ai workflows", "automation workflows", "crm automation", "lead automation", "campaign automation", "martech", "marketing technology", "martech automation"),
        "WordPress": ("wordpress", "cms", "wordpress management", "wordpress seo", "wordpress content"),
        "Content Strategy": ("content strategy", "content marketing", "content roadmap", "content lead", "content development", "editorial"),
        "Copywriting": ("copywriting", "copywriter", "marketing copy", "seo copy", "ad copy"),
        "AI-Assisted Marketing Operations": ("marketing operations", "marketing ops", "ai operations", "ai-assisted marketing operations"),
        "HTML": ("html", "html5"),
        "CSS": ("css", "css3"),
        "JavaScript": ("javascript", "js"),
        "Python": ("python",),
    }
    return mapping.get(capability, (capability.lower(),))
