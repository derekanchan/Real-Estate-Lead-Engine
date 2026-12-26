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
from app.domain.opportunity_intake import (
    IntakeStatus,
    SourceOpportunityPayload,
)
from app.domain.opportunity_recommendation import Recommendation
from app.domain.opportunity_score import PriorityTier
from app.domain.raw_document import SourceType
from app.services.adaptive_opportunity_prioritizer import AdaptiveOpportunityPrioritizer
from app.services.application_scope_evaluator import (
    DeterministicApplicationScopeEvaluator,
    EvaluationStatus,
)
from app.services.job_evidence_extractor import JobEvidenceExtractor
from app.services.opportunity_intake_normalizer import OpportunityIntakeNormalizer
from app.services.opportunity_pipeline import (
    EvaluatedOpportunity,
    OpportunityPipelineService,
)
from app.services.opportunity_recommendation import OpportunityRecommendationService
from app.services.opportunity_scoring import OpportunityScoringService


def test_full_source_intake_to_pipeline_queue():
    # 1. External Source Adapter produces SourceOpportunityPayload
    payload = SourceOpportunityPayload(
        source_type=SourceType.COMPANY_WEBSITE,
        source_name="greenhouse_openai",
        raw_payload=(
            "Job Title: Senior Python Engineer\n"
            "Company: OpenAI\n"
            "Location: Remote\n"
            "We are looking for a Python Developer experienced with FastAPI, Docker, and Supabase. "
            "This is a remote contract position offering $120/hr."
        ),
        source_url="https://openai.com/careers/123",
        external_id="gh-12345",
        source_metadata=(
            ("title", "Senior Python Engineer"),
            ("company", "OpenAI"),
            ("employment_type", "contract"),
        ),
    )

    # 2. Intake Normalizer sanitizes and builds NormalizedOpportunity + RawDocument
    normalizer = OpportunityIntakeNormalizer()
    intake_result = normalizer.normalize(payload)

    assert intake_result.status == IntakeStatus.SUCCESS
    assert intake_result.normalized_opportunity is not None
    assert intake_result.raw_document is not None

    raw_doc = intake_result.raw_document
    provenance = intake_result.normalized_opportunity.provenance
    assert provenance.source_name == "greenhouse_openai"
    assert provenance.external_id == "gh-12345"
    assert len(provenance.content_hash) == 64

    # 3. Evidence Extraction on RawDocument
    extractor = JobEvidenceExtractor()
    extracted_evidence = extractor.extract(raw_doc)

    # Add specific domain facts
    ev_contract = Evidence(
        source_document_id=raw_doc.id,
        category=EvidenceCategory.EMPLOYMENT_TYPE,
        value="Contract",
        supporting_text="remote contract position",
    )
    ev_salary = Evidence(
        source_document_id=raw_doc.id,
        category=EvidenceCategory.SALARY,
        value="120/hr",
        supporting_text="$120/hr",
    )
    all_evidence = extracted_evidence + [ev_contract, ev_salary]
    assert len(all_evidence) >= 3

    # 4. ApplicationScope Evaluation
    scope = ApplicationScope(
        accepted_arrangements=frozenset({WorkArrangement.CONTRACT, WorkArrangement.PERMANENT}),
        accepted_locations=frozenset({LocationType.REMOTE}),
        compensation=CompensationConstraint(min_hourly_rate=80.0),
        daily_opportunity_target=5,
        priority_strategy=PriorityStrategy.BALANCED,
    )

    evaluator = DeterministicApplicationScopeEvaluator()
    eval_result = evaluator.evaluate(scope, all_evidence)
    assert eval_result.status == EvaluationStatus.ELIGIBLE

    # 5. Fit Scoring
    scoring_service = OpportunityScoringService()
    score_result = scoring_service.score(
        scope=scope,
        deterministic_result=eval_result,
        evidence=all_evidence,
    )
    assert score_result.overall_score > 70.0
    assert score_result.priority == PriorityTier.HIGH

    # 6. Recommendation
    rec_service = OpportunityRecommendationService()
    rec_result = rec_service.recommend(
        scope=scope,
        deterministic_result=eval_result,
        score_result=score_result,
        evidence=all_evidence,
    )
    assert rec_result.recommendation == Recommendation.APPLY

    # 7. Adaptive Prioritization & Queue Selection
    eval_opp = EvaluatedOpportunity(
        document_id=raw_doc.id,
        score_result=score_result,
        recommendation_result=rec_result,
        work_arrangement=WorkArrangement.CONTRACT,
        source=payload.source_type,
    )

    pipeline_service = OpportunityPipelineService()
    queue = pipeline_service.select_daily_queue(
        scope=scope,
        opportunities=[eval_opp],
    )

    assert len(queue.selected_opportunities) == 1
    selected = queue.selected_opportunities[0]
    assert selected.document_id == raw_doc.id
    assert selected.recommendation == Recommendation.APPLY
    assert selected.opportunity_score == score_result.overall_score
