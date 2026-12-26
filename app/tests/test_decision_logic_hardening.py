import pytest
from uuid import uuid4
from datetime import datetime, timezone

from app.domain.application_scope import ApplicationScope
from app.domain.capability_profile import (
    RoleFitClassification,
    classify_role_and_capabilities,
)
from app.domain.evidence import Evidence, EvidenceCategory
from app.domain.opportunity import Opportunity, PipelineStatus
from app.domain.opportunity_recommendation import Recommendation
from app.domain.opportunity_score import PriorityTier
from app.domain.raw_document import DocumentType, RawDocument, SourceType
from app.services.application_scope_evaluator import DeterministicApplicationScopeEvaluator
from app.services.job_evidence_extractor import JobEvidenceExtractor
from app.services.opportunity_recommendation import OpportunityRecommendationService
from app.services.opportunity_scoring import OpportunityScoringService
from app.services.rolling_queue_service import RollingQueueService


@pytest.fixture
def personalized_scope():
    return ApplicationScope.personalized()


@pytest.fixture
def extractor():
    return JobEvidenceExtractor()


@pytest.fixture
def evaluator():
    return DeterministicApplicationScopeEvaluator()


@pytest.fixture
def scoring_service():
    return OpportunityScoringService()


@pytest.fixture
def recommendation_service():
    return OpportunityRecommendationService()


@pytest.fixture
def queue_service():
    return RollingQueueService()


def _evaluate_job_pipeline(
    title: str,
    content: str,
    scope: ApplicationScope,
    extractor: JobEvidenceExtractor,
    evaluator: DeterministicApplicationScopeEvaluator,
    scoring_service: OpportunityScoringService,
    recommendation_service: OpportunityRecommendationService,
    queue_service: RollingQueueService,
):
    raw_doc = RawDocument(
        source=SourceType.MANUAL,
        document_type=DocumentType.JOB_POSTING,
        raw_content=f"Job Title: {title}\n{content}",
    )
    evidence = extractor.extract(raw_doc)
    det_result = evaluator.evaluate(scope, evidence)
    score_result = scoring_service.score(scope, det_result, evidence=evidence)
    rec_result = recommendation_service.recommend(
        scope, det_result, score_result, evidence=evidence
    )

    skills = [e.value for e in evidence if e.category.value in ("skill", "technology")]
    cap_result = classify_role_and_capabilities(
        job_title=title,
        job_content=content,
        extracted_skills=skills,
        is_disqualified=(det_result.status.value == "disqualified"),
    )

    opp = Opportunity(
        id=uuid4(),
        source_document_id=raw_doc.id,
        opportunity_score=score_result.overall_score,
        priority=score_result.priority,
        recommendation=rec_result.recommendation,
        status=PipelineStatus.EVALUATED,
        recommendation_confidence=rec_result.confidence,
        evaluated_at=datetime.now(timezone.utc),
    )
    is_queue_eligible = queue_service.is_eligible(opp)

    return score_result, cap_result, rec_result, is_queue_eligible, evidence, opp


# ==============================================================================
# SECTION 15: POSITIVE TARGET ROLES (1-6)
# ==============================================================================

def test_01_positive_seo_specialist(personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service):
    title = "SEO Specialist"
    content = """Responsibilities:
- Lead search engine optimization and organic search strategy.
- Conduct technical SEO audits and on-page optimization.
- Improve organic search visibility and search engine rankings.
Requirements:
- Proven experience in SEO and technical SEO."""
    score, cap, rec, eligible, ev, _ = _evaluate_job_pipeline(
        title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service
    )
    assert cap.role_fit == RoleFitClassification.CORE_FIT
    assert "SEO" in cap.primary_matched
    assert score.overall_score >= 80.0
    assert rec.recommendation in (Recommendation.APPLY, Recommendation.REVIEW)
    assert eligible is True


def test_02_positive_digital_marketing_manager(personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service):
    title = "Digital Marketing Manager"
    content = """Responsibilities:
- Drive full-funnel digital marketing campaigns and growth marketing initiatives.
- Manage performance marketing across multiple channels.
- Optimize digital strategy and conversion funnels."""
    score, cap, rec, eligible, ev, _ = _evaluate_job_pipeline(
        title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service
    )
    assert cap.role_fit == RoleFitClassification.CORE_FIT
    assert "Digital Marketing" in cap.primary_matched
    assert score.overall_score >= 80.0
    assert eligible is True


def test_03_positive_marketing_automation_manager(personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service):
    title = "Marketing Automation Manager"
    content = """Responsibilities:
- Design and execute marketing automation workflows, CRM automation, and lead nurture campaigns.
- Oversee martech stack and campaign automation pipelines."""
    score, cap, rec, eligible, ev, _ = _evaluate_job_pipeline(
        title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service
    )
    assert cap.role_fit == RoleFitClassification.CORE_FIT
    assert "Marketing Automation" in cap.primary_matched
    assert score.overall_score >= 80.0
    assert eligible is True


def test_04_positive_content_marketing_manager(personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service):
    title = "Content Marketing Manager"
    content = """Responsibilities:
- Develop content marketing programs and editorial content strategy.
- Oversee content operations and publication schedules."""
    score, cap, rec, eligible, ev, _ = _evaluate_job_pipeline(
        title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service
    )
    assert cap.role_fit in (RoleFitClassification.ADJACENT_FIT, RoleFitClassification.CORE_FIT)
    assert "Content Strategy" in cap.secondary_matched or "Content Strategy" in cap.primary_matched
    assert score.overall_score >= 70.0
    assert eligible is True


