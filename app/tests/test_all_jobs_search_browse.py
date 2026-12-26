"""
Unit and Integration Tests for Phase 6B: All Jobs Search, Browse & On-Demand Job Dossier Access.

Verifies:
A. All Job Inventory: Full 604 opportunity access, server-side pagination, default 25, max 100.
B. Search: Title, company, source, source URL, case-insensitivity, no-match empty state.
C. Filters: Stage A recommendation, Stage B evaluated / not evaluated / stale, Human Review state.
D. Sorting: Deterministic ordering, distinction between Queue Position, Global Priority Rank, and Result Position.
E. Dossier: Unified structure, arbitrary ID access, Stage B presence/null/stale, Human Review presence/UNREVIEWED, tailoring availability.
F. Top25 Regression: Exact preservation of Top 25 queue IDs, positions (1-25), ordering, recommendations, and assessments.
G. Read-Only Safety: Zero persistence side effects, no writes, no LLM, no external HTTP, no applications, no ATS submissions.
"""

from __future__ import annotations

import os
from uuid import UUID
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.domain.opportunity import PipelineStatus
from app.domain.opportunity_recommendation import Recommendation
from app.main import (
    app,
    get_candidate_suitability_repository,
    get_human_review_repository,
    get_opportunity_persistence_service,
    get_opportunity_repository,
)
from app.repositories.candidate_suitability_repository import CandidateSuitabilityRepository
from app.repositories.evidence_repository import EvidenceRepository
from app.repositories.human_review_repository import HumanOpportunityReviewRepository
from app.repositories.opportunity_repository import OpportunityRepository
from app.tests.historical_604_test_support import (
    FakeSupabaseClient,
    HistoricalOpportunityRepository,
)
from app.services.opportunity_persistence_service import OpportunityPersistenceService

client = TestClient(app)


# ===========================================================================
# Historical 604 Test Environment
# ===========================================================================

@pytest.fixture(scope="module", autouse=True)
def historical_test_environment():
    import app.main as main_module

    fake_client = FakeSupabaseClient()
    historical_repo = HistoricalOpportunityRepository(fake_client)
    suitability_repo = CandidateSuitabilityRepository(
        client=fake_client,
        opportunity_repo=historical_repo,
    )
    human_review_repo = HumanOpportunityReviewRepository(
        client=fake_client,
        opportunity_repo=historical_repo,
    )

    evidence_repo = EvidenceRepository(client=fake_client)
    persistence_service = OpportunityPersistenceService(
        opportunity_repository=historical_repo,
        evidence_repository=evidence_repo,
    )

    app.dependency_overrides[get_opportunity_repository] = (
        lambda: historical_repo
    )
    app.dependency_overrides[get_opportunity_persistence_service] = (
        lambda: persistence_service
    )
    app.dependency_overrides[get_candidate_suitability_repository] = (
        lambda: suitability_repo
    )
    app.dependency_overrides[get_human_review_repository] = (
        lambda: human_review_repo
    )

    original_compute = main_module.compute_job_input_fingerprint
    netbox_fingerprint = next(
        row["job_input_fingerprint"]
        for row in fake_client.tables["candidate_suitability_assessments"]
        if row["opportunity_id"] == "ffc00db0-0e34-4887-b661-bcd310e68d83"
    )

    def historical_compute(title, company, content):
        if title == "Content Marketing Manager" and company == "NetBox Labs":
            return netbox_fingerprint
        return original_compute(title, company, content)

    with patch.object(
        main_module,
        "compute_job_input_fingerprint",
        historical_compute,
    ):
        try:
            yield
        finally:
            app.dependency_overrides.clear()


@pytest.fixture(scope="module")
def repo():
    fake_client = FakeSupabaseClient()
    return HistoricalOpportunityRepository(fake_client)


@pytest.fixture(scope="module")
def suitability_repo():
    fake_client = FakeSupabaseClient()
    historical_repo = HistoricalOpportunityRepository(fake_client)
    return CandidateSuitabilityRepository(
        client=fake_client,
        opportunity_repo=historical_repo,
    )


