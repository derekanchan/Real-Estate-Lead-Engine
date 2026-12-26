from __future__ import annotations

import json
from pathlib import Path

from app.repositories.opportunity_repository import OpportunityRepository


FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures"


def load_fixture(name: str) -> list[dict]:
    return json.loads(
        (FIXTURE_DIR / name).read_text(encoding="utf-8")
    )


class FakeResponse:
    def __init__(self, data=None, count=None):
        self.data = data or []
        self.count = count


class FakeQuery:
    def __init__(self, client, table: str):
        self.client = client
        self.table = table
        self._rows = list(client.tables.get(table, []))
        self._count_requested = False

    def select(self, *_args, count=None, **_kwargs):
        if count == "exact":
            self._count_requested = True
        return self

    def eq(self, column, value):
        self._rows = [
            r for r in self._rows
            if str(r.get(column)) == str(value)
        ]
        return self

    def ilike(self, column, value):
        needle = str(value).strip("%").lower()
        self._rows = [
            r for r in self._rows
            if needle in str(r.get(column) or "").lower()
        ]
        return self

    def in_(self, column, values):
        values = {str(v) for v in values}
        self._rows = [
            r for r in self._rows
            if str(r.get(column)) in values
        ]
        return self

    def or_(self, expression):
        matched = []
        for row in self._rows:
            for part in expression.split(","):
                column, pattern = part.split(".ilike.", 1)
                needle = pattern.strip("%").lower()
                if needle in str(row.get(column) or "").lower():
                    matched.append(row)
                    break
        self._rows = matched
        return self

    @property
    def not_(self):
        return FakeNot(self)

    def is_(self, column, value):
        if value == "null":
            self._rows = [
                r for r in self._rows
                if r.get(column) is None
            ]
        return self

    def order(self, column, desc=False, nullsfirst=None, **_kwargs):
        if nullsfirst is False:
            self._rows.sort(
                key=lambda r: (r.get(column) is None, r.get(column))
            )
        else:
            self._rows.sort(
                key=lambda r: (
                    r.get(column) is not None,
                    r.get(column),
                )
            )
        if desc:
            self._rows.reverse()
        return self

    def limit(self, value):
        self._rows = self._rows[:value]
        return self

    def range(self, start, end):
        self._rows = self._rows[start:end + 1]
        return self

    def execute(self):
        count = len(self._rows) if self._count_requested else None
        return FakeResponse(self._rows, count=count)


class FakeNot:
    def __init__(self, query):
        self.query = query

    def in_(self, column, values):
        values = {str(v) for v in values}
        self.query._rows = [
            r for r in self.query._rows
            if str(r.get(column)) not in values
        ]
        return self.query

    def is_(self, column, value):
        if value == "null":
            self.query._rows = [
                r for r in self.query._rows
                if r.get(column) is not None
            ]
        return self.query


