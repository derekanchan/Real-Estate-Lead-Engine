r"""Helper CLI script to ingest, score, and verify sample US and India real-estate leads.

Usage:
    .\.venv\Scripts\python.exe scripts\ingest_and_score_sample_leads.py --base-url http://127.0.0.1:8000
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from typing import Any
from uuid import UUID

import httpx

from app.domain.application_scope import ApplicationScope
from app.domain.opportunity import Opportunity, PipelineStatus
from app.repositories.evidence_repository import EvidenceRepository
from app.repositories.opportunity_repository import OpportunityRepository
from app.services.application_scope_evaluator import DeterministicApplicationScopeEvaluator
from app.services.opportunity_recommendation import OpportunityRecommendationService
from app.services.opportunity_scoring import OpportunityScoringService

SAMPLE_LEADS: list[dict[str, str]] = [
    {
        "market": "india",
        "search_location": "Mumbai",
        "source": "manual",
        "source_url": "https://example.com/listings/india-cre-mumbai-thane-sample",
        "raw_content": (
            "Commercial Real Estate Broker — Mumbai / Thane Corridor. "
            "Seeking a seasoned property advisor to source off-market residential "
            "and mixed-use development plots in Mira Road East, Ghodbunder Road, and Thane West. "
            "Requirements: 5+ years of MahaRERA compliance experience, direct developer "
            "relationships, deal structuring from LOI to registration, and proficiency in "
            "CRM pipeline tracking. Compensation: retainer plus 2% brokerage on closed transactions."
        ),
    },
    {
        "market": "us",
        "search_location": "Austin",
        "source": "manual",
        "source_url": "https://example.com/listings/us-cre-austin-dallas-sample",
        "raw_content": (
            "Commercial Real Estate Broker — Austin / Dallas Corridor. "
            "Seeking a seasoned property advisor to source off-market multifamily "
            "and mixed-use development plots in Downtown Austin and Dallas-Fort Worth. "
            "Requirements: 5+ years of building permit and zoning experience, direct developer "
            "relationships, deal structuring from LOI to escrow, and CRM pipeline tracking. "
            "Compensation: retainer plus 3% commission on closed transactions."
        ),
    },
]


def ingest_score_and_verify(base_url: str, timeout: float = 90.0) -> dict[str, Any]:
    """Ingest sample India and US leads via POST /jobs/extract-evidence, score them, and verify GET /api/v1/opportunities."""
    client = httpx.Client(base_url=base_url.rstrip("/"), timeout=timeout, http2=False)
    ev_repo = EvidenceRepository()
    opp_repo = OpportunityRepository()
    scope = ApplicationScope.real_estate()
    evaluator = DeterministicApplicationScopeEvaluator()
    scorer = OpportunityScoringService()
    recommender = OpportunityRecommendationService()

    processed: list[dict[str, Any]] = []
    try:
        for lead in SAMPLE_LEADS:
            post_res = client.post(
                "/jobs/extract-evidence",
                json={
                    "source": lead["source"],
                    "raw_content": lead["raw_content"],
                    "source_url": lead["source_url"],
                },
            )
            post_res.raise_for_status()
            payload = post_res.json()
            doc_id = UUID(payload["document"]["id"])

            evidence = ev_repo.get_by_document_id(doc_id)
            eval_res = evaluator.evaluate(scope, evidence)
            score_res = scorer.score(scope=scope, deterministic_result=eval_res, evidence=evidence)
            rec_res = recommender.recommend(
                scope=scope,
                deterministic_result=eval_res,
                score_result=score_res,
                evidence=evidence,
            )

            existing = opp_repo.get_by_source_document_id(doc_id)
            if existing:
                saved = opp_repo.update_evaluation_fields(
                    opportunity_id=existing[0].id,
                    recommendation=rec_res.recommendation,
                    opportunity_score=score_res.overall_score,
                    priority=score_res.priority,
                    recommendation_confidence=rec_res.confidence,
                    evaluated_at=datetime.now(timezone.utc),
                )
            else:
                saved = opp_repo.save(
                    Opportunity(
                        source_document_id=doc_id,
                        status=PipelineStatus.EVALUATED,
                        recommendation=rec_res.recommendation,
                        opportunity_score=score_res.overall_score,
                        priority=score_res.priority,
                        recommendation_confidence=rec_res.confidence,
                    )
                )

            query_res = client.get(
                "/api/v1/opportunities",
                params={"q": lead["search_location"], "page": 1, "page_size": 25, "sort": "priority_desc"},
            )
            query_res.raise_for_status()
            q_json = query_res.json()
            matched_ids = [item["source_document_id"] for item in q_json.get("items", [])]
            if str(doc_id) not in matched_ids:
                raise RuntimeError(
                    f"Expected document {doc_id} in GET /api/v1/opportunities?q={lead['search_location']}, got {matched_ids}"
                )

            processed.append(
                {
                    "market": lead["market"],
                    "search_location": lead["search_location"],
                    "document_id": str(doc_id),
                    "opportunity_id": str(saved.id),
                    "evidence_count": len(evidence),
                    "score": score_res.overall_score,
                    "priority": score_res.priority.value,
                    "recommendation": rec_res.recommendation.value,
                    "filtered_total": q_json["total"],
                }
            )

        all_res = client.get(
            "/api/v1/opportunities",
            params={"page": 1, "page_size": 25, "sort": "priority_desc"},
        )
        all_res.raise_for_status()
        all_json = all_res.json()

        return {
            "processed": processed,
            "all_opportunities_total": all_json["total"],
            "all_opportunities_items": [
                {
                    "id": item["id"],
                    "source_document_id": item["source_document_id"],
                    "job_title": item["job_title"],
                    "location": item["location"],
                    "stage_a_score": item["stage_a_score"],
                    "stage_a_priority": item["stage_a_priority"],
                    "recommendation": item["recommendation"],
                }
                for item in all_json.get("items", [])
            ],
        }
    finally:
        client.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Ingest, score, and verify US + India real-estate sample leads.")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000", help="FastAPI base URL")
    args = parser.parse_args()
    result = ingest_score_and_verify(args.base_url)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