def test_05_positive_copywriter(personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service):
    title = "Senior Copywriter"
    content = """Responsibilities:
- Craft compelling copywriting for landing page copy, email campaigns, and ad copy.
- Write conversion copy that drives customer acquisition."""
    score, cap, rec, eligible, ev, _ = _evaluate_job_pipeline(
        title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service
    )
    assert cap.role_fit in (RoleFitClassification.ADJACENT_FIT, RoleFitClassification.CORE_FIT)
    assert "Copywriting" in cap.secondary_matched or "Copywriting" in cap.primary_matched
    assert score.overall_score >= 65.0
    assert eligible is True


def test_06_positive_wordpress_content_specialist(personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service):
    title = "WordPress Content Specialist"
    content = """Responsibilities:
- Manage WordPress site publishing and landing page content updates.
- Ensure on-page SEO best practices and CMS content optimization."""
    score, cap, rec, eligible, ev, _ = _evaluate_job_pipeline(
        title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service
    )
    assert cap.role_fit in (RoleFitClassification.CORE_FIT, RoleFitClassification.ADJACENT_FIT)
    assert "WordPress" in cap.primary_matched
    assert score.overall_score >= 80.0
    assert eligible is True


# ==============================================================================
# SECTION 15: GENERAL / BORDERLINE ROLES (7-13)
# ==============================================================================

def test_07_general_marketing_manager_sparse(personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service):
    title = "Marketing Manager"
    content = "Lead company marketing initiatives, coordinate campaigns, manage vendors, and oversee brand strategy."
    score, cap, rec, eligible, ev, _ = _evaluate_job_pipeline(
        title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service
    )
    assert cap.is_marketing_identity is True
    assert cap.role_fit == RoleFitClassification.SUPPORT_FIT
    assert 65.0 <= score.overall_score <= 72.0
    assert rec.recommendation == Recommendation.REVIEW
    assert score.priority == PriorityTier.MEDIUM
    assert eligible is True


def test_08_general_marketing_associate(personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service):
    title = "Marketing Associate"
    content = "Support the marketing team with campaign scheduling, collateral preparation, and team coordination."
    score, cap, rec, eligible, ev, _ = _evaluate_job_pipeline(
        title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service
    )
    assert cap.is_marketing_identity is True
    assert cap.role_fit == RoleFitClassification.SUPPORT_FIT
    assert 65.0 <= score.overall_score <= 72.0
    assert rec.recommendation == Recommendation.REVIEW
    assert eligible is True


def test_09_general_marketing_team_lead(personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service):
    title = "Marketing Team Lead"
    content = "Lead a team of marketing specialists, manage quarterly marketing roadmap, and oversee project delivery."
    score, cap, rec, eligible, ev, _ = _evaluate_job_pipeline(
        title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service
    )
    assert cap.is_marketing_identity is True
    assert cap.role_fit == RoleFitClassification.SUPPORT_FIT
    assert 65.0 <= score.overall_score <= 72.0
    assert rec.recommendation == Recommendation.REVIEW
    assert eligible is True


def test_10_general_head_of_marketing(personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service):
    title = "Head of Marketing"
    content = "Oversee all marketing functions, brand management, external communications, and marketing budgets."
    score, cap, rec, eligible, ev, _ = _evaluate_job_pipeline(
        title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service
    )
    assert cap.is_marketing_identity is True
    assert cap.role_fit == RoleFitClassification.SUPPORT_FIT
    assert 65.0 <= score.overall_score <= 72.0
    assert rec.recommendation == Recommendation.REVIEW
    assert eligible is True


def test_11_borderline_product_marketing_manager(personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service):
    title = "Product Marketing Manager"
    content = "Define product positioning, launch messaging, competitive analysis, and customer personas."
    score, cap, rec, eligible, ev, _ = _evaluate_job_pipeline(
        title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service
    )
    assert cap.is_marketing_identity is True
    assert score.overall_score >= 65.0
    assert rec.recommendation in (Recommendation.REVIEW, Recommendation.APPLY)
    assert eligible is True


def test_12_borderline_partner_marketing_manager(personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service):
    title = "Partner Marketing Manager"
    content = "Collaborate with technology partners, co-marketing events, joint campaigns, and partner communications."
    score, cap, rec, eligible, ev, _ = _evaluate_job_pipeline(
        title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service
    )
    assert cap.is_marketing_identity is True
    assert cap.role_fit == RoleFitClassification.SUPPORT_FIT
    assert 65.0 <= score.overall_score <= 72.0
    assert rec.recommendation == Recommendation.REVIEW
    assert eligible is True


def test_13_borderline_marketing_communications(personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service):
    title = "Marketing Communications Specialist"
    content = "Manage external communications, brand PR releases, media outreach, and corporate marketing updates."
    score, cap, rec, eligible, ev, _ = _evaluate_job_pipeline(
        title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service
    )
    assert cap.is_marketing_identity is True
    assert cap.role_fit == RoleFitClassification.SUPPORT_FIT
    assert 65.0 <= score.overall_score <= 72.0
    assert rec.recommendation == Recommendation.REVIEW
    assert eligible is True


# ==============================================================================
# SECTION 15: HYBRID ROLES (14-16)
# ==============================================================================

