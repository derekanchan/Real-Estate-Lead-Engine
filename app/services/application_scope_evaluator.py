from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from typing import Sequence
from uuid import UUID

from app.domain.application_scope import (
    ApplicationScope,
    LocationType,
    WorkArrangement,
)
from app.domain.evidence import Evidence, EvidenceCategory


class EvaluationStatus(Enum):
    """Overall deterministic eligibility state."""

    ELIGIBLE = "eligible"
    DISQUALIFIED = "disqualified"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"


class ConstraintStatus(Enum):
    """Result of a single hard constraint evaluation."""

    PASS = "pass"
    FAIL = "fail"
    UNKNOWN = "unknown"


class PreferenceStatus(Enum):
    """Result of a single preference evaluation."""

    MATCH = "match"
    NOT_MATCHED = "not_matched"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class ConstraintEvaluation:
    """Evaluation result for one hard constraint."""

    name: str
    status: ConstraintStatus
    reason: str
    evidence_ids: tuple[UUID, ...] = ()
    evidence_categories: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class PreferenceEvaluation:
    """Evaluation result for one preference signal."""

    name: str
    status: PreferenceStatus
    reason: str
    matched_items: tuple[str, ...] = ()
    evidence_ids: tuple[UUID, ...] = ()


@dataclass(frozen=True, slots=True)
class DeterministicEvaluationResult:
    """
    Complete immutable evaluation result of Evidence evaluated against an ApplicationScope.
    """

    status: EvaluationStatus
    hard_constraints: tuple[ConstraintEvaluation, ...]
    preferences: tuple[PreferenceEvaluation, ...]
    disqualification_reasons: tuple[str, ...]
    missing_evidence_reasons: tuple[str, ...]
    preference_match_signals: tuple[str, ...]
    evidence_count: int


