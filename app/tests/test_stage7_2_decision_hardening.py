import pytest
from uuid import uuid4
from app.domain.application_scope import (
    ApplicationScope,
    PriorityStrategy,
    LocationType,
    WorkArrangement,
)
from app.domain.capability_profile import (
    classify_role_and_capabilities,
    RoleFitClassification,
)
from app.domain.evidence import Evidence, EvidenceCategory
from app.domain.opportunity import Opportunity, PipelineStatus
from app.domain.raw_document import RawDocument
from app.domain.opportunity_recommendation import Recommendation
from app.domain.raw_document import RawDocument, SourceType
from app.domain.opportunity_score import PriorityTier
from app.services.application_scope_evaluator import (
    DeterministicApplicationScopeEvaluator,
    EvaluationStatus,
)
from app.services.job_evidence_extractor import JobEvidenceExtractor
from app.services.opportunity_recommendation import OpportunityRecommendationService
from app.services.opportunity_scoring import OpportunityScoringService
from app.services.rolling_queue_service import RollingQueueService


@pytest.fixture
def marketing_scope() -> ApplicationScope:
    return ApplicationScope(
        accepted_arrangements=(
            WorkArrangement.FULL_TIME,
            WorkArrangement.PERMANENT,
            WorkArrangement.CONTRACT,
        ),
        accepted_locations=(LocationType.REMOTE,),
        required_skills=(),
        preferred_skills=(
            "Digital Marketing",
            "SEO",
            "AI Marketing",
            "Marketing Automation",
            "WordPress",
            "Content Strategy",
            "Copywriting",
            "AI-Assisted Marketing Operations",
            "HTML",
            "CSS",
            "JavaScript",
            "Python",
        ),
        priority_strategy=PriorityStrategy.STRONGEST_SKILL_MATCH,
        minimum_match_score=75.0,
    )


@pytest.fixture
def pipeline_services():
    return {
        "extractor": JobEvidenceExtractor(),
        "evaluator": DeterministicApplicationScopeEvaluator(),
        "scoring": OpportunityScoringService(),
        "recommendation": OpportunityRecommendationService(),
        "queue": RollingQueueService(max_capacity=25),
    }


def _run_pipeline(title: str, raw_content: str, scope: ApplicationScope, services: dict):
    raw_doc = RawDocument(
        id=uuid4(),
        source=SourceType.COMPANY_WEBSITE,
        document_type="job_posting",
        raw_content=f"Job Title: {title}\nLocation: Remote\nEmployment Type: Full-Time\n\n{raw_content}",
    )
    evidence = services["extractor"].extract(raw_doc)
    evidence.append(
        Evidence(
            source_document_id=raw_doc.id,
            category=EvidenceCategory.EMPLOYMENT_TYPE,
            value="Full-Time",
            supporting_text="Employment Type: Full-Time",
            confidence=1.0,
        )
    )
    eval_res = services["evaluator"].evaluate(scope, evidence)
    extracted_skills = tuple(
        e.value for e in evidence if e.category.value in ("skill", "technology")
    )
    cap_res = classify_role_and_capabilities(
        job_title=title,
        job_content=raw_doc.raw_content,
        extracted_skills=extracted_skills,
        is_disqualified=(eval_res.status == EvaluationStatus.DISQUALIFIED),
    )
    score_res = services["scoring"].score(scope, eval_res, (), evidence)
    rec_res = services["recommendation"].recommend(scope, eval_res, score_res, (), evidence)
    opp = Opportunity(
        id=uuid4(),
        source_document_id=raw_doc.id,
        status=PipelineStatus.EVALUATED,
        recommendation=rec_res.recommendation,
        opportunity_score=score_res.overall_score,
        priority=score_res.priority,
        recommendation_confidence=rec_res.confidence,
    )
    is_eligible = services["queue"].is_eligible(opp)
    return {
        "evidence": evidence,
        "eval": eval_res,
        "cap": cap_res,
        "score": score_res,
        "rec": rec_res,
        "is_queue_eligible": is_eligible,
    }


# =========================================================================
# 1. SEO / GEO TESTS
# =========================================================================

def test_geo_ranges_does_not_produce_seo_evidence(marketing_scope, pipeline_services):
    content = (
        "We have international operations and a globally distributed workforce. "
        "We use geo ranges to consider geographic pay differentials as part of our global compensation strategy."
    )
    res = _run_pipeline("Benefits Operations Specialist", content, marketing_scope, pipeline_services)
    seo_ev = [e for e in res["evidence"] if e.value == "SEO"]
    assert len(seo_ev) == 0, "Compensation geo ranges should NOT produce SEO evidence"
    assert "SEO" not in res["cap"].primary_matched


