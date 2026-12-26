"""
Domain Object: Evidence

Purpose:
Represents one factual observation extracted from a RawDocument.

Rules:
- Immutable
- Represents exactly one fact
- Contains no business reasoning
- Contains no AI opinions

Owner:
All AI agents
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from uuid import UUID, uuid4


class EvidenceCategory(Enum):
    """Categories of evidence recognised by the system."""

    JOB_TITLE = "job_title"
    COMPANY = "company"
    LOCATION = "location"
    TECHNOLOGY = "technology"
    SKILL = "skill"
    EXPERIENCE = "experience"
    SALARY = "salary"
    BENEFIT = "benefit"
    EMPLOYMENT_TYPE = "employment_type"
    CONTACT = "contact"
    LANGUAGE = "language"
    VISA = "visa"
    REMOTE_POLICY = "remote_policy"


@dataclass(frozen=True, slots=True)
class Evidence:
    """
    One independently verifiable fact.

    Example:
        Category:
            TECHNOLOGY

        Value:
            FastAPI

    Supporting text is the exact sentence or phrase
    from which the evidence was extracted.
    """

    category: EvidenceCategory
    value: str
    supporting_text: str
    source_document_id: UUID

    confidence: float = 1.0
    extracted_by: str = "DocumentIntakeAgent"

    id: UUID = field(default_factory=uuid4)
    extracted_at: datetime = field(default_factory=datetime.utcnow)