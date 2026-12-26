from dataclasses import FrozenInstanceError
from uuid import uuid4

import pytest

from app.domain.application_scope import (
    ApplicationScope,
    CompensationConstraint,
    LocationType,
    ScheduleConstraint,
    WorkArrangement,
)
from app.domain.evidence import Evidence, EvidenceCategory
from app.services.application_scope_evaluator import (
    ConstraintStatus,
    DeterministicApplicationScopeEvaluator,
    EvaluationStatus,
    PreferenceStatus,
)


@pytest.fixture
def evaluator():
    return DeterministicApplicationScopeEvaluator()


# --- Hard Constraint Tests ---

def test_accepted_arrangement_passes(evaluator):
    doc_id = uuid4()
    ev_id = uuid4()
    scope = ApplicationScope(
        accepted_arrangements=frozenset([WorkArrangement.CONTRACT, WorkArrangement.FREELANCE])
    )
    evidence = [
        Evidence(
            id=ev_id,
            category=EvidenceCategory.EMPLOYMENT_TYPE,
            value="Contract",
            supporting_text="Contract position",
            source_document_id=doc_id,
        )
    ]

    result = evaluator.evaluate(scope, evidence)

    assert result.status == EvaluationStatus.ELIGIBLE
    arrangement_eval = next(c for c in result.hard_constraints if c.name == "work_arrangement")
    assert arrangement_eval.status == ConstraintStatus.PASS
    assert ev_id in arrangement_eval.evidence_ids
    assert "contract" in arrangement_eval.reason.lower()


def test_rejected_arrangement_disqualifies(evaluator):
    doc_id = uuid4()
    scope = ApplicationScope(
        accepted_arrangements=frozenset([WorkArrangement.FREELANCE])
    )
    evidence = [
        Evidence(
            category=EvidenceCategory.EMPLOYMENT_TYPE,
            value="Full-time Permanent",
            supporting_text="Full-time permanent role",
            source_document_id=doc_id,
        )
    ]

    result = evaluator.evaluate(scope, evidence)

    assert result.status == EvaluationStatus.DISQUALIFIED
    assert len(result.disqualification_reasons) > 0
    assert any("not accepted" in r for r in result.disqualification_reasons)


def test_missing_arrangement_evidence_unresolved(evaluator):
    doc_id = uuid4()
    scope = ApplicationScope(
        accepted_arrangements=frozenset([WorkArrangement.FREELANCE])
    )
    evidence = [
        Evidence(
            category=EvidenceCategory.JOB_TITLE,
            value="Backend Engineer",
            supporting_text="Backend Engineer",
            source_document_id=doc_id,
        )
    ]

    result = evaluator.evaluate(scope, evidence)

    assert result.status == EvaluationStatus.INSUFFICIENT_EVIDENCE
    assert len(result.missing_evidence_reasons) > 0
    arrangement_eval = next(c for c in result.hard_constraints if c.name == "work_arrangement")
    assert arrangement_eval.status == ConstraintStatus.UNKNOWN


def test_accepted_remote_location_passes(evaluator):
    doc_id = uuid4()
    scope = ApplicationScope(
        accepted_locations=frozenset([LocationType.REMOTE])
    )
    evidence = [
        Evidence(
            category=EvidenceCategory.REMOTE_POLICY,
            value="Remote",
            supporting_text="100% remote position",
            source_document_id=doc_id,
        )
    ]

    result = evaluator.evaluate(scope, evidence)

    assert result.status == EvaluationStatus.ELIGIBLE
    loc_eval = next(c for c in result.hard_constraints if c.name == "location")
    assert loc_eval.status == ConstraintStatus.PASS


def test_incompatible_location_disqualifies(evaluator):
    doc_id = uuid4()
    scope = ApplicationScope(
        accepted_locations=frozenset([LocationType.REMOTE])
    )
    evidence = [
        Evidence(
            category=EvidenceCategory.LOCATION,
            value="On-site in New York office",
            supporting_text="Must work on-site",
            source_document_id=doc_id,
        )
    ]

    result = evaluator.evaluate(scope, evidence)

    assert result.status == EvaluationStatus.DISQUALIFIED
    loc_eval = next(c for c in result.hard_constraints if c.name == "location")
    assert loc_eval.status == ConstraintStatus.FAIL


def test_required_skill_present_passes(evaluator):
    doc_id = uuid4()
    scope = ApplicationScope(required_skills=("Python", "FastAPI"))
    evidence = [
        Evidence(
            category=EvidenceCategory.TECHNOLOGY,
            value="Python",
            supporting_text="Python required",
            source_document_id=doc_id,
        ),
        Evidence(
            category=EvidenceCategory.TECHNOLOGY,
            value="FastAPI",
            supporting_text="FastAPI required",
            source_document_id=doc_id,
        ),
    ]

    result = evaluator.evaluate(scope, evidence)

    assert result.status == EvaluationStatus.ELIGIBLE
    skill_eval = next(c for c in result.hard_constraints if c.name == "required_skills")
    assert skill_eval.status == ConstraintStatus.PASS


