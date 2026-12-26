from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from uuid import UUID, uuid4


class SourceType(Enum):
    """Where a document originated."""

    LINKEDIN = "linkedin"
    INDEED = "indeed"
    NAUKRI = "naukri"
    COMPANY_WEBSITE = "company_website"
    EMAIL = "email"
    MANUAL = "manual"


class DocumentType(Enum):
    """The type of document entering the system."""

    JOB_POSTING = "job_posting"
    COMPANY_PAGE = "company_page"
    EMAIL = "email"
    RESUME = "resume"
    ARTICLE = "article"


@dataclass(frozen=True, slots=True)
class RawDocument:
    """
    Represents a document exactly as it entered the system.

    This object is immutable.
    It contains no AI analysis or business logic.
    """

    source: SourceType
    document_type: DocumentType
    raw_content: str

    source_url: str | None = None

    id: UUID = field(default_factory=uuid4)
    collected_at: datetime = field(default_factory=datetime.utcnow)