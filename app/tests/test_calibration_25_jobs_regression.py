from __future__ import annotations

import json
import os
import pytest
from pathlib import Path

from app.domain.candidate_suitability import (
    CandidateSuitabilityAssessment,
    SuitabilityRecommendation,
)
from app.services.candidate_suitability_evaluator import CandidateSuitabilityEvaluator


# Authoritative human calibration data for the 25 live opportunities
CALIBRATION_JUDGMENTS: dict[int, str] = {
    1: "NO",       # WebFX Jr Digital Media PR Specialist
    2: "YES",      # NetBox Labs Content Marketing Manager
    3: "YES",      # Remote GTM Product Manager - Marketing Operations
    4: "MAYBE",    # Apaleo GTM Operations Specialist
    5: "YES",      # Cordance Marketing Operations Manager
    6: "YES",      # Canonical Content Marketing Manager
    7: "MAYBE",    # DuckDuckGo Senior Growth Marketing Manager (Subscriptions)
    8: "YES",      # Tremendous Senior Product Manager - Growth
    9: "YES",      # Chili Piper Events Marketing Manager
    10: "MAYBE",   # Monks Performance Media Analyst
    11: "MAYBE",   # 6sense Principal Technical Product Marketing Manager
    12: "YES",     # WebFX Jr Digital Marketing Specialist - Strategy Track
    13: "YES",     # WebFX Digital Marketing Specialist - Account Manager
    14: "YES",     # WebFX Digital Marketing Specialist - Account Manager
    15: "YES",     # WebFX Digital Marketing Specialist - Account Manager
    16: "MAYBE",   # WebFX Jr Digital Marketing Specialist
    17: "MAYBE",   # WebFX Jr Digital Marketing Coordinator
    18: "YES",     # Dedale Intelligence Content & Growth Marketing Specialist
    19: "YES",     # Better Proposals Junior SEO Specialist
    20: "YES",     # Coalition Technologies Freelance Copywriter
    21: "MAYBE",   # Uttr Senior Performance Marketing Manager Part Time
    22: "YES",     # Forager Growth Lead
    23: "YES",     # OnTheGoSystems Head Of Marketing
    24: "MAYBE",   # NetBox Labs Senior Demand Generation Manager
    25: "MAYBE",   # 6sense Partner Marketing Manager
}


@pytest.fixture(scope="module")
def top25_data() -> list[dict]:
    # Look for live_top25_final_cleaned.json in scratch directory
    search_paths = [
        Path(r"C:\Users\Admin\.gemini\antigravity-ide\brain\d05cf54c-93d3-4c1c-98a4-c1213f99bc25\scratch\live_top25_final_cleaned.json"),
        Path("scratch/live_top25_final_cleaned.json"),
    ]
    for p in search_paths:
        if p.exists():
            with open(p, "r", encoding="utf-8") as f:
                return json.load(f)
    pytest.skip("Calibration fixture live_top25_final_cleaned.json not found in scratch directory.")


class TestCalibration25JobsRegression:
    """
    Regression test suite verifying that Stage B Candidate Suitability Engine produces
    behavior directionally consistent with Derek's 25 manual calibration judgments.
    """

    def test_25_jobs_calibration_consistency(self, top25_data):
        evaluator = CandidateSuitabilityEvaluator()
        results: list[dict] = []

        for job in top25_data:
            pos = job.get("queue_position")
            human_judgment = CALIBRATION_JUDGMENTS.get(pos, "UNKNOWN")

            # Mock evidence from extracted job fields
            evidence_items: list[dict] = []
            for s in job.get("extracted_skills", []):
                evidence_items.append({"category": "skill", "content": s})
            for t in job.get("extracted_technologies", []):
                evidence_items.append({"category": "technology", "content": t})
            for r in job.get("requirements", []):
                evidence_items.append({"category": "requirement", "content": r})
            for c in job.get("caveats", []):
                evidence_items.append({"category": "caveat", "content": c})

            assessment: CandidateSuitabilityAssessment = evaluator.evaluate(
                opportunity=job,
                raw_document=job,
                evidence_items=evidence_items,
            )

            results.append({
                "pos": pos,
                "company": job.get("company"),
                "title": job.get("title"),
                "human": human_judgment,
                "stage_a_score": job.get("opportunity_score"),
                "stage_a_rec": job.get("recommendation"),
                "stage_b_score": assessment.suitability_score,
                "stage_b_rec": assessment.recommendation.value,
                "badges": list(assessment.badges),
                "summary": assessment.summary,
            })

        assert len(results) == 25

        # 1. Verify that the 1 NO job (#1 WebFX Jr Digital Media PR Specialist) is DISQUALIFIED
        no_job = next(r for r in results if r["pos"] == 1)
        assert no_job["stage_b_rec"] == "disqualified"
        assert any("Digital PR" in b for b in no_job["badges"])

        # 2. Verify that Apaleo (#4) is routed to REVIEW with tool gap and engagement check
        apaleo = next(r for r in results if r["pos"] == 4)
        assert apaleo["stage_b_rec"] == "review"
        assert any("TOOL_GAP" in b for b in apaleo["badges"])

        # 3. Verify that WebFX credential gate roles (#16, #17) receive CREDENTIAL_GATE
        webfx_16 = next(r for r in results if r["pos"] == 16)
        webfx_17 = next(r for r in results if r["pos"] == 17)
        assert any("CREDENTIAL_GATE" in b for b in webfx_16["badges"])
        assert any("CREDENTIAL_GATE" in b for b in webfx_17["badges"])
        assert webfx_16["stage_b_rec"] == "review"
        assert webfx_17["stage_b_rec"] == "review"

        # 4. Verify that Forager Growth Lead (#22) receives strong fit on suitability
        forager = next(r for r in results if r["pos"] == 22)
        assert forager["stage_b_rec"] in ("strong_fit", "good_fit")
        assert forager["stage_b_score"] >= 90.0

        # 5. Verify that OnTheGoSystems Head of Marketing (#23) receives strong fit
        otgs = next(r for r in results if r["pos"] == 23)
        assert otgs["stage_b_rec"] in ("strong_fit", "good_fit")
        assert otgs["stage_b_score"] >= 90.0

        # 6. Verify 6sense Principal PMM (#11) receives SENIORITY_STRETCH
        six_sense = next(r for r in results if r["pos"] == 11)
        assert any("SENIORITY_STRETCH" in b for b in six_sense["badges"])
        assert six_sense["stage_b_rec"] == "review"