def test_required_skill_absent_is_unknown_not_disqualified(evaluator):
    doc_id = uuid4()
    scope = ApplicationScope(required_skills=("Python", "Rust"))
    evidence = [
        Evidence(
            category=EvidenceCategory.TECHNOLOGY,
            value="Python",
            supporting_text="Python required",
            source_document_id=doc_id,
        )
    ]

    result = evaluator.evaluate(scope, evidence)

    # Missing skill in evidence leads to INSUFFICIENT_EVIDENCE, NOT DISQUALIFIED
    assert result.status == EvaluationStatus.INSUFFICIENT_EVIDENCE
    skill_eval = next(c for c in result.hard_constraints if c.name == "required_skills")
    assert skill_eval.status == ConstraintStatus.UNKNOWN
    assert "Rust" in skill_eval.reason


def test_minimum_experience_passes(evaluator):
    doc_id = uuid4()
    scope = ApplicationScope(min_years_experience=3.0)
    evidence = [
        Evidence(
            category=EvidenceCategory.EXPERIENCE,
            value="5+ years of software development experience",
            supporting_text="5+ years of software development experience",
            source_document_id=doc_id,
        )
    ]

    result = evaluator.evaluate(scope, evidence)

    assert result.status == EvaluationStatus.ELIGIBLE
    exp_eval = next(c for c in result.hard_constraints if c.name == "experience")
    assert exp_eval.status == ConstraintStatus.PASS


def test_missing_experience_evidence_is_unknown(evaluator):
    doc_id = uuid4()
    scope = ApplicationScope(min_years_experience=5.0)
    evidence = [
        Evidence(
            category=EvidenceCategory.TECHNOLOGY,
            value="Python",
            supporting_text="Python",
            source_document_id=doc_id,
        )
    ]

    result = evaluator.evaluate(scope, evidence)

    assert result.status == EvaluationStatus.INSUFFICIENT_EVIDENCE
    exp_eval = next(c for c in result.hard_constraints if c.name == "experience")
    assert exp_eval.status == ConstraintStatus.UNKNOWN


def test_compensation_above_minimum_passes(evaluator):
    doc_id = uuid4()
    scope = ApplicationScope(
        compensation=CompensationConstraint(min_salary=100000.0)
    )
    evidence = [
        Evidence(
            category=EvidenceCategory.SALARY,
            value="$120k - $140k per year",
            supporting_text="Salary: $120k - $140k per year",
            source_document_id=doc_id,
        )
    ]

    result = evaluator.evaluate(scope, evidence)

    assert result.status == EvaluationStatus.ELIGIBLE
    comp_eval = next(c for c in result.hard_constraints if c.name == "compensation")
    assert comp_eval.status == ConstraintStatus.PASS


def test_compensation_below_minimum_disqualifies(evaluator):
    doc_id = uuid4()
    scope = ApplicationScope(
        compensation=CompensationConstraint(min_salary=100000.0)
    )
    evidence = [
        Evidence(
            category=EvidenceCategory.SALARY,
            value="$80,000 per year",
            supporting_text="Salary: $80,000 per year",
            source_document_id=doc_id,
        )
    ]

    result = evaluator.evaluate(scope, evidence)

    assert result.status == EvaluationStatus.DISQUALIFIED
    comp_eval = next(c for c in result.hard_constraints if c.name == "compensation")
    assert comp_eval.status == ConstraintStatus.FAIL


def test_hourly_compensation_below_minimum_disqualifies(evaluator):
    doc_id = uuid4()
    scope = ApplicationScope(
        compensation=CompensationConstraint(min_hourly_rate=50.0)
    )
    evidence = [
        Evidence(
            category=EvidenceCategory.SALARY,
            value="$35/hr",
            supporting_text="Rate: $35/hr",
            source_document_id=doc_id,
        )
    ]

    result = evaluator.evaluate(scope, evidence)

    assert result.status == EvaluationStatus.DISQUALIFIED
    comp_eval = next(c for c in result.hard_constraints if c.name == "compensation")
    assert comp_eval.status == ConstraintStatus.FAIL


def test_missing_compensation_evidence_is_unknown(evaluator):
    doc_id = uuid4()
    scope = ApplicationScope(
        compensation=CompensationConstraint(min_salary=120000.0)
    )
    evidence = [
        Evidence(
            category=EvidenceCategory.TECHNOLOGY,
            value="Python",
            supporting_text="Python",
            source_document_id=doc_id,
        )
    ]

    result = evaluator.evaluate(scope, evidence)

    assert result.status == EvaluationStatus.INSUFFICIENT_EVIDENCE
    comp_eval = next(c for c in result.hard_constraints if c.name == "compensation")
    assert comp_eval.status == ConstraintStatus.UNKNOWN


