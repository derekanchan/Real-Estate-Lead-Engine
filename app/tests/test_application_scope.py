from dataclasses import FrozenInstanceError

import pytest

from app.domain.application_scope import (
    ApplicationScope,
    CompensationConstraint,
    LocationType,
    PriorityStrategy,
    ScheduleConstraint,
    WorkArrangement,
)


def test_default_application_scope_creation():
    scope = ApplicationScope()

    assert scope.daily_opportunity_target == 10
    assert scope.minimum_match_score == 70.0
    assert scope.priority_strategy == PriorityStrategy.BALANCED
    assert WorkArrangement.PERMANENT in scope.accepted_arrangements
    assert WorkArrangement.FREELANCE in scope.accepted_arrangements
    assert LocationType.REMOTE in scope.accepted_locations
    assert scope.required_skills == ()
    assert scope.preferred_skills == ()
    assert scope.exclusions == ()
    assert scope.compensation is None
    assert scope.schedule is None


def test_custom_application_scope_all_fields():
    compensation = CompensationConstraint(
        min_salary=120000.0,
        min_hourly_rate=60.0,
        min_project_budget=3000.0,
        currency="USD",
    )
    schedule = ScheduleConstraint(
        max_hours_per_day=8.0,
        max_hours_per_week=40.0,
        unacceptable_shifts=("night_shift",),
        acceptable_windows=("09:00-18:00 UTC",),
    )
    scope = ApplicationScope(
        accepted_arrangements=frozenset([WorkArrangement.FREELANCE, WorkArrangement.CONTRACT]),
        accepted_locations=frozenset([LocationType.REMOTE]),
        required_skills=("Python", "FastAPI"),
        preferred_skills=("n8n", "Docker", "Supabase"),
        min_years_experience=3.5,
        exclusions=("commission_only", "unpaid"),
        compensation=compensation,
        schedule=schedule,
        preferred_arrangements=frozenset([WorkArrangement.FREELANCE]),
        preferred_locations=frozenset([LocationType.REMOTE]),
        preferred_industries=("AI", "SaaS"),
        daily_opportunity_target=15,
        minimum_match_score=80.0,
        priority_strategy=PriorityStrategy.FASTEST_INCOME,
    )

    assert scope.daily_opportunity_target == 15
    assert scope.minimum_match_score == 80.0
    assert scope.priority_strategy == PriorityStrategy.FASTEST_INCOME
    assert scope.accepted_arrangements == frozenset([WorkArrangement.FREELANCE, WorkArrangement.CONTRACT])
    assert scope.accepted_locations == frozenset([LocationType.REMOTE])
    assert scope.required_skills == ("Python", "FastAPI")
    assert scope.preferred_skills == ("n8n", "Docker", "Supabase")
    assert scope.min_years_experience == 3.5
    assert scope.exclusions == ("commission_only", "unpaid")
    assert scope.compensation == compensation
    assert scope.schedule == schedule
    assert scope.preferred_arrangements == frozenset([WorkArrangement.FREELANCE])


def test_work_arrangements_flexibility():
    arrangements = (
        WorkArrangement.PERMANENT,
        WorkArrangement.FULL_TIME,
        WorkArrangement.CONTRACT,
        WorkArrangement.FIXED_TERM,
        WorkArrangement.FREELANCE,
        WorkArrangement.PROJECT,
        WorkArrangement.PART_TIME,
        WorkArrangement.CONSULTING,
        WorkArrangement.HOURLY,
        WorkArrangement.GIG,
    )
    scope = ApplicationScope(accepted_arrangements=frozenset(arrangements))
    assert len(scope.accepted_arrangements) == len(arrangements)


def test_priority_strategies():
    strategies = [
        PriorityStrategy.FASTEST_INCOME,
        PriorityStrategy.HIGHEST_REMUNERATION,
        PriorityStrategy.STRONGEST_SKILL_MATCH,
        PriorityStrategy.BALANCED,
    ]
    for strategy in strategies:
        scope = ApplicationScope(priority_strategy=strategy)
        assert scope.priority_strategy == strategy


def test_immutability():
    scope = ApplicationScope()
    with pytest.raises(FrozenInstanceError):
        scope.daily_opportunity_target = 20  # type: ignore

    with pytest.raises(FrozenInstanceError):
        scope.minimum_match_score = 90.0  # type: ignore


def test_invalid_daily_opportunity_target():
    with pytest.raises(ValueError, match="daily_opportunity_target must be a positive integer"):
        ApplicationScope(daily_opportunity_target=0)

    with pytest.raises(ValueError, match="daily_opportunity_target must be a positive integer"):
        ApplicationScope(daily_opportunity_target=-5)


def test_invalid_minimum_match_score():
    with pytest.raises(ValueError, match="minimum_match_score must be between 0.0 and 100.0"):
        ApplicationScope(minimum_match_score=-1.0)

    with pytest.raises(ValueError, match="minimum_match_score must be between 0.0 and 100.0"):
        ApplicationScope(minimum_match_score=105.0)


def test_invalid_min_years_experience():
    with pytest.raises(ValueError, match="min_years_experience cannot be negative"):
        ApplicationScope(min_years_experience=-2.0)


def test_contradictory_arrangements_preference():
    with pytest.raises(ValueError, match="preferred_arrangements contains arrangements not in accepted_arrangements"):
        ApplicationScope(
            accepted_arrangements=frozenset([WorkArrangement.FREELANCE]),
            preferred_arrangements=frozenset([WorkArrangement.PERMANENT]),
        )


def test_contradictory_locations_preference():
    with pytest.raises(ValueError, match="preferred_locations contains locations not in accepted_locations"):
        ApplicationScope(
            accepted_locations=frozenset([LocationType.REMOTE]),
            preferred_locations=frozenset([LocationType.ON_SITE]),
        )


def test_compensation_constraint_validation():
    with pytest.raises(ValueError, match="min_salary cannot be negative"):
        CompensationConstraint(min_salary=-1000.0)

    with pytest.raises(ValueError, match="min_hourly_rate cannot be negative"):
        CompensationConstraint(min_hourly_rate=-20.0)

    with pytest.raises(ValueError, match="min_project_budget cannot be negative"):
        CompensationConstraint(min_project_budget=-500.0)


def test_schedule_constraint_validation():
    with pytest.raises(ValueError, match="max_hours_per_day must be positive"):
        ScheduleConstraint(max_hours_per_day=0)

    with pytest.raises(ValueError, match="max_hours_per_week must be positive"):
        ScheduleConstraint(max_hours_per_week=-10)

    with pytest.raises(ValueError, match="max_hours_per_week .* cannot exceed 7 \\* max_hours_per_day"):
        ScheduleConstraint(max_hours_per_day=5.0, max_hours_per_week=40.0)