def test_14_hybrid_technical_product_marketing_manager(personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service):
    title = "Technical Product Marketing Manager"
    content = "Translate deep engineering features into customer-facing value propositions, launch messaging, and product positioning."
    score, cap, rec, eligible, ev, _ = _evaluate_job_pipeline(
        title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service
    )
    assert cap.is_marketing_identity is True
    assert cap.role_fit in (RoleFitClassification.SUPPORT_FIT, RoleFitClassification.ADJACENT_FIT, RoleFitClassification.CORE_FIT)
    assert score.overall_score >= 65.0
    assert eligible is True


def test_15_hybrid_marketing_automation_engineer_central(personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service):
    title = "Marketing Automation Engineer"
    content = "Architect CRM automation workflows, lead lifecycle triggers, and email workflows in HubSpot and Marketo."
    score, cap, rec, eligible, ev, _ = _evaluate_job_pipeline(
        title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service
    )
    assert cap.is_marketing_identity is True
    assert cap.role_fit in (RoleFitClassification.CORE_FIT, RoleFitClassification.ADJACENT_FIT)
    assert score.overall_score >= 80.0
    assert eligible is True


def test_16a_hybrid_wordpress_developer_marketing_cms(personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service):
    title = "WordPress Developer"
    content = "Manage marketing site updates, conversion rate optimization, landing page templates, and technical SEO structure in WordPress."
    score, cap, rec, eligible, ev, _ = _evaluate_job_pipeline(
        title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service
    )
    assert cap.is_marketing_identity is True
    assert cap.role_fit in (RoleFitClassification.CORE_FIT, RoleFitClassification.ADJACENT_FIT)
    assert score.overall_score >= 70.0
    assert eligible is True


def test_16b_hybrid_wordpress_developer_backend_engineering(personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service):
    title = "WordPress Developer"
    content = "Develop custom plugins, core PHP REST endpoints, and backend theme engineering for high-traffic servers."
    score, cap, rec, eligible, ev, _ = _evaluate_job_pipeline(
        title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service
    )
    assert cap.role_fit == RoleFitClassification.LOW_FIT_TECHNICAL
    assert score.overall_score <= 55.0
    assert score.priority == PriorityTier.LOW
    assert rec.recommendation == Recommendation.SKIP
    assert eligible is False


# ==============================================================================
# SECTION 15: NEGATIVE TECHNICAL ROLES (17-21)
# ==============================================================================

def test_17_negative_senior_golang_developer(personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service):
    title = "Senior Golang Developer"
    content = "Design and build distributed backend microservices, gRPC endpoints, and high-concurrency Go services."
    score, cap, rec, eligible, ev, _ = _evaluate_job_pipeline(
        title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service
    )
    assert cap.role_fit == RoleFitClassification.LOW_FIT_TECHNICAL
    assert score.overall_score <= 55.0
    assert score.priority == PriorityTier.LOW
    assert rec.recommendation == Recommendation.SKIP
    assert eligible is False


def test_18_negative_software_engineer(personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service):
    title = "Software Engineer"
    content = "Build scalable backend APIs and cloud services with unit tests and continuous integration."
    score, cap, rec, eligible, ev, _ = _evaluate_job_pipeline(
        title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service
    )
    assert cap.role_fit == RoleFitClassification.LOW_FIT_TECHNICAL
    assert score.overall_score <= 55.0
    assert score.priority == PriorityTier.LOW
    assert rec.recommendation == Recommendation.SKIP
    assert eligible is False


def test_19_negative_devops_engineer(personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service):
    title = "DevOps Engineer"
    content = "Maintain Kubernetes clusters, Terraform infrastructure, CI/CD deployment pipelines, and observability."
    score, cap, rec, eligible, ev, _ = _evaluate_job_pipeline(
        title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service
    )
    assert cap.role_fit == RoleFitClassification.LOW_FIT_TECHNICAL
    assert score.overall_score <= 55.0
    assert score.priority == PriorityTier.LOW
    assert rec.recommendation == Recommendation.SKIP
    assert eligible is False


def test_20_negative_data_engineer(personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service):
    title = "Data Engineer"
    content = "Build ETL pipelines, Apache Spark data transformations, Snowflake data warehouse tables, and streaming pipelines."
    score, cap, rec, eligible, ev, _ = _evaluate_job_pipeline(
        title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service
    )
    assert cap.role_fit == RoleFitClassification.LOW_FIT_TECHNICAL
    assert score.overall_score <= 55.0
    assert score.priority == PriorityTier.LOW
    assert rec.recommendation == Recommendation.SKIP
    assert eligible is False


def test_21_negative_senior_ai_engineer(personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service):
    title = "Senior AI Engineer"
    content = "Train large language models, fine-tune transformer architectures, and deploy vector database retrieval services."
    score, cap, rec, eligible, ev, _ = _evaluate_job_pipeline(
        title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service
    )
    assert cap.role_fit == RoleFitClassification.LOW_FIT_TECHNICAL
    assert score.overall_score <= 55.0
    assert score.priority == PriorityTier.LOW
    assert rec.recommendation == Recommendation.SKIP
    assert eligible is False


# ==============================================================================
# SECTION 15: NEGATIVE SALES / ADMIN ROLES (22-25)
# ==============================================================================

def test_22_negative_account_executive(personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service):
    title = "Senior Account Executive"
    content = "Close enterprise deals, manage outbound sales prospecting, and exceed quarterly sales quotas."
    score, cap, rec, eligible, ev, _ = _evaluate_job_pipeline(
        title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service
    )
    assert cap.role_fit == RoleFitClassification.DISQUALIFIED
    assert score.overall_score == 0.0
    assert score.priority == PriorityTier.DISQUALIFIED
    assert rec.recommendation == Recommendation.SKIP
    assert eligible is False