def test_explicit_exclusion_disqualifies(evaluator):
    doc_id = uuid4()
    scope = ApplicationScope(exclusions=("commission_only", "unpaid"))
    evidence = [
        Evidence(
            category=EvidenceCategory.SALARY,
            value="100% Commission Based",
            supporting_text="This role is 100% commission based.",
            source_document_id=doc_id,
        )
    ]

    result = evaluator.evaluate(scope, evidence)

    assert result.status == EvaluationStatus.DISQUALIFIED
    excl_eval = next(c for c in result.hard_constraints if c.name == "exclusions")
    assert excl_eval.status == ConstraintStatus.FAIL


def test_unacceptable_shift_disqualifies(evaluator):
    doc_id = uuid4()
    scope = ApplicationScope(
        schedule=ScheduleConstraint(unacceptable_shifts=("night_shift",))
    )
    evidence = [
        Evidence(
            category=EvidenceCategory.EMPLOYMENT_TYPE,
            value="Night Shift Required",
            supporting_text="Must be available for regular night shift schedule",
            source_document_id=doc_id,
        )
    ]

    result = evaluator.evaluate(scope, evidence)

    assert result.status == EvaluationStatus.DISQUALIFIED
    sched_eval = next(c for c in result.hard_constraints if c.name == "schedule")
    assert sched_eval.status == ConstraintStatus.FAIL


# --- Preference Tests ---

def test_preferred_skill_match_recorded(evaluator):
    doc_id = uuid4()
    scope = ApplicationScope(preferred_skills=("FastAPI", "Docker"))
    evidence = [
        Evidence(
            category=EvidenceCategory.TECHNOLOGY,
            value="FastAPI",
            supporting_text="FastAPI framework",
            source_document_id=doc_id,
        )
    ]

    result = evaluator.evaluate(scope, evidence)

    assert result.status == EvaluationStatus.ELIGIBLE
    pref_eval = next(p for p in result.preferences if p.name == "preferred_skills")
    assert pref_eval.status == PreferenceStatus.MATCH
    assert "FastAPI" in pref_eval.matched_items
    assert len(result.preference_match_signals) == 1


def test_preferred_skill_absent_does_not_disqualify(evaluator):
    doc_id = uuid4()
    scope = ApplicationScope(preferred_skills=("Kubernetes",))
    evidence = [
        Evidence(
            category=EvidenceCategory.TECHNOLOGY,
            value="Python",
            supporting_text="Python",
            source_document_id=doc_id,
        )
    ]

    result = evaluator.evaluate(scope, evidence)

    # Opportunity remains ELIGIBLE; preference mismatch is NOT a disqualifier
    assert result.status == EvaluationStatus.ELIGIBLE
    pref_eval = next(p for p in result.preferences if p.name == "preferred_skills")
    assert pref_eval.status == PreferenceStatus.NOT_MATCHED


def test_preferred_arrangement_match(evaluator):
    doc_id = uuid4()
    scope = ApplicationScope(
        accepted_arrangements=frozenset([WorkArrangement.CONTRACT, WorkArrangement.FREELANCE]),
        preferred_arrangements=frozenset([WorkArrangement.FREELANCE]),
    )
    evidence = [
        Evidence(
            category=EvidenceCategory.EMPLOYMENT_TYPE,
            value="Freelance",
            supporting_text="Freelance project",
            source_document_id=doc_id,
        )
    ]

    result = evaluator.evaluate(scope, evidence)

    assert result.status == EvaluationStatus.ELIGIBLE
    pref_eval = next(p for p in result.preferences if p.name == "preferred_arrangements")
    assert pref_eval.status == PreferenceStatus.MATCH


def test_non_preferred_but_accepted_arrangement_remains_eligible(evaluator):
    doc_id = uuid4()
    scope = ApplicationScope(
        accepted_arrangements=frozenset([WorkArrangement.CONTRACT, WorkArrangement.FREELANCE]),
        preferred_arrangements=frozenset([WorkArrangement.FREELANCE]),
    )
    evidence = [
        Evidence(
            category=EvidenceCategory.EMPLOYMENT_TYPE,
            value="Contract",
            supporting_text="6-month contract",
            source_document_id=doc_id,
        )
    ]

    result = evaluator.evaluate(scope, evidence)

    assert result.status == EvaluationStatus.ELIGIBLE
    pref_eval = next(p for p in result.preferences if p.name == "preferred_arrangements")
    assert pref_eval.status == PreferenceStatus.NOT_MATCHED


# --- Immutability & Traceability Tests ---

def test_evaluation_result_immutability(evaluator):
    result = evaluator.evaluate(ApplicationScope(), [])
    with pytest.raises(FrozenInstanceError):
        result.status = EvaluationStatus.DISQUALIFIED  # type: ignore


def test_evidence_traceability(evaluator):
    doc_id = uuid4()
    ev_id = uuid4()
    scope = ApplicationScope(required_skills=("Python",))
    evidence = [
        Evidence(
            id=ev_id,
            category=EvidenceCategory.TECHNOLOGY,
            value="Python",
            supporting_text="Python developer",
            source_document_id=doc_id,
        )
    ]

    result = evaluator.evaluate(scope, evidence)

    skill_eval = next(c for c in result.hard_constraints if c.name == "required_skills")
    assert ev_id in skill_eval.evidence_ids
    assert result.evidence_count == 1