def test_geographic_pay_differential_does_not_produce_seo(marketing_scope, pipeline_services):
    content = "Our geographic pay differential applies to all remote workers."
    res = _run_pipeline("HR Specialist", content, marketing_scope, pipeline_services)
    seo_ev = [e for e in res["evidence"] if e.value == "SEO"]
    assert len(seo_ev) == 0


def test_generative_engine_optimization_produces_seo_evidence(marketing_scope, pipeline_services):
    content = "Lead our generative engine optimization strategy to improve brand presence across AI search engines."
    res = _run_pipeline("SEO Specialist", content, marketing_scope, pipeline_services)
    seo_ev = [e for e in res["evidence"] if e.value == "SEO"]
    assert len(seo_ev) == 1
    assert "SEO" in res["cap"].primary_matched


def test_contextual_geo_optimization_produces_seo_evidence(marketing_scope, pipeline_services):
    content = "Develop geo optimization and organic search tactics for generative LLM discovery."
    res = _run_pipeline("SEO Specialist", content, marketing_scope, pipeline_services)
    seo_ev = [e for e in res["evidence"] if e.value == "SEO"]
    assert len(seo_ev) == 1
    assert "SEO" in res["cap"].primary_matched


# =========================================================================
# 2. BOILERPLATE CONTAMINATION ISOLATION
# =========================================================================

def test_company_marketing_boilerplate_does_not_make_finance_job_marketing(marketing_scope, pipeline_services):
    content = """
    <p>Liftoff is a leading AI-powered performance marketing platform for the mobile app economy.
    Our solutions support mobile businesses worldwide.</p>
    <p><strong>Responsibilities:</strong></p>
    <ul>
    <li>Build monthly financial forecast models, variance analysis, and margin reconciliation.</li>
    <li>Support commercial sales leadership with contract pricing and FP&A models.</li>
    </ul>
    """
    res = _run_pipeline("Manager, Commercial Finance (Strategic Finance)", content, marketing_scope, pipeline_services)
    # Digital marketing should not be extracted from company overview line
    mkt_ev = [e for e in res["evidence"] if e.value in ("Digital Marketing", "AI Marketing")]
    assert len(mkt_ev) == 0, "Company overview boilerplate must not become job capability evidence"
    assert res["cap"].role_fit == RoleFitClassification.SUPPORT_FIT
    assert res["score"].overall_score <= 60.0
    assert res["rec"].recommendation == Recommendation.SKIP
    assert not res["is_queue_eligible"]


def test_boilerplate_rich_company_does_not_override_unrelated_job(marketing_scope, pipeline_services):
    content = """
    Company is a leading digital marketing, SEO, and marketing automation agency with WordPress sites.
    Responsibilities:
    Maintain office facilities, order kitchen supplies, and manage postal logistics.
    """
    res = _run_pipeline("Facilities Coordinator", content, marketing_scope, pipeline_services)
    assert res["cap"].role_fit == RoleFitClassification.SUPPORT_FIT
    assert res["rec"].recommendation == Recommendation.SKIP
    assert not res["is_queue_eligible"]


# =========================================================================
# 3. TITLE-FIRST ROLE IDENTITY: NON-MARKETING QUARANTINE
# =========================================================================

@pytest.mark.parametrize(
    "title",
    [
        "Benefits Operations Specialist - AMER",
        "Mobility Specialist - APAC",
        "Global Payroll Implementation Specialist EMEA/LATAM",
        "Lifecycle Specialist, Time and Attendance - AMER",
        "Coordinator, Payroll Client Services - APAC",
        "Coordinator, Payroll Client Services - EMEA",
        "Senior Manager, Sales - Account Management",
        "Senior Account Manager - EMEA",
        "Customer Success Manager",
    ],
)
def test_non_marketing_occupations_are_quarantined(title, marketing_scope, pipeline_services):
    content = (
        "Manage employee operations, workflows, automation, and assist with communication tools. "
        "At Remote we use geo ranges to consider geographic pay differentials."
    )
    res = _run_pipeline(title, content, marketing_scope, pipeline_services)
    assert res["cap"].role_fit == RoleFitClassification.SUPPORT_FIT
    assert not res["cap"].is_marketing_identity
    assert res["score"].overall_score <= 60.0
    assert res["score"].priority == PriorityTier.LOW
    assert res["rec"].recommendation == Recommendation.SKIP
    assert not res["is_queue_eligible"]