def test_23_negative_recruiter(personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service):
    title = "Technical Recruiter"
    content = "Source top talent, screen candidates, coordinate interview loops, and extend offers."
    score, cap, rec, eligible, ev, _ = _evaluate_job_pipeline(
        title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service
    )
    assert cap.role_fit == RoleFitClassification.DISQUALIFIED
    assert score.overall_score == 0.0
    assert score.priority == PriorityTier.DISQUALIFIED
    assert rec.recommendation == Recommendation.SKIP
    assert eligible is False


def test_24_negative_sales_manager(personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service):
    title = "Sales Manager"
    content = "Manage regional sales quotas, coach sales reps, and run weekly pipeline reviews."
    score, cap, rec, eligible, ev, _ = _evaluate_job_pipeline(
        title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service
    )
    assert cap.role_fit == RoleFitClassification.DISQUALIFIED
    assert score.overall_score == 0.0
    assert score.priority == PriorityTier.DISQUALIFIED
    assert rec.recommendation == Recommendation.SKIP
    assert eligible is False


def test_25_negative_accountant(personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service):
    title = "Staff Accountant"
    content = "Manage month-end close, balance sheet reconciliations, journal entries, and financial audits."
    score, cap, rec, eligible, ev, _ = _evaluate_job_pipeline(
        title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service
    )
    assert cap.role_fit == RoleFitClassification.DISQUALIFIED
    assert score.overall_score == 0.0
    assert score.priority == PriorityTier.DISQUALIFIED
    assert rec.recommendation == Recommendation.SKIP
    assert eligible is False


# ==============================================================================
# SECTION 16: CRITICAL REGRESSION TEST (STAGE 3 ROOT CAUSE REPRODUCTION)
# ==============================================================================

def test_critical_regression_senior_golang_developer_with_boilerplate(personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service):
    """
    Exact Stage 3 failure reproduction:
    A Senior Golang Developer posting contains 'WordPress, React, Python, Shopify'
    only in agency/recruiter boilerplate (e.g. About Lemon.io).
    Under hardened decision logic:
    - WordPress in boilerplate MUST NOT be extracted as trusted capability evidence.
    - Role identity MUST remain TECHNICAL.
    - Role fit MUST remain LOW_FIT_TECHNICAL.
    - Score MUST be <= 55.0.
    - Priority MUST be LOW.
    - Recommendation MUST be SKIP.
    - Active Queue MUST be EXCLUDED (is_eligible = False).
    """
    title = "Senior Golang Developer"
    content = """Responsibilities:
- Build high-scale Golang APIs and microservices.
- Ensure distributed systems scalability and backend concurrency.

About Lemon.io:
Lemon.io is a marketplace of vetted developers. Our specialists work with WordPress, React, Python, Shopify, and more.

Equal Opportunity Employer:
We are committed to equal employment opportunities regardless of race, color, or origin."""

    score, cap, rec, eligible, ev, _ = _evaluate_job_pipeline(
        title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service
    )

    extracted_skills = [e.value for e in ev if e.category in (EvidenceCategory.SKILL, EvidenceCategory.TECHNOLOGY)]
    assert "WordPress" not in extracted_skills
    assert "Shopify" not in extracted_skills

    assert cap.is_pure_technical_role is True
    assert cap.role_fit == RoleFitClassification.LOW_FIT_TECHNICAL
    assert score.overall_score <= 55.0
    assert score.priority == PriorityTier.LOW
    assert rec.recommendation == Recommendation.SKIP
    assert eligible is False


# ==============================================================================
# SECTION 17: POSITIVE REGRESSION TEST (DYNAMIC HIGH SCORE, NOT 82.5)
# ==============================================================================

def test_positive_regression_senior_marketing_automation_manager(personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service):
    title = "Senior Marketing Automation Manager"
    content = """Responsibilities:
- Build sophisticated CRM lead lifecycle journeys and email workflows.
- Architect marketing automation and campaign automation infrastructure.
- Administer MarTech tools and analytics tracking.
Requirements:
- 5+ years experience in marketing automation, CRM, and digital marketing."""

    score, cap, rec, eligible, ev, _ = _evaluate_job_pipeline(
        title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service
    )

    assert cap.role_fit == RoleFitClassification.CORE_FIT
    assert "Marketing Automation" in cap.primary_matched
    assert score.overall_score != 82.5  # Crucial: Not hardcoded 82.5
    assert score.overall_score >= 85.0
    assert score.priority == PriorityTier.HIGH
    assert rec.recommendation in (Recommendation.APPLY, Recommendation.REVIEW)
    assert eligible is True


# ==============================================================================
# SECTION 18: SPARSE MARKETING REGRESSION TEST
# ==============================================================================

def test_sparse_marketing_regression_marketing_manager(personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service):
    title = "Marketing Manager"
    content = "Lead the company's marketing activities, coordinate campaigns, manage vendors, and oversee marketing initiatives."

    score, cap, rec, eligible, ev, _ = _evaluate_job_pipeline(
        title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service
    )

    assert cap.is_marketing_identity is True
    assert cap.role_fit == RoleFitClassification.SUPPORT_FIT
    assert cap.role_fit != RoleFitClassification.LOW_FIT_TECHNICAL
    assert cap.role_fit != RoleFitClassification.DISQUALIFIED

    # Check that no specialized capabilities were fabricated
    assert len(cap.primary_matched) == 0
    assert "SEO" not in cap.primary_matched
    assert "WordPress" not in cap.primary_matched

    # Score bounded to sparse-evidence range and reviewable
    assert 65.0 <= score.overall_score <= 72.0
    assert rec.recommendation == Recommendation.REVIEW
    assert eligible is True