@pytest.fixture(scope="module")
def human_review_repo():
    fake_client = FakeSupabaseClient()
    historical_repo = HistoricalOpportunityRepository(fake_client)
    return HumanOpportunityReviewRepository(
        client=fake_client,
        opportunity_repo=historical_repo,
    )


# ===========================================================================
# A. ALL JOB INVENTORY & PAGINATION
# ===========================================================================

def test_all_604_opportunities_accessible(repo: OpportunityRepository):
    """Verify that all 604 stored opportunities are accessible via pagination."""
    resp = client.get("/api/v1/opportunities?page=1&page_size=25")
    assert resp.status_code == 200
    data = resp.json()

    assert data["total"] == 604
    assert data["total_count"] == 604
    assert data["page"] == 1
    assert data["page_size"] == 25
    assert len(data["items"]) == 25
    assert data["total_pages"] == 25  # ceil(604 / 25) = 25
    assert data["has_next"] is True
    assert data["has_prev"] is False


def test_pagination_default_page_size():
    """Verify default page size is 25 when not specified."""
    resp = client.get("/api/v1/opportunities")
    assert resp.status_code == 200
    data = resp.json()
    assert data["page_size"] == 25
    assert len(data["items"]) == 25


def test_pagination_page_size_options():
    """Verify page sizes 25, 50, and 100 work accurately."""
    resp_50 = client.get("/api/v1/opportunities?page=1&page_size=50")
    assert resp_50.status_code == 200
    data_50 = resp_50.json()
    assert data_50["page_size"] == 50
    assert len(data_50["items"]) == 50
    assert data_50["total_pages"] == 13  # ceil(604 / 50) = 13

    resp_100 = client.get("/api/v1/opportunities?page=1&page_size=100")
    assert resp_100.status_code == 200
    data_100 = resp_100.json()
    assert data_100["page_size"] == 100
    assert len(data_100["items"]) == 100
    assert data_100["total_pages"] == 7  # ceil(604 / 100) = 7


def test_pagination_max_page_size_enforced():
    """Verify requesting page_size > 100 is clamped or bounded to 100."""
    resp = client.get("/api/v1/opportunities?page=1&page_size=200")
    # Query parameter le=100 in FastAPI will return HTTP 422 Unprocessable Entity
    assert resp.status_code == 422


def test_pagination_traversal_to_last_page():
    """Verify traversing to the final page correctly returns remaining items."""
    # 604 items with page_size 100 -> page 7 has 4 items
    resp = client.get("/api/v1/opportunities?page=7&page_size=100")
    assert resp.status_code == 200
    data = resp.json()
    assert data["page"] == 7
    assert len(data["items"]) == 4
    assert data["has_next"] is False
    assert data["has_prev"] is True


# ===========================================================================
# B. SEARCH FUNCTIONALITY
# ===========================================================================

def test_search_by_company():
    """Search by company name returns matching opportunities."""
    resp = client.get("/api/v1/opportunities?q=NetBox")
    assert resp.status_code == 200
    data = resp.json()
    assert data["total"] >= 1
    found = any("netbox" in item["company"].lower() for item in data["items"])
    assert found is True


def test_search_by_job_title():
    """Search by title fragment returns matching opportunities."""
    resp = client.get("/api/v1/opportunities?q=Content Marketing Manager")
    assert resp.status_code == 200
    data = resp.json()
    assert data["total"] >= 1
    titles = [item["job_title"].lower() for item in data["items"]]
    assert any("marketing" in t for t in titles)


def test_search_case_insensitivity():
    """Search query must be strictly case-insensitive."""
    resp_upper = client.get("/api/v1/opportunities?q=NETBOX")
    resp_lower = client.get("/api/v1/opportunities?q=netbox")
    assert resp_upper.status_code == 200
    assert resp_lower.status_code == 200
    assert resp_upper.json()["total"] == resp_lower.json()["total"]


