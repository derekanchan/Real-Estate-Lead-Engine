from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from uuid import UUID, uuid4

from app.domain.candidate_suitability import (
    ACTIVE_CANDIDATE_PROFILE_VERSION,
    ACTIVE_SUITABILITY_EVALUATOR_VERSION,
    SuitabilityRecommendation,
)
from app.domain.opportunity_recommendation import Recommendation


class HumanDecision(Enum):
    """
    Explicit, primary human review decisions for an opportunity.
    Must never be conflated with system recommendations (APPLY, STRONG_FIT, etc.).
    """
    YES = "yes"      # Authorizes pursuing opportunity and proceeding to tailoring preparation
    MAYBE = "maybe"  # Requires additional information, verification, or comparison before deciding
    NO = "no"        # Disqualified / rejected from pursuit by human operator


class HumanDecisionSubStatus(Enum):
    """
    Constrained taxonomy of sub-statuses and reasons qualifying a human review decision.
    """
    # Allowed under HumanDecision.YES
    READY_FOR_TAILORING = "ready_for_tailoring"

    # Allowed under HumanDecision.MAYBE
    NEEDS_INFO = "needs_info"
    DEFERRED = "deferred"

    # Allowed under HumanDecision.NO
    REJECTED_COMPENSATION = "rejected_compensation"
    REJECTED_CREDENTIAL = "rejected_credential"
    REJECTED_DEAL_BREAKER = "rejected_deal_breaker"
    REJECTED_OTHER = "rejected_other"


# Allowed decision -> sub_status mappings
VALID_DECISION_SUB_STATUS_MAP: dict[HumanDecision, set[HumanDecisionSubStatus]] = {
    HumanDecision.YES: {
        HumanDecisionSubStatus.READY_FOR_TAILORING,
    },
    HumanDecision.MAYBE: {
        HumanDecisionSubStatus.NEEDS_INFO,
        HumanDecisionSubStatus.DEFERRED,
    },
    HumanDecision.NO: {
        HumanDecisionSubStatus.REJECTED_COMPENSATION,
        HumanDecisionSubStatus.REJECTED_CREDENTIAL,
        HumanDecisionSubStatus.REJECTED_DEAL_BREAKER,
        HumanDecisionSubStatus.REJECTED_OTHER,
    },
}


def validate_decision_sub_status(
    decision: HumanDecision,
    sub_status: HumanDecisionSubStatus,
) -> None:
    """Validate that sub_status is permitted for the given primary decision."""
    allowed = VALID_DECISION_SUB_STATUS_MAP.get(decision, set())
    if sub_status not in allowed:
        allowed_str = ", ".join(s.value for s in allowed)
        raise ValueError(
            f"Invalid sub_status '{sub_status.value}' for human decision '{decision.value}'. "
            f"Allowed sub-statuses: {allowed_str}"
        )


@dataclass(frozen=True, slots=True)
class HumanOpportunityReview:
    """
    Immutable, append-only record of an explicit human operator review decision.
    Captures complete snapshot of Stage A and Stage B system evaluations at decision time
    to guarantee historical explainability and tamper-evident auditability.
    """
    opportunity_id: UUID
    decision: HumanDecision
    sub_status: HumanDecisionSubStatus
    decision_reason: str = ""
    notes: str = ""
    reviewer_identity: str = "operator"

    # Stage A system snapshot at decision time
    stage_a_recommendation_snapshot: str = ""
    stage_a_score_snapshot: float = 0.0

    # Stage B candidate suitability snapshot at decision time
    stage_b_recommendation_snapshot: str = ""
    stage_b_suitability_score_snapshot: float = 0.0
    candidate_profile_version: str = ACTIVE_CANDIDATE_PROFILE_VERSION
    evaluator_version: str = ACTIVE_SUITABILITY_EVALUATOR_VERSION
    job_input_fingerprint: str = ""

    id: UUID = field(default_factory=uuid4)
    decided_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def __post_init__(self) -> None:
        # Validate decision & sub_status types
        if not isinstance(self.decision, HumanDecision):
            raise ValueError(f"decision must be a HumanDecision instance, got {type(self.decision)}")
        if not isinstance(self.sub_status, HumanDecisionSubStatus):
            raise ValueError(f"sub_status must be a HumanDecisionSubStatus instance, got {type(self.sub_status)}")

        # Validate decision & sub_status compatibility
        validate_decision_sub_status(self.decision, self.sub_status)

        # Validate score ranges
        if not (0.0 <= self.stage_a_score_snapshot <= 100.0):
            raise ValueError(
                f"stage_a_score_snapshot must be between 0.0 and 100.0: {self.stage_a_score_snapshot}"
            )
        if not (0.0 <= self.stage_b_suitability_score_snapshot <= 100.0):
            raise ValueError(
                f"stage_b_suitability_score_snapshot must be between 0.0 and 100.0: {self.stage_b_suitability_score_snapshot}"
            )

        # Validate required snapshot fields
        if not self.stage_a_recommendation_snapshot.strip():
            raise ValueError("stage_a_recommendation_snapshot cannot be empty.")
        if not self.stage_b_recommendation_snapshot.strip():
            raise ValueError("stage_b_recommendation_snapshot cannot be empty.")
        if not self.candidate_profile_version.strip():
            raise ValueError("candidate_profile_version cannot be empty.")
        if not self.evaluator_version.strip():
            raise ValueError("evaluator_version cannot be empty.")
        if not self.job_input_fingerprint.strip():
            raise ValueError("job_input_fingerprint cannot be empty.")
        if len(self.job_input_fingerprint.strip()) != 64:
            raise ValueError(
                f"job_input_fingerprint must be a 64-character SHA-256 hex string: {self.job_input_fingerprint}"
            )
        if not self.reviewer_identity.strip():
            raise ValueError("reviewer_identity cannot be empty.")