# ==============================================================================
# SECTION 19: EVIDENCE PROVENANCE TESTS
# ==============================================================================

def test_evidence_provenance_case_a_vs_case_b(extractor):
    """
    CASE A: 'WordPress' in job-specific responsibility -> Valid WordPress capability evidence.
    CASE B: 'WordPress' only in agency boilerplate -> Zero WordPress capability evidence.
    """
    # CASE A: Job-specific responsibility
    doc_a = RawDocument(
        source=SourceType.MANUAL,
        document_type=DocumentType.JOB_POSTING,
        raw_content="""Job Title: WordPress Content Specialist
Responsibilities:
Manage and optimize WordPress content.""",
    )
    evidence_a = extractor.extract(doc_a)
    values_a = [e.value for e in evidence_a if e.category in (EvidenceCategory.SKILL, EvidenceCategory.TECHNOLOGY)]
    assert "WordPress" in values_a

    # CASE B: Agency boilerplate
    doc_b = RawDocument(
        source=SourceType.MANUAL,
        document_type=DocumentType.JOB_POSTING,
        raw_content="""Job Title: Senior Golang Developer
Responsibilities:
Build backend microservices in Go.

About Us:
Our specialists work with WordPress, Shopify, React...""",
    )
    evidence_b = extractor.extract(doc_b)
    values_b = [e.value for e in evidence_b if e.category in (EvidenceCategory.SKILL, EvidenceCategory.TECHNOLOGY)]
    assert "WordPress" not in values_b


# ==============================================================================
# SECTION 4: NEAR-MISS AND WORD-BOUNDARY EXCLUSION TESTS
# ==============================================================================

def test_near_miss_exclusion_titles(personalized_scope, extractor, evaluator):
    # Near-miss 1: Account-Based Marketing Manager contains 'Account' but NOT 'Account Executive'
    doc_abm = RawDocument(
        source=SourceType.MANUAL,
        document_type=DocumentType.JOB_POSTING,
        raw_content="""Job Title: Account-Based Marketing Manager
Responsibilities:
Drive enterprise account-based marketing programs.""",
    )
    res_abm = evaluator.evaluate(personalized_scope, extractor.extract(doc_abm))
    assert res_abm.status != "disqualified"

    # Positive 1: Senior Account Executive
    doc_ae = RawDocument(
        source=SourceType.MANUAL,
        document_type=DocumentType.JOB_POSTING,
        raw_content="""Job Title: Senior Account Executive
Responsibilities:
Manage outbound closing cycles.""",
    )
    res_ae = evaluator.evaluate(personalized_scope, extractor.extract(doc_ae))
    assert res_ae.status.value == "disqualified"

    # Positive 2: Technical Recruiter
    doc_rec = RawDocument(
        source=SourceType.MANUAL,
        document_type=DocumentType.JOB_POSTING,
        raw_content="""Job Title: Technical Recruiter
Responsibilities:
Full-cycle recruiting.""",
    )
    res_rec = evaluator.evaluate(personalized_scope, extractor.extract(doc_rec))
    assert res_rec.status.value == "disqualified"

    # Positive 3: Corporate Counsel
    doc_cc = RawDocument(
        source=SourceType.MANUAL,
        document_type=DocumentType.JOB_POSTING,
        raw_content="""Job Title: Corporate Counsel
Responsibilities:
Draft SaaS commercial contracts.""",
    )
    res_cc = evaluator.evaluate(personalized_scope, extractor.extract(doc_cc))
    assert res_cc.status.value == "disqualified"

    # Positive 4: Sales Operations Manager
    doc_sales_ops = RawDocument(
        source=SourceType.MANUAL,
        document_type=DocumentType.JOB_POSTING,
        raw_content="""Job Title: Sales Operations Manager
Responsibilities:
Sales territory mapping and CRM quota tracking.""",
    )
    res_sales_ops = evaluator.evaluate(personalized_scope, extractor.extract(doc_sales_ops))
    assert res_sales_ops.status.value == "disqualified"


# ==============================================================================
# SECTION 14: QUEUE CAPACITY & LEAKAGE PREVENTION
# ==============================================================================