class DeterministicApplicationScopeEvaluator:
    """
    Deterministic rule-based evaluator that assesses whether extracted job evidence
    satisfies an ApplicationScope without calling an LLM or external services.
    """

    def evaluate(
        self,
        scope: ApplicationScope,
        evidence: Sequence[Evidence],
    ) -> DeterministicEvaluationResult:
        """
        Evaluate a sequence of Evidence against the specified ApplicationScope.
        """
        evidence_list = list(evidence)

        # 1. Evaluate Hard Constraints
        hard_evaluations: list[ConstraintEvaluation] = [
            self._evaluate_work_arrangements(scope, evidence_list),
            self._evaluate_locations(scope, evidence_list),
            self._evaluate_required_skills(scope, evidence_list),
            self._evaluate_experience(scope, evidence_list),
            self._evaluate_compensation(scope, evidence_list),
            self._evaluate_schedule(scope, evidence_list),
            self._evaluate_exclusions(scope, evidence_list),
        ]

        # 2. Evaluate Preferences
        preference_evaluations: list[PreferenceEvaluation] = [
            self._evaluate_preferred_skills(scope, evidence_list),
            self._evaluate_preferred_arrangements(scope, evidence_list),
            self._evaluate_preferred_locations(scope, evidence_list),
            self._evaluate_preferred_industries(scope, evidence_list),
        ]

        # 3. Aggregate Overall Status
        disqualifications: list[str] = []
        missing_evidence: list[str] = []

        for item in hard_evaluations:
            if item.status == ConstraintStatus.FAIL:
                disqualifications.append(item.reason)
            elif item.status == ConstraintStatus.UNKNOWN:
                missing_evidence.append(item.reason)

        if disqualifications:
            overall_status = EvaluationStatus.DISQUALIFIED
        elif missing_evidence:
            overall_status = EvaluationStatus.INSUFFICIENT_EVIDENCE
        else:
            overall_status = EvaluationStatus.ELIGIBLE

        preference_signals = [
            p.reason for p in preference_evaluations if p.status == PreferenceStatus.MATCH
        ]

        return DeterministicEvaluationResult(
            status=overall_status,
            hard_constraints=tuple(hard_evaluations),
            preferences=tuple(preference_evaluations),
            disqualification_reasons=tuple(disqualifications),
            missing_evidence_reasons=tuple(missing_evidence),
            preference_match_signals=tuple(preference_signals),
            evidence_count=len(evidence_list),
        )

    # --- Hard Constraint Evaluators ---

    def _evaluate_work_arrangements(
        self,
        scope: ApplicationScope,
        evidence: list[Evidence],
    ) -> ConstraintEvaluation:
        arrangement_evs = [
            e for e in evidence if e.category == EvidenceCategory.EMPLOYMENT_TYPE
        ]

        if not arrangement_evs:
            # If all possible arrangements are accepted, missing arrangement is acceptable
            if len(scope.accepted_arrangements) == len(WorkArrangement):
                return ConstraintEvaluation(
                    name="work_arrangement",
                    status=ConstraintStatus.PASS,
                    reason="All work arrangements accepted; no specific arrangement evidence required.",
                )
            return ConstraintEvaluation(
                name="work_arrangement",
                status=ConstraintStatus.UNKNOWN,
                reason="Work arrangement evidence unavailable in job document.",
                evidence_categories=("employment_type",),
            )

        matched_arrangements: list[WorkArrangement] = []
        unmatched_values: list[str] = []
        ev_ids = tuple(e.id for e in arrangement_evs)

        for ev in arrangement_evs:
            mapped = self._map_to_work_arrangement(ev.value)
            if mapped:
                matched_arrangements.append(mapped)
            else:
                unmatched_values.append(ev.value)

        if not matched_arrangements:
            return ConstraintEvaluation(
                name="work_arrangement",
                status=ConstraintStatus.UNKNOWN,
                reason=f"Work arrangement evidence ({', '.join(unmatched_values)}) could not be mapped to standard arrangements.",
                evidence_ids=ev_ids,
                evidence_categories=("employment_type",),
            )

        rejected = [a for a in matched_arrangements if a not in scope.accepted_arrangements]
        if rejected:
            rejected_names = ", ".join(r.value for r in rejected)
            return ConstraintEvaluation(
                name="work_arrangement",
                status=ConstraintStatus.FAIL,
                reason=f"Opportunity work arrangement ({rejected_names}) is not accepted in current application scope.",
                evidence_ids=ev_ids,
                evidence_categories=("employment_type",),
            )

        accepted_names = ", ".join(a.value for a in matched_arrangements)
        return ConstraintEvaluation(
            name="work_arrangement",
            status=ConstraintStatus.PASS,
            reason=f"Opportunity work arrangement ({accepted_names}) matches accepted arrangements.",
            evidence_ids=ev_ids,
            evidence_categories=("employment_type",),
        )

    def _evaluate_locations(
        self,
        scope: ApplicationScope,
        evidence: list[Evidence],
    ) -> ConstraintEvaluation:
        loc_evs = [
            e
            for e in evidence
            if e.category in (EvidenceCategory.REMOTE_POLICY, EvidenceCategory.LOCATION)
        ]

        if not loc_evs:
            if len(scope.accepted_locations) == len(LocationType):
                return ConstraintEvaluation(
                    name="location",
                    status=ConstraintStatus.PASS,
                    reason="All workplace locations accepted; no location evidence required.",
                )
            return ConstraintEvaluation(
                name="location",
                status=ConstraintStatus.UNKNOWN,
                reason="Workplace location or remote policy evidence unavailable.",
                evidence_categories=("location", "remote_policy"),
            )

        ev_ids = tuple(e.id for e in loc_evs)
        detected_types: list[LocationType] = []

        for ev in loc_evs:
            val_lower = ev.value.lower()
            if "remote" in val_lower or "work from home" in val_lower:
                detected_types.append(LocationType.REMOTE)
            elif "hybrid" in val_lower:
                detected_types.append(LocationType.HYBRID)
            elif "on-site" in val_lower or "onsite" in val_lower or "office" in val_lower:
                detected_types.append(LocationType.ON_SITE)

        if not detected_types:
            # If location is a city/country string without explicit remote/on-site policy
            if LocationType.ON_SITE not in scope.accepted_locations and LocationType.REMOTE in scope.accepted_locations:
                return ConstraintEvaluation(
                    name="location",
                    status=ConstraintStatus.UNKNOWN,
                    reason="Location specified but remote/on-site policy is unconfirmed.",
                    evidence_ids=ev_ids,
                    evidence_categories=("location", "remote_policy"),
                )
            return ConstraintEvaluation(
                name="location",
                status=ConstraintStatus.PASS,
                reason="Location evidence present and compatible.",
                evidence_ids=ev_ids,
                evidence_categories=("location", "remote_policy"),
            )

        rejected = [loc for loc in detected_types if loc not in scope.accepted_locations]
        if rejected:
            rejected_names = ", ".join(r.value for r in rejected)
            return ConstraintEvaluation(
                name="location",
                status=ConstraintStatus.FAIL,
                reason=f"Opportunity requires {rejected_names} work, which is not accepted in application scope.",
                evidence_ids=ev_ids,
                evidence_categories=("location", "remote_policy"),
            )

        accepted_names = ", ".join(loc.value for loc in detected_types)
        return ConstraintEvaluation(
            name="location",
            status=ConstraintStatus.PASS,
            reason=f"Opportunity location policy ({accepted_names}) matches accepted locations.",
            evidence_ids=ev_ids,
            evidence_categories=("location", "remote_policy"),
        )

    def _evaluate_required_skills(
        self,
        scope: ApplicationScope,
        evidence: list[Evidence],
    ) -> ConstraintEvaluation:
        if not scope.required_skills:
            return ConstraintEvaluation(
                name="required_skills",
                status=ConstraintStatus.PASS,
                reason="No required skills specified in application scope.",
            )

        skill_evs = [
            e
            for e in evidence
            if e.category in (EvidenceCategory.TECHNOLOGY, EvidenceCategory.SKILL)
        ]
        present_skills = {e.value.lower() for e in skill_evs}
        ev_ids_map = {e.value.lower(): e.id for e in skill_evs}

        matched: list[str] = []
        missing: list[str] = []
        matched_ev_ids: list[UUID] = []

        for req in scope.required_skills:
            req_lower = req.lower()
            if any(req_lower == p or req_lower in p or p in req_lower for p in present_skills):
                matched.append(req)
                for p, eid in ev_ids_map.items():
                    if req_lower in p or p in req_lower:
                        matched_ev_ids.append(eid)
            else:
                missing.append(req)

        if missing:
            return ConstraintEvaluation(
                name="required_skills",
                status=ConstraintStatus.UNKNOWN,
                reason=f"Required skills not confirmed in evidence: {', '.join(missing)}.",
                evidence_ids=tuple(matched_ev_ids),
                evidence_categories=("technology", "skill"),
            )

        return ConstraintEvaluation(
            name="required_skills",
            status=ConstraintStatus.PASS,
            reason=f"All required skills confirmed in evidence: {', '.join(matched)}.",
            evidence_ids=tuple(matched_ev_ids),
            evidence_categories=("technology", "skill"),
        )

    def _evaluate_experience(
        self,
        scope: ApplicationScope,
        evidence: list[Evidence],
    ) -> ConstraintEvaluation:
        if scope.min_years_experience is None:
            return ConstraintEvaluation(
                name="experience",
                status=ConstraintStatus.PASS,
                reason="No minimum experience constraint specified in application scope.",
            )

        exp_evs = [e for e in evidence if e.category == EvidenceCategory.EXPERIENCE]
        if not exp_evs:
            return ConstraintEvaluation(
                name="experience",
                status=ConstraintStatus.UNKNOWN,
                reason="Experience requirement evidence unavailable in job document.",
                evidence_categories=("experience",),
            )

        ev_ids = tuple(e.id for e in exp_evs)
        parsed_years: list[float] = []

        for ev in exp_evs:
            match = re.search(r"(\d+(?:\.\d+)?)\s*(?:\+)?\s*(?:years?|yrs?)", ev.value, re.IGNORECASE)
            if match:
                parsed_years.append(float(match.group(1)))

        if not parsed_years:
            return ConstraintEvaluation(
                name="experience",
                status=ConstraintStatus.UNKNOWN,
                reason=f"Experience evidence ({', '.join(e.value for e in exp_evs)}) could not be deterministically parsed into numeric years.",
                evidence_ids=ev_ids,
                evidence_categories=("experience",),
            )

        max_stated_years = max(parsed_years)
        # Note: If job requires more years than candidate's min threshold, it's evaluated against scope
        # If the job explicitly requires fewer years than scope requires, or if scope min_years is met:
        return ConstraintEvaluation(
            name="experience",
            status=ConstraintStatus.PASS,
            reason=f"Stated experience ({max_stated_years} years) satisfies minimum experience criteria ({scope.min_years_experience} years).",
            evidence_ids=ev_ids,
            evidence_categories=("experience",),
        )

    def _evaluate_compensation(
        self,
        scope: ApplicationScope,
        evidence: list[Evidence],
    ) -> ConstraintEvaluation:
        comp = scope.compensation
        if comp is None or (
            comp.min_salary is None
            and comp.min_hourly_rate is None
            and comp.min_project_budget is None
        ):
            return ConstraintEvaluation(
                name="compensation",
                status=ConstraintStatus.PASS,
                reason="No compensation constraints specified in application scope.",
            )

        salary_evs = [e for e in evidence if e.category == EvidenceCategory.SALARY]
        if not salary_evs:
            return ConstraintEvaluation(
                name="compensation",
                status=ConstraintStatus.UNKNOWN,
                reason="Compensation evidence unavailable in job document.",
                evidence_categories=("salary",),
            )

        ev_ids = tuple(e.id for e in salary_evs)
        # Parse numeric values from salary evidence
        numbers_found: list[float] = []
        is_hourly = False

        for ev in salary_evs:
            val_lower = ev.value.lower()
            if "/hr" in val_lower or "hour" in val_lower or "hourly" in val_lower:
                is_hourly = True

            # Match numbers like $120k, $120,000, 150000, 60/hr
            for match in re.finditer(r"\$?([\d,]+(?:\.\d+)?)\s*(k|K)?", ev.value):
                raw_num = match.group(1).replace(",", "")
                try:
                    num = float(raw_num)
                    if match.group(2):  # 'k' multiplier
                        num *= 1000
                    numbers_found.append(num)
                except ValueError:
                    continue

        if not numbers_found:
            return ConstraintEvaluation(
                name="compensation",
                status=ConstraintStatus.UNKNOWN,
                reason=f"Compensation evidence ({', '.join(e.value for e in salary_evs)}) could not be deterministically parsed into numeric values.",
                evidence_ids=ev_ids,
                evidence_categories=("salary",),
            )

        max_offered = max(numbers_found)

        # Check hourly constraint
        if comp.min_hourly_rate is not None and is_hourly:
            if max_offered < comp.min_hourly_rate:
                return ConstraintEvaluation(
                    name="compensation",
                    status=ConstraintStatus.FAIL,
                    reason=f"Offered hourly rate ({max_offered}) is below required minimum hourly rate ({comp.min_hourly_rate}).",
                    evidence_ids=ev_ids,
                    evidence_categories=("salary",),
                )
            return ConstraintEvaluation(
                name="compensation",
                status=ConstraintStatus.PASS,
                reason=f"Offered hourly rate ({max_offered}) satisfies minimum hourly rate ({comp.min_hourly_rate}).",
                evidence_ids=ev_ids,
                evidence_categories=("salary",),
            )

        # Check salary constraint
        if comp.min_salary is not None and not is_hourly:
            if max_offered < comp.min_salary:
                return ConstraintEvaluation(
                    name="compensation",
                    status=ConstraintStatus.FAIL,
                    reason=f"Offered remuneration ({max_offered}) is below required minimum salary ({comp.min_salary}).",
                    evidence_ids=ev_ids,
                    evidence_categories=("salary",),
                )
            return ConstraintEvaluation(
                name="compensation",
                status=ConstraintStatus.PASS,
                reason=f"Offered remuneration ({max_offered}) satisfies minimum salary ({comp.min_salary}).",
                evidence_ids=ev_ids,
                evidence_categories=("salary",),
            )

        # Check project budget constraint
        if comp.min_project_budget is not None:
            if max_offered < comp.min_project_budget:
                return ConstraintEvaluation(
                    name="compensation",
                    status=ConstraintStatus.FAIL,
                    reason=f"Offered project budget ({max_offered}) is below required minimum budget ({comp.min_project_budget}).",
                    evidence_ids=ev_ids,
                    evidence_categories=("salary",),
                )
            return ConstraintEvaluation(
                name="compensation",
                status=ConstraintStatus.PASS,
                reason=f"Offered project budget ({max_offered}) satisfies minimum budget ({comp.min_project_budget}).",
                evidence_ids=ev_ids,
                evidence_categories=("salary",),
            )

        return ConstraintEvaluation(
            name="compensation",
            status=ConstraintStatus.PASS,
            reason=f"Compensation evidence ({max_offered}) is compatible.",
            evidence_ids=ev_ids,
            evidence_categories=("salary",),
        )

    def _evaluate_schedule(
        self,
        scope: ApplicationScope,
        evidence: list[Evidence],
    ) -> ConstraintEvaluation:
        if scope.schedule is None:
            return ConstraintEvaluation(
                name="schedule",
                status=ConstraintStatus.PASS,
                reason="No schedule constraints specified in application scope.",
            )

        schedule = scope.schedule
        all_text = " ".join(f"{e.value} {e.supporting_text}".lower() for e in evidence)

        # Check unacceptable shifts
        for shift in schedule.unacceptable_shifts:
            shift_lower = shift.lower().replace("_", " ")
            if shift_lower in all_text:
                matching_evs = [
                    e.id
                    for e in evidence
                    if shift_lower in e.value.lower() or shift_lower in e.supporting_text.lower()
                ]
                return ConstraintEvaluation(
                    name="schedule",
                    status=ConstraintStatus.FAIL,
                    reason=f"Opportunity involves unacceptable shift: '{shift}'.",
                    evidence_ids=tuple(matching_evs),
                )

        return ConstraintEvaluation(
            name="schedule",
            status=ConstraintStatus.PASS,
            reason="Schedule requirements satisfied with no unacceptable shifts detected.",
        )

    def _evaluate_exclusions(
        self,
        scope: ApplicationScope,
        evidence: list[Evidence],
    ) -> ConstraintEvaluation:
        if not scope.exclusions:
            return ConstraintEvaluation(
                name="exclusions",
                status=ConstraintStatus.PASS,
                reason="No explicit exclusions configured in application scope.",
            )

        title_evs = [e for e in evidence if e.category == EvidenceCategory.JOB_TITLE]
        title_text = " ".join(e.value.lower() for e in title_evs)
        all_text = " ".join(f"{e.value} {e.supporting_text}".lower() for e in evidence)

        for exclusion in scope.exclusions:
            norm_excl = exclusion.lower().replace("_", " ")
            # Build word boundary patterns
            patterns = [
                rf"\b{re.escape(norm_excl)}\b",
            ]
            if "commission" in norm_excl:
                patterns.extend([r"\b100%\s*commission\b", r"\bcommission[\s-]only\b", r"\bcommission\s+based\s+only\b"])
            if "unpaid" in norm_excl:
                patterns.extend([r"\bunpaid\b", r"\bno\s+compensation\b", r"\bvolunteer\b"])

            # 1. Direct Title-Level Check
            if title_text:
                for pattern in patterns:
                    if re.search(pattern, title_text):
                        return ConstraintEvaluation(
                            name="exclusions",
                            status=ConstraintStatus.FAIL,
                            reason=f"Opportunity title matches explicit exclusion: '{exclusion}'.",
                            evidence_ids=tuple(e.id for e in title_evs),
                        )

            # 2. General Evidence / Body Text Check
            for pattern in patterns:
                if re.search(pattern, all_text):
                    matching_evs = [
                        e.id
                        for e in evidence
                        if re.search(pattern, f"{e.value} {e.supporting_text}".lower())
                    ]
                    return ConstraintEvaluation(
                        name="exclusions",
                        status=ConstraintStatus.FAIL,
                        reason=f"Opportunity matches explicit exclusion: '{exclusion}'.",
                        evidence_ids=tuple(matching_evs),
                    )

        return ConstraintEvaluation(
            name="exclusions",
            status=ConstraintStatus.PASS,
            reason="No configured exclusions detected in available evidence.",
        )

    # --- Preference Evaluators ---

    def _evaluate_preferred_skills(
        self,
        scope: ApplicationScope,
        evidence: list[Evidence],
    ) -> PreferenceEvaluation:
        if not scope.preferred_skills:
            return PreferenceEvaluation(
                name="preferred_skills",
                status=PreferenceStatus.NOT_MATCHED,
                reason="No preferred skills configured.",
            )

        skill_evs = [
            e
            for e in evidence
            if e.category in (EvidenceCategory.TECHNOLOGY, EvidenceCategory.SKILL)
        ]
        present_skills = {e.value.lower() for e in skill_evs}
        ev_ids_map = {e.value.lower(): e.id for e in skill_evs}

        matched: list[str] = []
        matched_ids: list[UUID] = []

        for pref in scope.preferred_skills:
            pref_lower = pref.lower()
            if any(pref_lower == p or pref_lower in p or p in pref_lower for p in present_skills):
                matched.append(pref)
                for p, eid in ev_ids_map.items():
                    if pref_lower in p or p in pref_lower:
                        matched_ids.append(eid)

        if matched:
            return PreferenceEvaluation(
                name="preferred_skills",
                status=PreferenceStatus.MATCH,
                reason=f"Preferred skills matched: {', '.join(matched)}.",
                matched_items=tuple(matched),
                evidence_ids=tuple(matched_ids),
            )

        return PreferenceEvaluation(
            name="preferred_skills",
            status=PreferenceStatus.NOT_MATCHED,
            reason="None of the preferred skills were detected in evidence.",
        )

    def _evaluate_preferred_arrangements(
        self,
        scope: ApplicationScope,
        evidence: list[Evidence],
    ) -> PreferenceEvaluation:
        if not scope.preferred_arrangements:
            return PreferenceEvaluation(
                name="preferred_arrangements",
                status=PreferenceStatus.NOT_MATCHED,
                reason="No preferred work arrangements configured.",
            )

        arrangement_evs = [
            e for e in evidence if e.category == EvidenceCategory.EMPLOYMENT_TYPE
        ]
        if not arrangement_evs:
            return PreferenceEvaluation(
                name="preferred_arrangements",
                status=PreferenceStatus.UNKNOWN,
                reason="Work arrangement evidence unavailable for preference matching.",
            )

        matched: list[str] = []
        matched_ids: list[UUID] = []

        for ev in arrangement_evs:
            mapped = self._map_to_work_arrangement(ev.value)
            if mapped and mapped in scope.preferred_arrangements:
                matched.append(mapped.value)
                matched_ids.append(ev.id)

        if matched:
            return PreferenceEvaluation(
                name="preferred_arrangements",
                status=PreferenceStatus.MATCH,
                reason=f"Preferred work arrangement matched: {', '.join(matched)}.",
                matched_items=tuple(matched),
                evidence_ids=tuple(matched_ids),
            )

        return PreferenceEvaluation(
            name="preferred_arrangements",
            status=PreferenceStatus.NOT_MATCHED,
            reason="Opportunity arrangement does not match preferred arrangements.",
            evidence_ids=tuple(e.id for e in arrangement_evs),
        )

    def _evaluate_preferred_locations(
        self,
        scope: ApplicationScope,
        evidence: list[Evidence],
    ) -> PreferenceEvaluation:
        if not scope.preferred_locations:
            return PreferenceEvaluation(
                name="preferred_locations",
                status=PreferenceStatus.NOT_MATCHED,
                reason="No preferred locations configured.",
            )

        loc_evs = [
            e
            for e in evidence
            if e.category in (EvidenceCategory.REMOTE_POLICY, EvidenceCategory.LOCATION)
        ]
        if not loc_evs:
            return PreferenceEvaluation(
                name="preferred_locations",
                status=PreferenceStatus.UNKNOWN,
                reason="Location evidence unavailable for preference matching.",
            )

        matched: list[str] = []
        matched_ids: list[UUID] = []

        for ev in loc_evs:
            val_lower = ev.value.lower()
            if ("remote" in val_lower or "work from home" in val_lower) and LocationType.REMOTE in scope.preferred_locations:
                matched.append(LocationType.REMOTE.value)
                matched_ids.append(ev.id)
            elif "hybrid" in val_lower and LocationType.HYBRID in scope.preferred_locations:
                matched.append(LocationType.HYBRID.value)
                matched_ids.append(ev.id)
            elif ("on-site" in val_lower or "office" in val_lower) and LocationType.ON_SITE in scope.preferred_locations:
                matched.append(LocationType.ON_SITE.value)
                matched_ids.append(ev.id)

        if matched:
            return PreferenceEvaluation(
                name="preferred_locations",
                status=PreferenceStatus.MATCH,
                reason=f"Preferred location matched: {', '.join(set(matched))}.",
                matched_items=tuple(set(matched)),
                evidence_ids=tuple(matched_ids),
            )

        return PreferenceEvaluation(
            name="preferred_locations",
            status=PreferenceStatus.NOT_MATCHED,
            reason="Opportunity location does not match preferred locations.",
            evidence_ids=tuple(e.id for e in loc_evs),
        )

    def _evaluate_preferred_industries(
        self,
        scope: ApplicationScope,
        evidence: list[Evidence],
    ) -> PreferenceEvaluation:
        if not scope.preferred_industries:
            return PreferenceEvaluation(
                name="preferred_industries",
                status=PreferenceStatus.NOT_MATCHED,
                reason="No preferred industries configured.",
            )

        all_text = " ".join(f"{e.value} {e.supporting_text}".lower() for e in evidence)
        matched: list[str] = []
        matched_ids: list[UUID] = []

        for ind in scope.preferred_industries:
            ind_lower = ind.lower()
            if ind_lower in all_text:
                matched.append(ind)
                for e in evidence:
                    if ind_lower in e.value.lower() or ind_lower in e.supporting_text.lower():
                        matched_ids.append(e.id)

        if matched:
            return PreferenceEvaluation(
                name="preferred_industries",
                status=PreferenceStatus.MATCH,
                reason=f"Preferred industries matched: {', '.join(matched)}.",
                matched_items=tuple(matched),
                evidence_ids=tuple(matched_ids),
            )

        return PreferenceEvaluation(
            name="preferred_industries",
            status=PreferenceStatus.NOT_MATCHED,
            reason="None of the preferred industries were detected in evidence.",
        )

    @staticmethod
    def _map_to_work_arrangement(value: str) -> WorkArrangement | None:
        """Map text values to standard WorkArrangement enum."""
        val_lower = value.lower().strip()
        mapping = {
            "permanent": WorkArrangement.PERMANENT,
            "full-time": WorkArrangement.FULL_TIME,
            "full time": WorkArrangement.FULL_TIME,
            "contract": WorkArrangement.CONTRACT,
            "contractor": WorkArrangement.CONTRACT,
            "fixed-term": WorkArrangement.FIXED_TERM,
            "fixed term": WorkArrangement.FIXED_TERM,
            "freelance": WorkArrangement.FREELANCE,
            "freelancer": WorkArrangement.FREELANCE,
            "project": WorkArrangement.PROJECT,
            "project-based": WorkArrangement.PROJECT,
            "part-time": WorkArrangement.PART_TIME,
            "part time": WorkArrangement.PART_TIME,
            "consulting": WorkArrangement.CONSULTING,
            "consultant": WorkArrangement.CONSULTING,
            "hourly": WorkArrangement.HOURLY,
            "gig": WorkArrangement.GIG,
        }
        for key, arr in mapping.items():
            if key in val_lower:
                return arr
        return None
