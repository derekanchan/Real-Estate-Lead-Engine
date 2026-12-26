from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING, Any
from uuid import UUID

if TYPE_CHECKING:
    from app.services.application_scope_evaluator import (
        DeterministicEvaluationResult,
        EvaluationStatus,
    )


class SemanticStatus(Enum):
    """Semantic interpretation status produced by the AI reasoning layer."""

    CONFIRMED = "confirmed"
    INFERRED = "inferred"
    UNKNOWN = "unknown"
    CONTRADICTED = "contradicted"


@dataclass(frozen=True, slots=True)
class SemanticAssessment:
    """
    Represents an AI interpretation of a single scope criterion against available evidence.
    """

    criterion: str
    status: SemanticStatus
    confidence: float
    interpretation: str
    reasoning: str
    supporting_evidence_ids: tuple[UUID, ...] = ()
    is_inferred: bool = False

    def __post_init__(self) -> None:
        if not (0.0 <= self.confidence <= 1.0):
            raise ValueError(f"confidence must be between 0.0 and 1.0: {self.confidence}")
        if self.status == SemanticStatus.INFERRED and not self.is_inferred:
            object.__setattr__(self, "is_inferred", True)


@dataclass(frozen=True, slots=True)
class AISemanticReport:
    """
    Combined report containing deterministic evaluation and AI semantic assessments.
    Enforces hard constraint protection.
    """

    deterministic_result: DeterministicEvaluationResult | Any
    assessments: tuple[SemanticAssessment, ...]
    reconciled_status: EvaluationStatus | Any
    hard_constraint_overridden: bool = False

    def __post_init__(self) -> None:
        # HARD CONSTRAINT SAFETY CHECK:
        # If deterministic evaluation failed (DISQUALIFIED), reconciled_status MUST remain DISQUALIFIED.
        det_status_val = getattr(getattr(self.deterministic_result, "status", None), "value", None)
        reconciled_status_val = getattr(self.reconciled_status, "value", None)

        if det_status_val == "disqualified" and reconciled_status_val != "disqualified":
            raise ValueError(
                "Safety Violation: AI cannot override a deterministic DISQUALIFIED status."
            )