@pytest.mark.parametrize(
    ("title", "content"),
    [
        (
            "Senior Product Designer",
            "Design end-to-end user workflows, collaborate with growth marketing and analytics teams, "
            "optimize design systems, and assist with marketing landing page design using WordPress, HTML, and CSS.",
        ),
        (
            "UX Designer",
            "Conduct user research, design wireframes for AI platform interfaces, partner with SEO and content teams, "
            "and build interactive prototypes for web applications.",
        ),
        (
            "UX Researcher",
            "Lead qualitative user interviews, analyze platform usability metrics, support growth and marketing automation experiments.",
        ),
        (
            "Product Manager, Orchestrator",
            "Lead technical product backlog for workflow automation platform, coordinate cross-functional analytics, "
            "integrate AI services, and align with marketing ops on go-to-market release timelines.",
        ),
        (
            "Technical Product Manager",
            "Own API platform specifications, data pipelines, analytics architecture, and support growth initiatives.",
        ),
        (
            "Principal Product Manager",
            "Define multi-year platform roadmap, drive enterprise workflow automation, and collaborate with digital marketing leaders.",
        ),
    ],
)
def test_product_design_and_generic_pm_quarantine_against_body_keywords(
    title, content, marketing_scope, pipeline_services
):
    """
    Ensure Product Designer, UX Designer, and generic Product Manager roles cannot
    become CORE_FIT or APPLY even when job content contains marketing, automation,
    analytics, AI, platform, growth, WordPress, or SEO keywords.
    """
    res = _run_pipeline(title, content, marketing_scope, pipeline_services)
    assert res["cap"].role_fit == RoleFitClassification.SUPPORT_FIT
    assert not res["cap"].is_marketing_identity
    assert res["score"].overall_score <= 60.0
    assert res["score"].priority == PriorityTier.LOW
    assert res["rec"].recommendation == Recommendation.SKIP
    assert not res["is_queue_eligible"]



@pytest.mark.parametrize(
    "title",
    [
        "Senior Customer Engineer, Shenzhen",
        "Solution Lead",
        "Solutions Engineer",
        "Technical Implementation Lead",
    ],
)
def test_technical_solutions_roles_are_low_fit_technical(title, marketing_scope, pipeline_services):
    content = "Work on pre-sales technical customer implementations, Python automation, and client architectures."
    res = _run_pipeline(title, content, marketing_scope, pipeline_services)
    assert res["cap"].role_fit == RoleFitClassification.LOW_FIT_TECHNICAL
    assert not res["cap"].is_marketing_identity
    assert res["score"].overall_score <= 55.0
    assert res["rec"].recommendation == Recommendation.SKIP
    assert not res["is_queue_eligible"]


# =========================================================================
# 4. SYSTEMS ANALYST HYBRID ROLE
# =========================================================================

def test_business_systems_analyst_does_not_receive_unjustified_100_apply(marketing_scope, pipeline_services):
    content = (
        "Configure and administer HubSpot Marketing Hub, CRM automation workflows, "
        "and marketing technology integrations across enterprise business systems."
    )
    res = _run_pipeline("Business Systems Analyst", content, marketing_scope, pipeline_services)
    assert res["cap"].role_fit == RoleFitClassification.ADJACENT_FIT
    assert not res["cap"].is_marketing_identity
    # Capped at ADJACENT_FIT so cannot receive automatic 100/APPLY
    assert res["rec"].recommendation == Recommendation.REVIEW
    assert res["score"].overall_score < 100.0


# =========================================================================
# 5. POSITIVE REGRESSIONS: GENUINE MARKETING ROLES
# =========================================================================

@pytest.mark.parametrize(
    ("title", "content"),
    [
        ("GTM Product Manager - Marketing Operations", "Own GTM marketing technology, marketing automation, CRM, and lead workflows."),
        ("GTM Operations Specialist (f/m/d)", "Design and maintain marketing automation, HubSpot administration, and RevOps analytics."),
        ("Marketing Operations Manager", "Oversee marketing automation, CRM workflows, MarTech stack, and email campaigns."),
        ("Jr. Digital Media Public Relations Specialist", "Drive digital media outreach, digital marketing PR campaigns, and SEO link strategies."),
        ("Content Marketing Manager", "Lead content strategy, editorial roadmap, SEO copywriting, and organic audience acquisition."),
        ("Partner Marketing Manager", "Execute partner marketing operations, co-marketing campaigns, and marketing automation."),
        ("Senior Growth Marketing Manager (Subscriptions)", "Scale digital marketing campaigns, performance marketing funnels, and conversion rate optimization."),
        ("Events Marketing Manager", "Manage digital and field event marketing, webinars, demand generation, and marketing automation."),
        ("Performance Media Analyst", "Manage paid media advertising campaigns, performance marketing analytics, and search ad optimization."),
        ("Senior Product Manager - Growth", "Own growth marketing experiments, landing page optimization, programmatic SEO, and user acquisition funnels."),
    ],
)
def test_positive_marketing_roles_remain_eligible(title, content, marketing_scope, pipeline_services):
    res = _run_pipeline(title, content, marketing_scope, pipeline_services)
    assert res["cap"].role_fit in (RoleFitClassification.CORE_FIT, RoleFitClassification.ADJACENT_FIT)
    assert res["score"].overall_score >= 80.0
    assert res["score"].priority == PriorityTier.HIGH
    assert res["rec"].recommendation in (Recommendation.APPLY, Recommendation.REVIEW)
    assert res["is_queue_eligible"]


