#!/usr/bin/env python3
"""
Dedicated Historical RawDocument Deduplication Utility (Dry-Run Only).
Stage 14E.20 - Strictly non-destructive audit and planning tool.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from dotenv import load_dotenv

project_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(project_root))
load_dotenv(project_root / ".env")

from app.core.database import get_supabase_client
from app.services.historical_deduplication_planner import HistoricalDeduplicationPlanner


def main() -> None:
    parser = argparse.ArgumentParser(description="Historical RawDocument Deduplication Planning Tool")
    parser.add_argument("--dry-run", action="store_true", default=True, help="Execute in dry-run mode (Default: True)")
    parser.add_argument("--report", action="store_true", default=False, help="Print detailed duplicate group report")
    parser.add_argument("--destructive", action="store_true", default=False, help="Execute destructive deletions (BLOCKED in Stage 14E.20)")
    args = parser.parse_args()

    if args.destructive:
        print("ERROR: PRODUCTION DESTRUCTIVE MODE NOT ENABLED IN STAGE 14E.20.", file=sys.stderr)
        print("This tool is strictly dry-run only. Deletions are forbidden.", file=sys.stderr)
        sys.exit(1)

    print("=================================================================")
    print("HISTORICAL RAWDOCUMENT DEDUPLICATION AUDIT & PLANNING UTILITY")
    print("Mode: DRY-RUN (Zero database writes / Zero deletions)")
    print("=================================================================")

    client = get_supabase_client()
    raw_res = client.table("raw_documents").select("id, source, source_url, collected_at").execute()
    raw_docs = raw_res.data or []

    evi_res = client.table("evidence").select("id, source_document_id").execute()
    evidence_facts = evi_res.data or []

    opp_res = client.table("opportunities").select("id, source_document_id").execute()
    opportunities = opp_res.data or []

    planner = HistoricalDeduplicationPlanner()
    report = planner.plan_deduplication(
        raw_documents=raw_docs,
        evidence_records=evidence_facts,
        opportunity_records=opportunities,
    )

    print(f"\nTotal Raw Documents Evaluated:      {report.total_raw_documents}")
    print(f"Distinct Logical Identities Found:  {report.distinct_logical_identities}")
    print(f"Duplicate Groups Identified:        {report.duplicate_groups_count}")
    print(f"Excess Duplicate Rows to Remove:    {report.excess_duplicate_rows_count}")
    print(f"Evidence Rows Cascaded/Affected:    {report.evidence_rows_affected}")
    print(f"Opportunity Rows Cascaded/Affected: {report.opportunity_rows_affected}")
    print(f"Canonical Documents Remaining:      {report.distinct_logical_identities}")

    if args.report:
        print("\n--- DUPLICATE GROUP BREAKDOWN (Sample Top 5) ---")
        for i, group in enumerate(report.groups[:5], 1):
            print(f"Group #{i}: Source='{group.source}', Canonical ID='{group.canonical_document_id}', Duplicates={group.duplicate_count}, Evidence={group.evidence_count_total}, Opps={group.opportunity_count_total}")
            print(f"  URL: {group.normalized_url[:80]}...")

    print("\n=================================================================")
    print("AUDIT COMPLETE — 0 Database Writes / 0 Mutations Executed.")
    print("=================================================================")


if __name__ == "__main__":
    main()
