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
    Immutable representation of a generic operator profile baseline.
    Sanitized for repository distribution; configure operator-specific facts via environment/profile YAML.
    """

    name: str = "Operator"
    professional_designation: str = "Real Estate Lead Operator"
    total_experience_months: int = 0
    total_experience_years: float = 0.0
    calculation_basis: str = "Configure operator experience baseline in deployment settings"

    # Identity & Location Facts (sanitized placeholders)
    citizenship: str = "Not specified"
    physical_residence: str = "Not specified"
    tax_residence: str = "Not specified"
    foreign_work_authorization: EvidenceState = EvidenceState.UNKNOWN
    foreign_visas: EvidenceState = EvidenceState.UNKNOWN
    international_b2b_willingness: bool = True
    international_remote_employment_willingness: bool = True
    verified_payment_methods: tuple[str, ...] = ()
    international_client_countries: tuple[str, ...] = ()
    preferred_geographies: tuple[str, ...] = ()
    excluded_geographies: tuple[str, ...] = ()

    # Education Facts (sanitized placeholders)
    education_qualification: str = "Not specified"
    education_awarding_body: str = "Not specified"
    education_level: EducationLevel = EducationLevel.UNKNOWN
    bachelors_degree_established: bool = False
    education_gpa: str = "UNKNOWN"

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

    # Exclusions & Deal-Breakers (configure per active market profile)
    deal_breakers: tuple[str, ...] = ()

    # Positioning Statement
    positioning_statement: str = (
        "Generic operator baseline for evaluating and qualifying incoming leads "
        "according to the active market profile YAML configuration."
    )


# Singleton factory for Candidate Profile v1.2
_PROFILE_V1_2_INSTANCE: CandidateProfile | None = None


def get_verified_candidate_profile_v1_2() -> CandidateProfile:
    """Returns the immutable, verified Candidate Profile v1.2."""
    global _PROFILE_V1_2_INSTANCE
    if _PROFILE_V1_2_INSTANCE is None:
        _PROFILE_V1_2_INSTANCE = CandidateProfile()
    return _PROFILE_V1_2_INSTANCE