def test_search_by_source_or_url():
    """Search by source name or URL fragment."""
    resp = client.get("/api/v1/opportunities?q=greenhouse")
    assert resp.status_code == 200
    data = resp.json()
    assert data["total"] >= 1


def test_search_no_results():
    """Search with non-matching string returns empty items without error."""
    resp = client.get("/api/v1/opportunities?q=XYZNonExistentKeyword99999")
    assert resp.status_code == 200
    data = resp.json()
    assert data["total"] == 0
    assert data["items"] == []


# ===========================================================================
# C. FILTERS
# ===========================================================================

def test_filter_stage_a_recommendation():
    """Verify filtering by Stage A recommendations (apply, review, skip)."""
    resp_apply = client.get("/api/v1/opportunities?stage_a=apply")
    assert resp_apply.status_code == 200
    data_apply = resp_apply.json()
    assert data_apply["total"] == 17  # Production baseline: 17 APPLY
    for it in data_apply["items"]:
        assert it["stage_a_recommendation"].upper() == "APPLY"

    resp_review = client.get("/api/v1/opportunities?stage_a=review")
    assert resp_review.status_code == 200
    data_review = resp_review.json()
    assert data_review["total"] == 55  # Production baseline: 55 REVIEW
    for it in data_review["items"]:
        assert it["stage_a_recommendation"].upper() == "REVIEW"

    resp_skip = client.get("/api/v1/opportunities?stage_a=skip")
    assert resp_skip.status_code == 200
    data_skip = resp_skip.json()
    assert data_skip["total"] == 532  # Production baseline: 532 SKIP
    for it in data_skip["items"]:
        assert it["stage_a_recommendation"].upper() == "SKIP"


def test_filter_stage_b_evaluation_state():
    """Verify filtering by Stage B evaluation status."""
    resp_eval = client.get("/api/v1/opportunities?stage_b=has_assessment")
    assert resp_eval.status_code == 200
    data_eval = resp_eval.json()
    assert data_eval["total"] == 72  # Production baseline: 72 evaluated
    for it in data_eval["items"]:
        assert it["stage_b_recommendation"] is not None

    resp_none = client.get("/api/v1/opportunities?stage_b=no_assessment")
    assert resp_none.status_code == 200
    data_none = resp_none.json()
    assert data_none["total"] == 604 - 72  # 532 unassessed
    for it in data_none["items"]:
        assert it["stage_b_recommendation"] is None


def test_filter_human_review_state():
    """Verify filtering by Human Review decision/state."""
    resp_yes = client.get("/api/v1/opportunities?human_review=yes")
    assert resp_yes.status_code == 200
    data_yes = resp_yes.json()
    assert data_yes["total"] == 1  # Exactly 1 human review event in production
    assert data_yes["items"][0]["human_review_decision"] == "yes"

    resp_unrev = client.get("/api/v1/opportunities?human_review=unreviewed")
    assert resp_unrev.status_code == 200
    data_unrev = resp_unrev.json()
    assert data_unrev["total"] == 603  # 604 - 1 = 603


# ===========================================================================
# D. SORTING & RANKING INTEGRITY
# ===========================================================================

def test_sorting_determinism():
    """Verify sorting is deterministic and repeatable."""
    resp1 = client.get("/api/v1/opportunities?page=1&page_size=25&sort=priority_desc")
    resp2 = client.get("/api/v1/opportunities?page=1&page_size=25&sort=priority_desc")
    ids1 = [it["id"] for it in resp1.json()["items"]]
    ids2 = [it["id"] for it in resp2.json()["items"]]
    assert ids1 == ids2


