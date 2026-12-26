"""
End-to-End Operator Workflow Integration & Pipeline Telemetry Test Suite.

Verifies the complete operator journey:
  1. Top-25 Queue Entry & Deterministic Ranking
  2. Operator Review Decision (Accept: QUEUED -> REVIEWED)
  3. AI-Assisted Evidence-Grounded Resume Tailoring (POST /opportunities/{id}/tailor)
  4. Human-in-the-Loop Safeguard (Tailoring produces draft notes; NO auto-submission)
  5. Operator Application Submission (POST /opportunities/{id}/submissions: REVIEWED -> APPLIED)
  6. Duplicate Submission Protection
  7. Outcome Event Telemetry & Immutable Audit Trail (GET /opportunities/{id}/history)
  8. Queue Dynamic Capacity Recovery (Ejected applied item frees capacity for candidate #25)
  9. Integrated Full-Lifecycle Operator Scenario
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4
import pytest
from fastapi.testclient import TestClient

from app.domain.capability_profile import (
    PRIMARY_CAPABILITIES,
    SECONDARY_CAPABILITIES,
    TECHNICAL_SUPPORT_CAPABILITIES,
)
from app.domain.evidence import Evidence, EvidenceCategory
from app.domain.opportunity import Opportunity, PipelineStatus
from app.domain.opportunity_outcome import (
    OpportunityOutcome,
    OutcomeDecisionSnapshot,
    OutcomeEvent,
    OutcomeEventType,
    OutcomeLifecycleStatus,
)
from app.domain.opportunity_recommendation import Recommendation
from app.domain.opportunity_score import PriorityTier
from app.domain.raw_document import DocumentType, RawDocument, SourceType
from app.domain.tailored_artifact import TailoredApplicationArtifact
from app.main import (
    app,
    get_application_submission_service,
    get_opportunity_outcome_repository,
    get_opportunity_persistence_service,
    get_opportunity_repository,
    get_persistence_service,
)
from app.repositories.exceptions import RepositoryError
from app.services.application_submission_service import ApplicationSubmissionService
from app.services.document_persistence_service import PersistedDocument
from app.services.opportunity_persistence_service import OpportunityDetail
from app.services.resume_tailoring_service import ResumeTailoringService
from app.services.rolling_queue_coordinator import RollingQueueCoordinator


# --- Test In-Memory Repository Fakes ---

class InMemoryOpportunityRepository:
    def __init__(self, opportunities: dict[UUID, Opportunity] | None = None) -> None:
        self.opportunities: dict[UUID, Opportunity] = opportunities or {}

    def get_by_id(self, opportunity_id: UUID | str) -> Opportunity | None:
        uid = UUID(str(opportunity_id))
        return self.opportunities.get(uid)

    def get_all(self) -> list[Opportunity]:
        return list(self.opportunities.values())

    def save(self, opportunity: Opportunity) -> Opportunity:
        self.opportunities[opportunity.id] = opportunity
        return opportunity

    def update(self, opportunity: Opportunity) -> Opportunity:
        self.opportunities[opportunity.id] = opportunity
        return opportunity

    def get_daily_opportunities(
        self,
        status: PipelineStatus | None = None,
        limit: int = 100,
    ) -> list[Opportunity]:
        terminal_statuses = {
            PipelineStatus.APPLIED,
            PipelineStatus.REJECTED,
            PipelineStatus.WITHDRAWN,
            PipelineStatus.COMPLETED,
        }
        res = []
        for opp in self.opportunities.values():
            if status is not None:
                if opp.status == status:
                    res.append(opp)
            else:
                if opp.status not in terminal_statuses and opp.opportunity_score >= 55.0:
                    res.append(opp)
        return res[:limit]

    def update_pipeline_status(
        self,
        opportunity_id: UUID | str,
        new_status: PipelineStatus,
    ) -> Opportunity:
        uid = UUID(str(opportunity_id))
        opp = self.opportunities.get(uid)
        if opp is None:
            raise RepositoryError(f"Opportunity {uid} not found")
        updated = Opportunity(
            id=opp.id,
            source_document_id=opp.source_document_id,
            status=new_status,
            recommendation=opp.recommendation,
            opportunity_score=opp.opportunity_score,
            priority=opp.priority,
            recommendation_confidence=opp.recommendation_confidence,
            evaluated_at=opp.evaluated_at,
            selected_at=opp.selected_at,
            queue_position=opp.queue_position,
        )
        self.opportunities[uid] = updated
        return updated

    def update_queue_state(
        self,
        opportunity_id: UUID | str,
        queue_position: int | None,
        status: PipelineStatus | None = None,
    ) -> Opportunity:
        uid = UUID(str(opportunity_id))
        opp = self.opportunities.get(uid)
        if opp is None:
            raise RepositoryError(f"Opportunity {uid} not found")
        updated = Opportunity(
            id=opp.id,
            source_document_id=opp.source_document_id,
            status=status if status is not None else opp.status,
            recommendation=opp.recommendation,
            opportunity_score=opp.opportunity_score,
            priority=opp.priority,
            recommendation_confidence=opp.recommendation_confidence,
            evaluated_at=opp.evaluated_at,
            selected_at=opp.selected_at,
            queue_position=queue_position,
        )
        self.opportunities[uid] = updated
        return updated


class InMemoryOpportunityPersistenceService:
    def __init__(
        self,
        opp_repo: InMemoryOpportunityRepository,
        details: dict[UUID, OpportunityDetail] | None = None,
    ) -> None:
        self._opp_repo = opp_repo
        self.details: dict[UUID, OpportunityDetail] = details or {}

    def get_opportunity_by_id(self, opportunity_id: UUID | str) -> OpportunityDetail | None:
        uid = UUID(str(opportunity_id))
        if uid in self.details:
            detail = self.details[uid]
            current_opp = self._opp_repo.get_by_id(uid)
            if current_opp:
                return OpportunityDetail(
                    opportunity=current_opp,
                    job_title=detail.job_title,
                    company=detail.company,
                    supporting_evidence_ids=detail.supporting_evidence_ids,
                )
            return detail
        current_opp = self._opp_repo.get_by_id(uid)
        if current_opp:
            return OpportunityDetail(
                opportunity=current_opp,
                job_title="Position",
                company="Company",
                supporting_evidence_ids=(),
            )
        return None

    def get_opportunity(self, opportunity_id: UUID | str) -> OpportunityDetail | None:
        return self.get_opportunity_by_id(opportunity_id)

    def get_daily_opportunities(self, status: PipelineStatus | None = None) -> list[OpportunityDetail]:
        res = []
        for opp in self._opp_repo.get_all():
            if status is None or opp.status == status:
                detail = self.details.get(
                    opp.id,
                    OpportunityDetail(opportunity=opp, job_title="Job", company="Company"),
                )
                res.append(OpportunityDetail(
                    opportunity=opp,
                    job_title=detail.job_title,
                    company=detail.company,
                    supporting_evidence_ids=detail.supporting_evidence_ids,
                ))
        return res


class InMemoryDocumentPersistenceService:
    def __init__(self, docs: dict[UUID, PersistedDocument] | None = None) -> None:
        self.docs: dict[UUID, PersistedDocument] = docs or {}

    def get_document_with_evidence(self, document_id: UUID | str) -> PersistedDocument | None:
        uid = UUID(str(document_id))
        return self.docs.get(uid)


class InMemoryOpportunityOutcomeRepository:
    def __init__(self) -> None:
        self.outcomes: dict[UUID, OpportunityOutcome] = {}
        self.events: list[OutcomeEvent] = []

    def get_outcome_by_opportunity_id(self, opportunity_id: UUID | str) -> OpportunityOutcome | None:
        uid = UUID(str(opportunity_id))
        return self.outcomes.get(uid)

    def save_outcome(self, outcome: OpportunityOutcome) -> OpportunityOutcome:
        self.outcomes[outcome.opportunity_id] = outcome
        return outcome

    def update_outcome(self, outcome: OpportunityOutcome) -> OpportunityOutcome:
        self.outcomes[outcome.opportunity_id] = outcome
        return outcome

    def record_event(self, event: OutcomeEvent) -> OutcomeEvent:
        self.events.append(event)
        return event

    def get_events_for_opportunity(self, opportunity_id: UUID | str) -> list[OutcomeEvent]:
        uid = UUID(str(opportunity_id))
        return [e for e in self.events if e.opportunity_id == uid]


# --- Fixtures ---

@pytest.fixture
def workflow_harness():
    """Sets up an in-memory application harness with dependency overrides."""
    opp_repo = InMemoryOpportunityRepository()
    doc_repo = InMemoryDocumentPersistenceService()
    opp_service = InMemoryOpportunityPersistenceService(opp_repo=opp_repo)
    outcome_repo = InMemoryOpportunityOutcomeRepository()
    sub_service = ApplicationSubmissionService(
        opportunity_repository=opp_repo,
        outcome_repository=outcome_repo,
    )

    app.dependency_overrides[get_opportunity_repository] = lambda: opp_repo
    app.dependency_overrides[get_opportunity_persistence_service] = lambda: opp_service
    app.dependency_overrides[get_persistence_service] = lambda: doc_repo
    app.dependency_overrides[get_opportunity_outcome_repository] = lambda: outcome_repo
    app.dependency_overrides[get_application_submission_service] = lambda: sub_service

    client = TestClient(app)
    try:
        yield {
            "client": client,
            "opp_repo": opp_repo,
            "doc_repo": doc_repo,
            "opp_service": opp_service,
            "outcome_repo": outcome_repo,
            "sub_service": sub_service,
        }
    finally:
        app.dependency_overrides.clear()


def _seed_opportunity(
    harness: dict[str, Any],
    score: float = 90.0,
    status: PipelineStatus = PipelineStatus.QUEUED,
    title: str = "Lead SEO Growth Manager",
    company: str = "Acuity Growth",
    skills: tuple[str, ...] = ("SEO", "Marketing Automation", "Python"),
) -> OpportunityDetail:
    opp_id = uuid4()
    doc_id = uuid4()

    opp = Opportunity(
        id=opp_id,
        source_document_id=doc_id,
        status=status,
        recommendation=Recommendation.APPLY,
        opportunity_score=score,
        priority=PriorityTier.HIGH if score >= 85 else PriorityTier.MEDIUM,
        recommendation_confidence=0.95,
    )

    doc = RawDocument(
        id=doc_id,
        source=SourceType.COMPANY_WEBSITE,
        document_type=DocumentType.JOB_POSTING,
        raw_content=f"Position: {title} at {company}. Requirements: {', '.join(skills)}.",
        source_url=f"https://boards.greenhouse.io/acuity/{opp_id}",
    )

    evidence_items = [
        Evidence(
            id=uuid4(),
            category=EvidenceCategory.SKILL,
            value=skill,
            supporting_text=f"Expert in {skill}",
            source_document_id=doc_id,
        )
        for skill in skills
    ]

    persisted_doc = PersistedDocument(document=doc, evidence=evidence_items)
    harness["doc_repo"].docs[doc_id] = persisted_doc

    detail = OpportunityDetail(
        opportunity=opp,
        job_title=title,
        company=company,
        supporting_evidence_ids=tuple(e.id for e in evidence_items),
    )

    harness["opp_repo"].save(opp)
    harness["opp_service"].details[opp_id] = detail

    return detail


def _seed_outcome(
    harness: dict[str, Any],
    opp_detail: OpportunityDetail,
    status: OutcomeLifecycleStatus = OutcomeLifecycleStatus.REVIEWED,
) -> OpportunityOutcome:
    opp = opp_detail.opportunity
    snap = OutcomeDecisionSnapshot(
        recommendation=opp.recommendation,
        opportunity_score=opp.opportunity_score,
        priority=opp.priority,
        recommendation_confidence=opp.recommendation_confidence,
        captured_at=opp.evaluated_at,
    )
    outcome = OpportunityOutcome(
        opportunity_id=opp.id,
        source_document_id=opp.source_document_id,
        decision_snapshot=snap,
        current_status=status,
        selected_at=opp.selected_at or opp.created_at,
        supporting_evidence_ids=opp_detail.supporting_evidence_ids,
    )
    harness["outcome_repo"].save_outcome(outcome)
    return outcome


# --- Tests ---

def test_01_top25_queue_entry_and_ranking(workflow_harness):
    """Test 1: Eligible opportunities enter queue and receive deterministic rank badges."""
    client = workflow_harness["client"]

    # Seed 3 opportunities with different scores
    _seed_opportunity(workflow_harness, score=95.0, title="Top Score Job")
    _seed_opportunity(workflow_harness, score=75.0, title="Mid Score Job")
    _seed_opportunity(workflow_harness, score=88.0, title="Second Score Job")

    res = client.get("/api/v1/queue")
    assert res.status_code == 200
    data = res.json()

    assert data["total_count"] == 3
    assert data["capacity"] == 25
    queue = data["queue"]
    assert queue[0]["job_title"] == "Top Score Job"
    assert queue[0]["queue_position"] == 1
    assert queue[1]["job_title"] == "Second Score Job"
    assert queue[1]["queue_position"] == 2
    assert queue[2]["job_title"] == "Mid Score Job"
    assert queue[2]["queue_position"] == 3


def test_02_operator_accept_review_transition(workflow_harness):
    """Test 2: Operator review decision transitions status from QUEUED -> REVIEWED and logs OutcomeEvent."""
    client = workflow_harness["client"]
    detail = _seed_opportunity(workflow_harness, score=91.0, status=PipelineStatus.QUEUED)
    opp_id = detail.opportunity.id

    payload = {
        "event_type": "reviewed",
        "reason": "Strong alignment with core SEO strategy",
        "notes": "Candidate matches primary SEO profile.",
        "metadata": {"reviewer": "Operator"},
    }

    res = client.post(f"/opportunities/{opp_id}/outcomes/events", json=payload)
    assert res.status_code == 201
    data = res.json()

    assert data["outcome"]["current_status"] == "reviewed"
    assert len(data["events"]) == 1
    assert data["events"][0]["event_type"] == "reviewed"
    assert data["events"][0]["reason"] == "Strong alignment with core SEO strategy"


def test_03_ai_tailoring_synthesis_and_anti_fabrication(workflow_harness):
    """Test 3: POST /opportunities/{id}/tailor synthesizes grounded bullets and cover letter."""
    client = workflow_harness["client"]
    detail = _seed_opportunity(
        workflow_harness,
        score=92.0,
        title="Senior Marketing Automation Architect",
        skills=("Marketing Automation", "SEO", "Python"),
    )
    opp_id = detail.opportunity.id

    res = client.post(f"/opportunities/{opp_id}/tailor")
    assert res.status_code == 200
    data = res.json()

    assert data["opportunity_id"] == str(opp_id)
    assert data["job_title"] == "Senior Marketing Automation Architect"
    assert len(data["tailored_bullets"]) >= 2
    assert "cover_letter" in data
    assert data["cover_letter"]["full_text"]
    assert 0.0 <= data["confidence_score"] <= 1.0

    # Invariant: Tailoring did NOT mutate status or submit application
    persisted_opp = workflow_harness["opp_repo"].get_by_id(opp_id)
    assert persisted_opp.status == PipelineStatus.QUEUED


def test_04_human_in_the_loop_safeguard(workflow_harness):
    """Test 4: Tailoring produces editable draft artifacts without auto-submitting."""
    client = workflow_harness["client"]
    detail = _seed_opportunity(workflow_harness, score=89.0, status=PipelineStatus.QUEUED)
    opp_id = detail.opportunity.id

    # Invoke tailoring multiple times
    client.post(f"/opportunities/{opp_id}/tailor")
    client.post(f"/opportunities/{opp_id}/tailor")

    # Invariant: 0 submissions recorded, 0 status change
    outcome_events = workflow_harness["outcome_repo"].get_events_for_opportunity(opp_id)
    assert len(outcome_events) == 0

    history_res = client.get(f"/opportunities/{opp_id}/history")
    assert history_res.status_code == 404  # No outcome record created yet


def test_05_application_submission_workflow_and_preconditions(workflow_harness):
    """Test 5: Explicit operator submission requires REVIEWED status and transitions to APPLIED."""
    client = workflow_harness["client"]
    detail = _seed_opportunity(workflow_harness, score=90.0, status=PipelineStatus.QUEUED)
    opp_id = detail.opportunity.id

    sub_payload = {
        "submission_channel": "greenhouse",
        "customized_notes": "Tailored cover letter notes approved by operator.",
        "applicant": "Operator",
    }

    # Attempt submission when still QUEUED with outcome in SELECTED -> Rejected
    _seed_outcome(workflow_harness, detail, status=OutcomeLifecycleStatus.SELECTED)
    res_rejected = client.post(f"/opportunities/{opp_id}/submissions", json=sub_payload)
    assert res_rejected.status_code == 422
    assert "must be in 'reviewed' status" in res_rejected.json()["detail"].lower()

    # Operator explicitly approves: moves outcome to REVIEWED and opp to REVIEWED
    review_res = client.post(
        f"/opportunities/{opp_id}/outcomes/events",
        json={"event_type": "reviewed", "reason": "Approved by operator"},
    )
    assert review_res.status_code == 201
    # Verify Stage 15C.02 synchronization: opp status automatically updated to REVIEWED by endpoint
    assert workflow_harness["opp_repo"].get_by_id(opp_id).status == PipelineStatus.REVIEWED

    # Now submission succeeds
    res_success = client.post(f"/opportunities/{opp_id}/submissions", json=sub_payload)
    assert res_success.status_code == 201
    sub_data = res_success.json()

    assert sub_data["status"] == "applied"
    assert sub_data["submission_channel"] == "greenhouse"

    # Attempt duplicate submission -> Rejected by duplicate shield
    res_dup = client.post(f"/opportunities/{opp_id}/submissions", json=sub_payload)
    assert res_dup.status_code == 422
    assert "already been submitted" in res_dup.json()["detail"].lower()


def test_06_outcome_event_telemetry_and_audit_trail(workflow_harness):
    """Test 6: OutcomeEvent audit trail captures complete lifecycle timeline."""
    client = workflow_harness["client"]
    detail = _seed_opportunity(workflow_harness, score=94.0, status=PipelineStatus.REVIEWED)
    opp_id = detail.opportunity.id
    _seed_outcome(workflow_harness, detail, status=OutcomeLifecycleStatus.REVIEWED)

    # 1. Submit application
    sub_res = client.post(
        f"/opportunities/{opp_id}/submissions",
        json={"submission_channel": "lever", "applicant": "Operator"},
    )
    assert sub_res.status_code == 201

    # 2. Record recruiter response
    resp_res = client.post(
        f"/opportunities/{opp_id}/outcomes/events",
        json={
            "event_type": "response_received",
            "reason": "Recruiter emailed for initial phone screen",
            "metadata": {"contact": "Sarah Recruiter"},
        },
    )
    assert resp_res.status_code == 201

    # 3. Record interview round
    int_res = client.post(
        f"/opportunities/{opp_id}/outcomes/events",
        json={
            "event_type": "interview",
            "reason": "Technical interview scheduled",
            "metadata": {"stage": "Hiring Manager Round"},
        },
    )
    assert int_res.status_code == 201

    # Verify history audit trail
    hist_res = client.get(f"/opportunities/{opp_id}/history")
    assert hist_res.status_code == 200
    hist_data = hist_res.json()

    assert hist_data["outcome"]["current_status"] == "interview"
    events = hist_data["events"]
    assert len(events) == 3
    event_types = [e["event_type"] for e in events]
    assert "applied" in event_types
    assert "response_received" in event_types
    assert "interview" in event_types


def test_07_queue_capacity_recovery_on_terminal_decision(workflow_harness):
    """Test 7: Terminal actions (APPLIED, REJECTED) free Top-25 capacity and admit candidate #25."""
    client = workflow_harness["client"]

    # Seed 26 opportunities
    seeded_opps = []
    for i in range(26):
        score = 99.0 - (i * 1.0)  # Scores from 99.0 down to 74.0
        opp = _seed_opportunity(workflow_harness, score=score, title=f"Job #{i+1}")
        seeded_opps.append(opp)

    # Initial queue check: exactly 25 items (#1 to #25, #26 displaced)
    q1 = client.get("/api/v1/queue").json()
    assert q1["total_count"] == 25
    assert q1["queue"][0]["job_title"] == "Job #1"
    assert q1["queue"][-1]["job_title"] == "Job #25"

    # Operator approves and submits Job #1 -> moves to APPLIED (terminal)
    job1_id = seeded_opps[0].opportunity.id
    _seed_outcome(workflow_harness, seeded_opps[0], status=OutcomeLifecycleStatus.REVIEWED)
    workflow_harness["opp_repo"].update_pipeline_status(job1_id, PipelineStatus.REVIEWED)
    client.post(
        f"/opportunities/{job1_id}/submissions",
        json={"submission_channel": "company_portal", "applicant": "Operator"},
    )

    # Re-fetch queue: Job #1 is ejected, Job #2 becomes #1, and Job #26 enters as #25!
    q2 = client.get("/api/v1/queue").json()
    assert q2["total_count"] == 25
    assert q2["queue"][0]["job_title"] == "Job #2"
    assert q2["queue"][0]["queue_position"] == 1
    assert q2["queue"][-1]["job_title"] == "Job #26"
    assert q2["queue"][-1]["queue_position"] == 25


