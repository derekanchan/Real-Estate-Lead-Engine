from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class EvidenceState(Enum):
    """
    Epistemic classification of candidate capability or requirement alignment.
    Strictly prevents assuming unverified facts or treating career goals as experience.
    """

    DEMONSTRATED = "demonstrated"
    SOME_EXPERIENCE = "some_experience"
    TRANSFERABLE = "transferable"
    LEARNABLE = "learnable"
    CAREER_DIRECTION = "career_direction"
    UNKNOWN = "unknown"


class SeniorityPreference(Enum):
    """Candidate preferences for professional seniority levels."""

    SPECIALIST_MID = "specialist_mid"
    MANAGER_LEAD = "manager_lead"
    HEAD_OF_MARKETING = "head_of_marketing"
    DIRECTOR_VP = "director_vp"


class EmploymentPreference(Enum):
    """Candidate preferences for engagement and employment arrangements."""

    FREELANCE_PROJECT = "freelance_project"
    FULL_TIME = "full_time"
    B2B_CONTRACTOR = "b2b_contractor"
    PART_TIME = "part_time"
    CONSULTANCY = "consultancy"


class EducationLevel(Enum):
    """Candidate education classifications."""

    TECHNICAL_ENGINEERING_DIPLOMA = "technical_engineering_diploma"
    BACHELORS = "bachelors"
    MASTERS = "masters"
    DOCTORATE = "doctorate"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class CandidateProfile:
    """
    Immutable representation of Verified Candidate Profile v1.2 for Derek.
    Acts as the authoritative, factual baseline for Stage B Candidate Suitability evaluation.
    """

    name: str = "Derek"
    professional_designation: str = "AI Marketing Specialist"
    total_experience_months: int = 209  # 17 years 5 months
    total_experience_years: float = 17.4167
    calculation_basis: str = (
        "First paid professional employment in SEO writing, editing, and WordPress (March 2009)"
    )

    # Identity & Location Facts
    citizenship: str = "Indian"
    physical_residence: str = "India"
    tax_residence: str = "India"
    foreign_work_authorization: EvidenceState = EvidenceState.UNKNOWN
    foreign_visas: EvidenceState = EvidenceState.UNKNOWN
    international_b2b_willingness: bool = True
    international_remote_employment_willingness: bool = True
    verified_payment_methods: tuple[str, ...] = (
        "PayPal (verified with Indian bank account for overseas remuneration)",
    )
    international_client_countries: tuple[str, ...] = (
        "USA",
        "UK",
        "Poland",
        "Canada",
        "China",
        "Türkiye",
    )
    preferred_geographies: tuple[str, ...] = (
        "USA",
        "UK",
        "EU",
        "India",
        "Canada",
        "Australia",
    )
    excluded_geographies: tuple[str, ...] = ("Pakistan",)

    # Education Facts
    education_qualification: str = "Diploma in Industrial Electronics Engineering"
    education_awarding_body: str = "Board of Technical Examinations, Maharashtra"
    education_level: EducationLevel = EducationLevel.TECHNICAL_ENGINEERING_DIPLOMA
    bachelors_degree_established: bool = False
    education_gpa: str = "UNKNOWN / prefer not to disclose"

    # Demonstrated Capabilities
    demonstrated_capabilities: tuple[str, ...] = (
        "SEO",
        "SEO Writing",
        "Copywriting",
        "Editing",
        "Editorial QA",
        "Content Strategy",
        "Digital Marketing",
        "Google Ads",
        "Google Analytics",
        "AI-Assisted Marketing",
        "Marketing Automation",
        "AI-Assisted Marketing Operations",
        "Workflow Automation",
        "n8n",
        "Make",
        "WordPress",
        "Website Implementation",
        "HTML/CSS/JavaScript (Web Implementation)",
        "AI Agents / Agentic Workflows",
        "AI-Assisted Technical & Operational Support",
        "Growth Marketing",
        "Lead Generation",
        "Conversion Rate Optimization (CRO)",
        "Funnel Analysis",
        "Marketing Analytics & Reporting",
        "Go-to-Market (GTM) Operations (Marketing-side)",
        "CRM Operations (Bounded Context)",
    )

    # Demonstrated Tools
    demonstrated_tools: tuple[str, ...] = (
        "Google Ads",
        "Google Analytics",
        "WordPress",
        "SurferSEO",
        "NeuronWriter",
        "ChatGPT",
        "Claude",
        "Gemini",
        "n8n",
        "Make",
        "HTML",
        "CSS",
        "JavaScript",
    )

    # Learnable / Transferable Capabilities & Tools
    learnable_tools: tuple[str, ...] = (
        "HubSpot",
        "Lemlist",
        "Sales Navigator",
        "CRM Platforms",
        "Marketing Automation Platforms",
        "Python (AI-assisted / learnable technical capability)",
    )

    # Explicitly Unverified / Unknown Tools
    # Critical Boundary: Google Analytics is demonstrated, but specific GA4 specialization is UNKNOWN
    unverified_tools: tuple[str, ...] = ("GA4",)

    # Exclusions & Deal-Breakers
    deal_breakers: tuple[str, ...] = (
        "Digital PR as core job focus",
        "Cold-calling-heavy sales",
        "Pure software engineering",
        "Pure Python development",
        "DevOps / infrastructure engineering",
        "Data engineering",
        "People-management-heavy bureaucracy",
        "Pakistan geographic requirement",
    )

    # Positioning Statement
    positioning_statement: str = (
        "A hands-on SEO/GEO/AEO + AI-assisted marketing/automation role where the candidate can "
        "function as a solo marketing specialist or manager responsible for building visibility, "
        "generating paid and organic leads, optimizing the website/funnel, implementing AI-powered "
        "marketing workflows, and providing AI, technical, and operational assistance to create "
        "new-generation apps with AI agents, n8n and Python-assisted workflows."
    )


# Singleton factory for Candidate Profile v1.2
_PROFILE_V1_2_INSTANCE: CandidateProfile | None = None


def get_verified_candidate_profile_v1_2() -> CandidateProfile:
    """Returns the immutable, verified Candidate Profile v1.2."""
    global _PROFILE_V1_2_INSTANCE
    if _PROFILE_V1_2_INSTANCE is None:
        _PROFILE_V1_2_INSTANCE = CandidateProfile()
    return _PROFILE_V1_2_INSTANCE