def test_queue_capacity_low_fit_jobs_never_fill_queue(
    personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service
):
    """
    If only 6 genuine qualifying jobs exist:
    Queue must contain exactly 6.
    It must NOT fill positions 7-25 with:
    - 60-point non-marketing support jobs
    - 55-point engineering jobs
    - Disqualified sales/admin jobs
    """
    candidates: list[Opportunity] = []

    # 6 genuine qualifying marketing jobs
    marketing_titles = [
        ("SEO Specialist", "Execute search engine optimization and SEO technical audits."),
        ("Digital Marketing Manager", "Lead digital marketing campaigns and growth marketing."),
        ("Marketing Automation Manager", "Manage marketing automation and CRM workflows."),
        ("Content Marketing Manager", "Develop content marketing strategy and editorial plans."),
        ("WordPress Content Specialist", "Manage WordPress CMS and on-page SEO content."),
        ("Senior Copywriter", "Write high-converting copywriting and landing page copy."),
    ]
    for title, content in marketing_titles:
        _, _, _, _, _, opp = _evaluate_job_pipeline(
            title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service
        )
        candidates.append(opp)

    # 10 low-fit technical engineering jobs
    tech_titles = [
        f"Senior Golang Developer {i}" for i in range(5)
    ] + [
        f"Backend Software Engineer {i}" for i in range(5)
    ]
    for title in tech_titles:
        _, _, _, _, _, opp = _evaluate_job_pipeline(
            title, "Build backend microservices and databases in Go or C++.", personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service
        )
        candidates.append(opp)

    # 5 disqualified sales/recruiting jobs
    disq_titles = [
        "Senior Account Executive",
        "Technical Recruiter",
        "Sales Manager",
        "Corporate Counsel",
        "Staff Accountant",
    ]
    for title in disq_titles:
        _, _, _, _, _, opp = _evaluate_job_pipeline(
            title, "Standard responsibilities.", personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service
        )
        candidates.append(opp)

    # 4 non-marketing support jobs (capped <= 60.0)
    support_titles = [
        ("Technical Writer — Developer Documentation", "Write developer documentation and guides with Python snippets."),
        ("Solutions Architect — Enterprise Systems", "Design enterprise solutions architecture."),
        ("Product Manager — Cloud Infrastructure", "Manage infrastructure platform products."),
        ("Product Designer — Developer Dashboard", "Design developer dashboard UI/UX."),
    ]
    for title, content in support_titles:
        _, _, _, _, _, opp = _evaluate_job_pipeline(
            title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service, queue_service
        )
        candidates.append(opp)

    assert len(candidates) == 25  # Total 25 candidate opportunities considered

    result = queue_service.calculate_rolling_queue(candidates)

    # ONLY the 6 genuine marketing jobs must be admitted into the active top-25 queue
    assert result.total_eligible == 6
    assert len(result.selected_opportunities) == 6
    assert result.total_ineligible == 19

    # Verify positions are 1 to 6
    for idx, opp in enumerate(result.selected_opportunities, start=1):
        assert opp.queue_position == idx
        assert opp.opportunity_score >= 65.0
        assert opp.recommendation in (Recommendation.APPLY, Recommendation.REVIEW)
        assert opp.priority != PriorityTier.LOW


# ==============================================================================
# STAGE 4B.1: ISSUE A — QUEUE FLOOR RECONCILIATION TESTS (SCORE >= 65.0)
# ==============================================================================

def test_queue_floor_score_64_99_rejected(queue_service):
    opp = Opportunity(
        id=uuid4(),
        source_document_id=uuid4(),
        opportunity_score=64.99,
        priority=PriorityTier.MEDIUM,
        recommendation=Recommendation.REVIEW,
        status=PipelineStatus.EVALUATED,
        recommendation_confidence=0.90,
        evaluated_at=datetime.now(timezone.utc),
    )
    assert queue_service.is_eligible(opp) is False


def test_queue_floor_score_65_00_eligible(queue_service):
    opp = Opportunity(
        id=uuid4(),
        source_document_id=uuid4(),
        opportunity_score=65.00,
        priority=PriorityTier.MEDIUM,
        recommendation=Recommendation.REVIEW,
        status=PipelineStatus.EVALUATED,
        recommendation_confidence=0.90,
        evaluated_at=datetime.now(timezone.utc),
    )
    assert queue_service.is_eligible(opp) is True


def test_queue_floor_score_70_00_eligible(queue_service):
    opp = Opportunity(
        id=uuid4(),
        source_document_id=uuid4(),
        opportunity_score=70.00,
        priority=PriorityTier.MEDIUM,
        recommendation=Recommendation.REVIEW,
        status=PipelineStatus.EVALUATED,
        recommendation_confidence=0.90,
        evaluated_at=datetime.now(timezone.utc),
    )
    assert queue_service.is_eligible(opp) is True


def test_queue_floor_score_74_99_eligible(queue_service):
    opp = Opportunity(
        id=uuid4(),
        source_document_id=uuid4(),
        opportunity_score=74.99,
        priority=PriorityTier.MEDIUM,
        recommendation=Recommendation.REVIEW,
        status=PipelineStatus.EVALUATED,
        recommendation_confidence=0.90,
        evaluated_at=datetime.now(timezone.utc),
    )
    assert queue_service.is_eligible(opp) is True


def test_queue_floor_score_75_00_eligible(queue_service):
    opp = Opportunity(
        id=uuid4(),
        source_document_id=uuid4(),
        opportunity_score=75.00,
        priority=PriorityTier.HIGH,
        recommendation=Recommendation.APPLY,
        status=PipelineStatus.EVALUATED,
        recommendation_confidence=0.90,
        evaluated_at=datetime.now(timezone.utc),
    )
    assert queue_service.is_eligible(opp) is True


def test_queue_floor_score_above_65_low_priority_rejected(queue_service):
    opp = Opportunity(
        id=uuid4(),
        source_document_id=uuid4(),
        opportunity_score=78.00,
        priority=PriorityTier.LOW,
        recommendation=Recommendation.REVIEW,
        status=PipelineStatus.EVALUATED,
        recommendation_confidence=0.90,
        evaluated_at=datetime.now(timezone.utc),
    )
    assert queue_service.is_eligible(opp) is False


def test_queue_floor_score_above_65_skip_recommendation_rejected(queue_service):
    opp = Opportunity(
        id=uuid4(),
        source_document_id=uuid4(),
        opportunity_score=80.00,
        priority=PriorityTier.HIGH,
        recommendation=Recommendation.SKIP,
        status=PipelineStatus.EVALUATED,
        recommendation_confidence=0.90,
        evaluated_at=datetime.now(timezone.utc),
    )
    assert queue_service.is_eligible(opp) is False