class FakeSupabaseClient:
    def __init__(self):
        opportunities = load_fixture(
            "historical_604_opportunities.json"
        )
        assessments = load_fixture(
            "historical_72_candidate_suitability_assessments.json"
        )
        reviews = load_fixture(
            "historical_human_opportunity_reviews.json"
        )
        metadata = load_fixture(
            "historical_604_opportunity_metadata.json"
        )
        evaluated_at_by_id = {
            str(row["opportunity_id"]): row["evaluated_at"]
            for row in metadata
        }
        assert len(evaluated_at_by_id) == len(opportunities) == 604
        opportunities = [
            {
                **item,
                "evaluated_at": evaluated_at_by_id[item["opportunity_id"]],
            }
            for item in opportunities
        ]

        raw_documents = [
            {
                "id": item["source_document_id"],
                "source_url": item.get("source_url") or "",
                "source": item.get("source") or "",
                "raw_content": (
                    f"Company: {item.get('company') or ''}\n"
                    f"Job Title: {item.get('title') or ''}\n"
                    f"Source: {item.get('source') or ''}\n"
                ),
                "raw_description": "",
            }
            for item in opportunities
        ]

        evidence = []
        for item in opportunities:
            evidence.extend(
                [
                    {
                        "source_document_id": item["source_document_id"],
                        "category": "company",
                        "value": item.get("company") or "",
                    },
                    {
                        "source_document_id": item["source_document_id"],
                        "category": "job_title",
                        "value": item.get("title") or "",
                    },
                ]
            )

        self.tables = {
            "opportunities": [
                self._opportunity_row(item)
                for item in opportunities
            ],
            "raw_documents": raw_documents,
            "evidence": evidence,
            "candidate_suitability_assessments": assessments,
            "human_opportunity_reviews": reviews,
        }

    @staticmethod
    def _opportunity_row(item: dict) -> dict:
        return {
            "id": item["opportunity_id"],
            "source_document_id": item["source_document_id"],
            "status": item["stage_a_status"],
            "recommendation": item["stage_a_recommendation"],
            "opportunity_score": item["stage_a_score"],
            "priority": item["stage_a_priority"],
            "recommendation_confidence": 1.0,
            "evaluated_at": item["evaluated_at"],
            "selected_at": None,
            "queue_position": item["stage_a_queue_position"],
            "created_at": "2026-01-01T00:00:00+00:00",
            "updated_at": "2026-01-01T00:00:00+00:00",
        }

    def table(self, name):
        return FakeQuery(self, name)


class HistoricalOpportunityRepository(OpportunityRepository):
    def __init__(self, client):
        self._client = client

    def list_all(
        self,
        offset=0,
        limit=50,
        *,
        stage_a=None,
        source_doc_ids=None,
        include_opp_ids=None,
        exclude_opp_ids=None,
        sort=None,
    ):
        rows = list(self._client.tables["opportunities"])

        if stage_a:
            rows = [
                r for r in rows
                if r["recommendation"] == stage_a.lower()
            ]

        if source_doc_ids:
            ids = {str(x) for x in source_doc_ids}
            rows = [
                r for r in rows
                if str(r["source_document_id"]) in ids
            ]

        if include_opp_ids:
            ids = {str(x) for x in include_opp_ids}
            rows = [
                r for r in rows
                if str(r["id"]) in ids
            ]

        if exclude_opp_ids:
            ids = {str(x) for x in exclude_opp_ids}
            rows = [
                r for r in rows
                if str(r["id"]) not in ids
            ]

        if sort == "score_desc":
            rows.sort(
                key=lambda r: (-r["opportunity_score"], r["id"])
            )
        elif sort == "newest":
            rows.sort(
                key=lambda r: (r["evaluated_at"], r["id"]),
                reverse=True,
            )
        elif sort == "oldest":
            rows.sort(
                key=lambda r: (r["evaluated_at"], r["id"])
            )
        elif sort == "queue_first":
            rows.sort(
                key=lambda r: (
                    r["queue_position"] is None,
                    r["queue_position"] or 0,
                    -r["opportunity_score"],
                    r["id"],
                )
            )
        else:
            rows.sort(key=lambda r: r["id"])
            rows.sort(key=lambda r: r["evaluated_at"], reverse=True)
            rows.sort(key=lambda r: r["opportunity_score"], reverse=True)

        total = len(rows)
        rows = rows[offset:offset + limit]

        return (
            [self._row_to_entity(row) for row in rows],
            total,
        )

    def get_by_id(self, id):
        value = str(id)
        for row in self._client.tables["opportunities"]:
            if str(row["id"]) == value:
                return self._row_to_entity(row)
        return None

    def count_opportunities(self):
        return len(self._client.tables["opportunities"])

    def get_daily_opportunities(self, status=None):
        rows = [
            row
            for row in self._client.tables["opportunities"]
            if row["queue_position"] is not None
        ]
        if status is not None:
            status_value = getattr(status, "value", status)
            rows = [
                row
                for row in rows
                if row["status"] == status_value
            ]
        rows.sort(key=lambda row: row["queue_position"])
        return [self._row_to_entity(row) for row in rows]