# =========================================================================
# 6. STAGE 7.2 PHASE-A2 ADJACENT / APPLY DECISION CONSISTENCY TESTS
# =========================================================================

def test_adjacent_marketing_role_cannot_receive_apply(marketing_scope, pipeline_services):
    """
    Verify that an ADJACENT_FIT marketing role (e.g. Partner Marketing Manager matching
    only secondary capabilities such as AI-Assisted Marketing Operations) is capped <= 88.0,
    cannot receive APPLY, and is strictly assigned REVIEW.
    """
    # Partner marketing role without primary capabilities
    content = (
        "As Partner Marketing Manager you will be responsible for co-marketing programs, "
        "partner activation strategies, and AI-assisted marketing operations with strategic partners."
    )
    res = _run_pipeline("Partner Marketing Manager", content, marketing_scope, pipeline_services)
    assert res["cap"].role_fit == RoleFitClassification.ADJACENT_FIT
    assert res["score"].overall_score <= 88.0
    assert res["rec"].recommendation == Recommendation.REVIEW
    assert res["rec"].recommendation != Recommendation.APPLY
    assert res["is_queue_eligible"]


def test_core_marketing_role_receives_apply_when_confident(marketing_scope, pipeline_services):
    """
    Verify that a genuine CORE_FIT marketing role matching primary capabilities
    (e.g. SEO, Digital Marketing, Marketing Automation) receives APPLY when confidence >= 0.80.
    """
    content = (
        "Lead our digital marketing campaigns, SEO strategy, organic search growth, "
        "and content strategy for B2B SaaS."
    )
    res = _run_pipeline("Content Marketing Manager", content, marketing_scope, pipeline_services)
    assert res["cap"].role_fit == RoleFitClassification.CORE_FIT
    assert res["score"].overall_score >= 90.0
    assert res["rec"].recommendation == Recommendation.APPLY
    assert res["is_queue_eligible"]


def test_product_marketing_manager_remains_genuine_marketing(marketing_scope, pipeline_services):
    """
    Ensure Product Marketing Manager is recognized as functional marketing and CORE_FIT
    when matching primary marketing capabilities.
    """
    content = "Own product positioning, competitive messaging, GTM launches, digital marketing campaigns, and content strategy."
    res = _run_pipeline("Product Marketing Manager", content, marketing_scope, pipeline_services)
    assert res["cap"].is_marketing_identity
    assert res["cap"].role_fit == RoleFitClassification.CORE_FIT
    assert res["rec"].recommendation == Recommendation.APPLY


def test_wwr_url_slug_title_recovery(pipeline_services, marketing_scope):
    """
    Ensure that a WWR document whose raw_content starts with bare HTML (no title header)
    successfully recovers its job title from the WWR source URL slug, correctly classifies
    as CORE_FIT, and receives a high score and review/apply recommendation.
    """
    extractor = pipeline_services["extractor"]
    doc = RawDocument(
        id=uuid4(),
        source=SourceType.COMPANY_WEBSITE,
        document_type="job_posting",
        raw_content=(
            '<img src="https://we-work-remotely.imgix.net/logos/logo.gif" />\n'
            '<p><strong>Headquarters:</strong> Los Angeles</p>\n'
            '<div><p>We are seeking a dynamic Growth Lead to drive user acquisition, '
            'digital marketing, conversion funnels, and marketing automation.</p></div>'
        ),
        source_url="https://weworkremotely.com/remote-jobs/forager-growth-lead",
    )
    evidence = extractor.extract(doc)
    title_ev = [e for e in evidence if e.category == EvidenceCategory.JOB_TITLE]
    assert len(title_ev) == 1
    assert title_ev[0].value == "Growth Lead"

    cap_res = classify_role_and_capabilities(
        job_title=title_ev[0].value,
        job_content=doc.raw_content,
        extracted_skills=[e.value for e in evidence if e.category.value in ("skill", "technology")],
    )
    assert cap_res.is_marketing_identity
    assert cap_res.role_fit == RoleFitClassification.CORE_FIT