# ==============================================================================
# STAGE 4B.1: ISSUE B — APPLY THRESHOLD RECONCILIATION TESTS (SCORE >= 75.0)
# ==============================================================================

def test_apply_threshold_score_69_99_cannot_apply(personalized_scope, extractor, evaluator, scoring_service, recommendation_service):
    title = "SEO Specialist"
    content = "Lead SEO activities."
    raw_doc = RawDocument(
        source=SourceType.MANUAL,
        document_type=DocumentType.JOB_POSTING,
        raw_content=f"Job Title: {title}\n{content}",
    )
    evidence = extractor.extract(raw_doc)
    det_result = evaluator.evaluate(personalized_scope, evidence)

    # Score of 69.99
    from app.domain.opportunity_score import OpportunityScoreResult, PriorityTier
    score_result = OpportunityScoreResult(
        overall_score=69.99,
        priority=PriorityTier.MEDIUM,
        is_eligible=True,
        dimension_scores=(),
        positive_factors=(),
        negative_factors=(),
        unknown_factors=(),
        daily_opportunity_target=10,
        priority_strategy=personalized_scope.priority_strategy,
        explanation="Core Fit: Matched primary capabilities (SEO).",
    )
    rec = recommendation_service.recommend(personalized_scope, det_result, score_result, evidence=evidence)
    assert rec.recommendation != Recommendation.APPLY
    assert rec.recommendation == Recommendation.REVIEW


def test_apply_threshold_score_70_00_cannot_apply(personalized_scope, extractor, evaluator, recommendation_service):
    title = "SEO Specialist"
    content = "Lead SEO strategy and search engine optimization."
    raw_doc = RawDocument(
        source=SourceType.MANUAL,
        document_type=DocumentType.JOB_POSTING,
        raw_content=f"Job Title: {title}\n{content}",
    )
    evidence = [
        Evidence(
            category=EvidenceCategory.JOB_TITLE,
            value=title,
            supporting_text=title,
            source_document_id=raw_doc.id,
        ),
        Evidence(
            category=EvidenceCategory.SKILL,
            value="SEO",
            supporting_text=content,
            source_document_id=raw_doc.id,
        ),
    ]
    det_result = evaluator.evaluate(personalized_scope, evidence)

    # Score of 70.00
    from app.domain.opportunity_score import OpportunityScoreResult, PriorityTier
    score_result = OpportunityScoreResult(
        overall_score=70.00,
        priority=PriorityTier.MEDIUM,
        is_eligible=True,
        dimension_scores=(),
        positive_factors=(),
        negative_factors=(),
        unknown_factors=(),
        daily_opportunity_target=10,
        priority_strategy=personalized_scope.priority_strategy,
        explanation="Core Fit: Matched primary capabilities (SEO).",
    )
    rec = recommendation_service.recommend(personalized_scope, det_result, score_result, evidence=evidence)
    assert rec.recommendation != Recommendation.APPLY
    assert rec.recommendation == Recommendation.REVIEW


def test_apply_threshold_score_74_99_cannot_apply(personalized_scope, extractor, evaluator, recommendation_service):
    title = "SEO Specialist"
    content = "Lead SEO strategy."
    raw_doc = RawDocument(
        source=SourceType.MANUAL,
        document_type=DocumentType.JOB_POSTING,
        raw_content=f"Job Title: {title}\n{content}",
    )
    evidence = [
        Evidence(
            category=EvidenceCategory.JOB_TITLE,
            value=title,
            supporting_text=title,
            source_document_id=raw_doc.id,
        ),
        Evidence(
            category=EvidenceCategory.SKILL,
            value="SEO",
            supporting_text=content,
            source_document_id=raw_doc.id,
        ),
    ]
    det_result = evaluator.evaluate(personalized_scope, evidence)

    from app.domain.opportunity_score import OpportunityScoreResult, PriorityTier
    score_result = OpportunityScoreResult(
        overall_score=74.99,
        priority=PriorityTier.MEDIUM,
        is_eligible=True,
        dimension_scores=(),
        positive_factors=(),
        negative_factors=(),
        unknown_factors=(),
        daily_opportunity_target=10,
        priority_strategy=personalized_scope.priority_strategy,
        explanation="Core Fit: Matched primary capabilities (SEO).",
    )
    rec = recommendation_service.recommend(personalized_scope, det_result, score_result, evidence=evidence)
    assert rec.recommendation != Recommendation.APPLY
    assert rec.recommendation == Recommendation.REVIEW


def test_apply_threshold_score_75_00_may_apply_when_core_fit(personalized_scope, evaluator, recommendation_service):
    doc_id = uuid4()
    title = "SEO Specialist"
    content = "Lead SEO strategy and search engine optimization."
    evidence = [
        Evidence(
            category=EvidenceCategory.JOB_TITLE,
            value=title,
            supporting_text=title,
            source_document_id=doc_id,
        ),
        Evidence(
            category=EvidenceCategory.SKILL,
            value="SEO",
            supporting_text=content,
            source_document_id=doc_id,
        ),
        Evidence(
            category=EvidenceCategory.EMPLOYMENT_TYPE,
            value="Full-time",
            supporting_text="Full-time position",
            source_document_id=doc_id,
        ),
    ]
    det_result = evaluator.evaluate(personalized_scope, evidence)

    from app.domain.opportunity_score import OpportunityScoreResult, PriorityTier
    score_result = OpportunityScoreResult(
        overall_score=75.00,
        priority=PriorityTier.HIGH,
        is_eligible=True,
        dimension_scores=(),
        positive_factors=(),
        negative_factors=(),
        unknown_factors=(),
        daily_opportunity_target=10,
        priority_strategy=personalized_scope.priority_strategy,
        explanation="Core Fit: Matched primary capabilities (SEO).",
    )
    rec = recommendation_service.recommend(personalized_scope, det_result, score_result, evidence=evidence)
    assert rec.recommendation == Recommendation.APPLY
    assert rec.opportunity_score >= 75.0
    assert rec.confidence >= 0.80