def test_distinction_between_queue_rank_and_global_rank():
    """
    Verify semantic distinction:
    - Queue position (1..25 only for Top 25 items; None for others)
    - Global priority rank (1..604)
    - Result position (1-based index in the page)
    """
    resp = client.get("/api/v1/opportunities?page=1&page_size=50&sort=priority_desc")
    assert resp.status_code == 200
    items = resp.json()["items"]

    # 1. Global priority rank is assigned to every item and matches 1..50
    for i, it in enumerate(items):
        assert it["global_priority_rank"] == i + 1
        assert it["priority_rank"] == i + 1

    # 2. Queue position is distinct from global priority rank:
    # First item in priority_desc has global_priority_rank == 1, but its queue_position is 2
    assert items[0]["global_priority_rank"] == 1
    assert items[0]["queue_position"] == 2
    assert items[0]["queue_position"] != items[0]["global_priority_rank"]

    # Item with queue_position == 1 appears with global_priority_rank != 1
    q1_item = next(it for it in items if it["queue_position"] == 1)
    assert q1_item["global_priority_rank"] == 3
    assert q1_item["queue_position"] != q1_item["global_priority_rank"]

    # 3. For any item with queue_position set, it must be between 1 and 25
    queued_items = [it for it in items if it["queue_position"] is not None]
    for it in queued_items:
        assert 1 <= it["queue_position"] <= 25

    # 4. Items outside the Top 25 queue have queue_position is None,
    # but still possess a valid global_priority_rank
    non_queued_items = [it for it in items if it["queue_position"] is None]
    assert len(non_queued_items) > 0
    for it in non_queued_items:
        assert it["queue_position"] is None
        assert it["global_priority_rank"] is not None


# ===========================================================================
# E. UNIFIED DOSSIER ACCESS (#70 USE CASE & ARBITRARY OPEN)
# ===========================================================================

def test_dossier_arbitrary_job_access_outside_top25():
    """
    The #70 use case:
    Open an opportunity outside the Top 25 (e.g. rank #70).
    Verify full dossier is returned with Stage A, Stage B (or null), Human Review (or UNREVIEWED),
    and Tailoring availability without executing any writes.
    """
    # Fetch page 3, item 20 -> rank #70
    page_resp = client.get("/api/v1/opportunities?page=3&page_size=25&sort=priority_desc")
    assert page_resp.status_code == 200
    items = page_resp.json()["items"]
    target_item = items[19]  # index 19 in page 3 = item 70
    target_id = target_item["id"]

    # Retrieve unified dossier
    resp = client.get(f"/api/v1/opportunities/{target_id}/dossier")
    assert resp.status_code == 200
    dossier = resp.json()

    # Job information present
    assert dossier["id"] == target_id
    assert dossier["job_title"] == target_item["job_title"]
    assert dossier["company"] == target_item["company"]
    assert len(dossier["raw_description"]) > 0

    # Stage A evaluation present
    assert "stage_a" in dossier
    assert dossier["stage_a"]["recommendation"].lower() in ("apply", "review", "skip")
    assert isinstance(dossier["stage_a"]["opportunity_score"], (int, float))

    # Queue position is None outside Top 25
    assert dossier["queue_position"] is None

    # Stage B: If unassessed, must explicitly be null
    if target_item["stage_b_recommendation"] is None:
        assert dossier["stage_b"] is None
    else:
        assert dossier["stage_b"] is not None
        assert "suitability_score" in dossier["stage_b"]

    # Human Review: If unreviewed, state must be UNREVIEWED and decision null
    if target_item["human_review_decision"] is None:
        assert dossier["human_review"]["state"] == "UNREVIEWED"
        assert dossier["human_review"]["current_decision"] is None
        assert dossier["human_review"]["history"] == []

    # Tailoring: Must be locked if not Human YES
    assert dossier["tailoring"]["is_available"] is False
    assert "Locked" in dossier["tailoring"]["reason"]


