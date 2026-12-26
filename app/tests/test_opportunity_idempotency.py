from datetime import datetime, timezone
from uuid import uuid4

import pytest

from app.domain.application_scope import (
    ApplicationScope,
    CompensationConstraint,
    LocationType,
    PriorityStrategy,
    WorkArrangement,
)
from app.domain.evidence import Evidence, EvidenceCategory
from app.domain.opportunity_identity import (
    DeduplicationStatus,
    OpportunityIdentity,
)
from app.domain.opportunity_intake import (
    IntakeStatus,
    SourceOpportunityPayload,
)
from app.domain.opportunity_recommendation import Recommendation
from app.domain.opportunity_score import PriorityTier
from app.domain.raw_document import SourceType
from app.services.application_scope_evaluator import (
    DeterministicApplicationScopeEvaluator,
    EvaluationStatus,
)
from app.services.job_evidence_extractor import JobEvidenceExtractor
from app.services.opportunity_deduplication import OpportunityDeduplicationService
from app.services.opportunity_intake_normalizer import OpportunityIntakeNormalizer
from app.services.opportunity_pipeline import (
    EvaluatedOpportunity,
    OpportunityPipelineService,
)
from app.services.opportunity_recommendation import OpportunityRecommendationService
from app.services.opportunity_scoring import OpportunityScoringService


def test_repeated_ingestion_idempotency():
    dedup_service = OpportunityDeduplicationService()
    normalizer = OpportunityIntakeNormalizer()

    payload = SourceOpportunityPayload(
        source_type=SourceType.COMPANY_WEBSITE,
        source_name="greenhouse_openai",
        raw_payload=(
            "Job Title: Senior AI Infrastructure Engineer\n"
            "Company: OpenAI\n"
            "Location: Remote\n"
            "Build large-scale AI distributed infrastructure in Python."
        ),
        source_url="https://openai.com/careers/999",
        external_id="gh-999",
        source_metadata=(("title", "Senior AI Infrastructure Engineer"), ("company", "OpenAI")),
    )

    intake_res = normalizer.normalize(payload)
    assert intake_res.status == IntakeStatus.SUCCESS
    normalized = intake_res.normalized_opportunity

    existing_identities: list[OpportunityIdentity] = []

    # 1st Ingestion -> NEW (generates canonical UUID)
    decision1 = dedup_service.evaluate(normalized, existing_identities)
    assert decision1.status == DeduplicationStatus.NEW
    canonical_id_1 = decision1.canonical_opportunity_id

    # Store identity
    identity_1 = dedup_service.build_identity(normalized, canonical_opportunity_id=canonical_id_1)
    existing_identities.append(identity_1)

    # 2nd Ingestion -> DUPLICATE (returns exact same canonical UUID)
    decision2 = dedup_service.evaluate(normalized, existing_identities)
    assert decision2.status == DeduplicationStatus.DUPLICATE
    assert decision2.canonical_opportunity_id == canonical_id_1

    # 3rd Ingestion -> DUPLICATE (returns exact same canonical UUID)
    decision3 = dedup_service.evaluate(normalized, existing_identities)
    assert decision3.status == DeduplicationStatus.DUPLICATE
    assert decision3.canonical_opportunity_id == canonical_id_1


def test_idempotent_deduplication_pipeline_integration():
    dedup_service = OpportunityDeduplicationService()
    normalizer = OpportunityIntakeNormalizer()
    extractor = JobEvidenceExtractor()
    evaluator = DeterministicApplicationScopeEvaluator()
    scoring_service = OpportunityScoringService()
    rec_service = OpportunityRecommendationService()
    pipeline_service = OpportunityPipelineService()

    scope = ApplicationScope(
        accepted_arrangements=frozenset({WorkArrangement.CONTRACT, WorkArrangement.PERMANENT}),
        accepted_locations=frozenset({LocationType.REMOTE}),
        daily_opportunity_target=5,
    )

    # Create 2 records: one is unique (Doc A), one is duplicate of an already evaluated opp (Doc B duplicate of Doc A)
    payload_a = SourceOpportunityPayload(
        source_type=SourceType.LINKEDIN,
        source_name="linkedin_feed",
        raw_payload="Job Title: Staff Python Engineer\nCompany: TechCo\nLocation: Remote\nPython, FastAPI",
        source_url="https://linkedin.com/jobs/111",
        external_id="li-111",
        source_metadata=(("title", "Staff Python Engineer"), ("company", "TechCo")),
    )

    res_a = normalizer.normalize(payload_a)
    norm_a = res_a.normalized_opportunity

    existing_identities: list[OpportunityIdentity] = []

    # Process A -> NEW
    decision_a = dedup_service.evaluate(norm_a, existing_identities)
    assert decision_a.status == DeduplicationStatus.NEW
    id_a = dedup_service.build_identity(norm_a, canonical_opportunity_id=decision_a.canonical_opportunity_id)
    existing_identities.append(id_a)

    raw_doc_a = norm_a.to_raw_document()
    evidence_a = extractor.extract(raw_doc_a)
    eval_a = evaluator.evaluate(scope, evidence_a)
    score_a = scoring_service.score(scope=scope, deterministic_result=eval_a, evidence=evidence_a)
    rec_a = rec_service.recommend(scope=scope, deterministic_result=eval_a, score_result=score_a, evidence=evidence_a)

    opp_a = EvaluatedOpportunity(
        document_id=raw_doc_a.id,
        score_result=score_a,
        recommendation_result=rec_a,
        work_arrangement=WorkArrangement.PERMANENT,
    )

    # Process B (duplicate of A from same feed)
    decision_b = dedup_service.evaluate(norm_a, existing_identities)
    assert decision_b.status == DeduplicationStatus.DUPLICATE
    assert decision_b.canonical_opportunity_id == decision_a.canonical_opportunity_id

    # Pipeline selects unique opportunity
    queue = pipeline_service.select_daily_queue(scope, [opp_a])
    assert len(queue.selected_opportunities) == 1
    assert queue.selected_opportunities[0].document_id == raw_doc_a.id