def test_apply_threshold_high_score_alone_does_not_force_apply_for_adjacent_fit(personalized_scope, evaluator, recommendation_service):
    """
    Non-CORE roles (e.g. ADJACENT_FIT) cannot APPLY merely because their score is high (e.g. 85.0).
    They must remain REVIEW.
    """
    doc_id = uuid4()
    title = "Content Marketing Strategist"
    content = "Lead content strategy."
    evidence = [
        Evidence(
            category=EvidenceCategory.JOB_TITLE,
            value=title,
            supporting_text=title,
            source_document_id=doc_id,
        ),
        Evidence(
            category=EvidenceCategory.SKILL,
            value="Content Strategy",
            supporting_text=content,
            source_document_id=doc_id,
        ),
    ]
    det_result = evaluator.evaluate(personalized_scope, evidence)

    from app.domain.opportunity_score import OpportunityScoreResult, PriorityTier
    score_result = OpportunityScoreResult(
        overall_score=85.00,
        priority=PriorityTier.HIGH,
        is_eligible=True,
        dimension_scores=(),
        positive_factors=(),
        negative_factors=(),
        unknown_factors=(),
        daily_opportunity_target=10,
        priority_strategy=personalized_scope.priority_strategy,
        explanation="Adjacent Fit: Matched secondary capabilities (Content Strategy).",
    )
    rec = recommendation_service.recommend(personalized_scope, det_result, score_result, evidence=evidence)
    assert rec.recommendation == Recommendation.REVIEW
    assert "not core_fit" in rec.summary_reason.lower() or "requires human review" in rec.summary_reason.lower()


def test_apply_threshold_confidence_below_80_prevents_apply(personalized_scope, evaluator, recommendation_service):
    """
    Even with score >= 75 and CORE_FIT, confidence < 0.80 prevents APPLY and forces REVIEW.
    """
    doc_id = uuid4()
    title = "SEO Specialist"
    evidence = [
        Evidence(
            category=EvidenceCategory.JOB_TITLE,
            value=title,
            supporting_text=title,
            source_document_id=doc_id,
        ),
        Evidence(
            category=EvidenceCategory.SKILL,
            value="SEO",
            supporting_text="SEO",
            source_document_id=doc_id,
        ),
    ]
    # Scope with restricted locations creates critical unknown when evidence is missing remote policy
    from app.domain.application_scope import LocationType
    scope_with_loc = ApplicationScope.personalized()
    # Create several unknowns to depress confidence < 0.80
    from app.domain.opportunity_score import OpportunityScoreResult, PriorityTier, ScoreFactor, ScoreFactorType
    unknowns = [
        ScoreFactor(dimension=f"unknown_dim_{i}", factor_type=ScoreFactorType.UNKNOWN, contribution=0.0, explanation="unknown")
        for i in range(3)
    ]
    score_result = OpportunityScoreResult(
        overall_score=85.00,
        priority=PriorityTier.HIGH,
        is_eligible=True,
        dimension_scores=(),
        positive_factors=(),
        negative_factors=(),
        unknown_factors=tuple(unknowns),
        daily_opportunity_target=10,
        priority_strategy=scope_with_loc.priority_strategy,
        explanation="Core Fit: Matched primary capabilities (SEO).",
    )
    det_result = evaluator.evaluate(scope_with_loc, evidence)
    rec = recommendation_service.recommend(scope_with_loc, det_result, score_result, evidence=evidence)
    assert rec.confidence < 0.80
    assert rec.recommendation == Recommendation.REVIEW


def test_apply_threshold_critical_unknown_constraint_prevents_apply(evaluator, recommendation_service):
    """
    Critical unknown constraints (e.g. compensation unknown when scope specifies min_salary) prevent APPLY.
    """
    from app.domain.application_scope import CompensationConstraint
    scope_with_comp = ApplicationScope(
        required_skills=(),
        compensation=CompensationConstraint(min_salary=120000.0),
    )
    doc_id = uuid4()
    title = "SEO Specialist"
    evidence = [
        Evidence(
            category=EvidenceCategory.JOB_TITLE,
            value=title,
            supporting_text=title,
            source_document_id=doc_id,
        ),
        Evidence(
            category=EvidenceCategory.SKILL,
            value="SEO",
            supporting_text="SEO",
            source_document_id=doc_id,
        ),
    ]
    det_result = evaluator.evaluate(scope_with_comp, evidence)

    from app.domain.opportunity_score import OpportunityScoreResult, PriorityTier
    score_result = OpportunityScoreResult(
        overall_score=85.00,
        priority=PriorityTier.HIGH,
        is_eligible=True,
        dimension_scores=(),
        positive_factors=(),
        negative_factors=(),
        unknown_factors=(),
        daily_opportunity_target=10,
        priority_strategy=scope_with_comp.priority_strategy,
        explanation="Core Fit: Matched primary capabilities (SEO).",
    )
    rec = recommendation_service.recommend(scope_with_comp, det_result, score_result, evidence=evidence)
    assert rec.recommendation == Recommendation.REVIEW
    assert any(rf.criterion == "compensation" for rf in rec.review_factors)