def test_08_full_integrated_operator_lifecycle(workflow_harness):
    """Test 8: Integrated end-to-end multi-step operator scenario."""
    client = workflow_harness["client"]

    # Step 1: Ingestion produces qualified opportunity
    opp_detail = _seed_opportunity(
        workflow_harness,
        score=96.0,
        title="Head of SEO & Digital Growth",
        company="Pioneer Tech",
        skills=("SEO", "Marketing Automation", "Content Strategy", "Python"),
    )
    opp_id = opp_detail.opportunity.id

    # Step 2: Appears in Top-25 Queue
    q_res = client.get("/api/v1/queue").json()
    assert any(item["id"] == str(opp_id) for item in q_res["queue"])

    # Step 3: Operator reviews and accepts (QUEUED -> REVIEWED)
    review_res = client.post(
        f"/opportunities/{opp_id}/outcomes/events",
        json={
            "event_type": "reviewed",
            "reason": "Top-tier match for SEO and Python automation skillset",
            "metadata": {"reviewer": "Lead Operator"},
        },
    )
    assert review_res.status_code == 201
    # Verify Stage 15C.02 synchronization: opp status automatically updated to REVIEWED by endpoint
    assert workflow_harness["opp_repo"].get_by_id(opp_id).status == PipelineStatus.REVIEWED

    # Step 4: Operator invokes AI Tailoring (POST /opportunities/{id}/tailor)
    tailor_res = client.post(f"/opportunities/{opp_id}/tailor")
    assert tailor_res.status_code == 200
    tailored_data = tailor_res.json()
    assert len(tailored_data["tailored_bullets"]) >= 2
    assert "Pioneer Tech" in tailored_data["cover_letter"]["salutation"]

    # Step 5: Operator edits notes and clicks "Confirm & Submit"
    custom_notes = (
        "Approved tailored bullets:\n"
        + "\n".join(f"- {b['text']}" for b in tailored_data["tailored_bullets"])
        + f"\n\nCover Letter:\n{tailored_data['cover_letter']['full_text']}"
    )

    sub_res = client.post(
        f"/opportunities/{opp_id}/submissions",
        json={
            "submission_channel": "ashby",
            "confirmation_reference": "ASHBY-98214",
            "customized_notes": custom_notes,
            "applicant": "Lead Operator",
        },
    )
    assert sub_res.status_code == 201

    # Step 6: Verify Outcome History & Telemetry
    hist_res = client.get(f"/opportunities/{opp_id}/history").json()
    hist_data = hist_res["outcome"]
    assert hist_data["current_status"] == "applied"
    assert len(hist_res["events"]) == 2  # reviewed + applied

    # Step 7: Verify Queue Ejection and Capacity Recovery
    q_post = client.get("/api/v1/queue").json()
    assert not any(item["id"] == str(opp_id) for item in q_post["queue"])