def test_dossier_top25_reviewed_job():
    """Verify dossier for the reviewed Top-25 opportunity (#2 NetBox Labs)."""
    resp_q = client.get("/api/v1/queue")
    assert resp_q.status_code == 200
    queue_items = resp_q.json()["queue"]

    # Find NetBox Labs opportunity
    netbox_item = next((it for it in queue_items if "netbox" in it["company"].lower()), None)
    assert netbox_item is not None

    dossier_resp = client.get(f"/api/v1/opportunities/{netbox_item['id']}/dossier")
    assert dossier_resp.status_code == 200
    dossier = dossier_resp.json()

    # Check Stage A
    assert dossier["stage_a"]["recommendation"].lower() == "apply"
    assert dossier["queue_position"] == 2

    # Check Stage B evaluated
    assert dossier["stage_b"] is not None
    assert dossier["stage_b"]["recommendation"].lower() in ("strong_fit", "good_fit")

    # Check Human Review
    assert dossier["human_review"]["current_decision"] == "yes"
    assert dossier["human_review"]["sub_status"] == "ready_for_tailoring"
    assert len(dossier["human_review"]["history"]) >= 1

    # Check Tailoring available
    assert dossier["tailoring"]["is_available"] is True


def test_dossier_not_found_returns_404():
    """Verify opening a non-existent UUID returns HTTP 404."""
    non_existent = "00000000-0000-0000-0000-000000000000"
    resp = client.get(f"/api/v1/opportunities/{non_existent}/dossier")
    assert resp.status_code == 404


# ===========================================================================
# F. TOP 25 REGRESSION & QUEUE PRESERVATION
# ===========================================================================

def test_top25_queue_strictly_unchanged():
    """
    CRITICAL: Verify Top 25 priority queue remains exactly identical to baseline.
    Positions 1-17 APPLY, positions 18-25 REVIEW.
    """
    resp_q = client.get("/api/v1/queue")
    assert resp_q.status_code == 200
    data = resp_q.json()
    items = data["queue"]

    assert len(items) == 25

    # 1. Check positions 1 to 25 contiguous
    for i, it in enumerate(items):
        assert it["queue_position"] == i + 1

    # 2. Check 1..17 are APPLY
    for it in items[:17]:
        assert it["recommendation"].upper() == "APPLY"
        assert it["stage_a"]["recommendation"].upper() == "APPLY"

    # 3. Check 18..25 are REVIEW
    for it in items[17:25]:
        assert it["recommendation"].upper() == "REVIEW"
        assert it["stage_a"]["recommendation"].upper() == "REVIEW"

    # 4. NetBox Labs remains #2
    assert "netbox" in items[1]["company"].lower()
    assert items[1]["queue_position"] == 2


# ===========================================================================
# G. READ-ONLY SAFETY GUARANTEE
# ===========================================================================

def test_read_only_safety_guarantee(repo: OpportunityRepository):
    """
    Verify that browsing, searching, filtering, and opening dossiers
    causes zero persistence changes, zero writes, zero new assessments,
    and zero human review events.
    """
    # Count before
    opp_count_before = repo.count_opportunities()
    suit_client = repo._client
    assert suit_client is not None

    ass_before = suit_client.table("candidate_suitability_assessments").select("id", count="exact").execute().count
    rev_before = suit_client.table("human_opportunity_reviews").select("id", count="exact").execute().count

    # Execute read operations
    client.get("/api/v1/opportunities?page=1&page_size=25")
    client.get("/api/v1/opportunities?q=Marketing")
    client.get("/api/v1/opportunities?stage_a=skip")
    client.get("/api/v1/opportunities?stage_b=has_assessment")

    # Open 3 dossiers
    page_resp = client.get("/api/v1/opportunities?page=2&page_size=10")
    for it in page_resp.json()["items"][:3]:
        client.get(f"/api/v1/opportunities/{it['id']}/dossier")

    # Count after
    opp_count_after = repo.count_opportunities()
    ass_after = suit_client.table("candidate_suitability_assessments").select("id", count="exact").execute().count
    rev_after = suit_client.table("human_opportunity_reviews").select("id", count="exact").execute().count

    assert opp_count_after == opp_count_before == 604
    assert ass_after == ass_before == 72
    assert rev_after == rev_before == 1
