import pytest
from app.domain.application_scope import ApplicationScope
from app.domain.capability_profile import (
    RoleFitClassification,
    classify_role_and_capabilities,
)
from app.domain.raw_document import DocumentType, RawDocument, SourceType
from app.domain.opportunity_recommendation import Recommendation
from app.services.application_scope_evaluator import DeterministicApplicationScopeEvaluator
from app.services.job_evidence_extractor import JobEvidenceExtractor
from app.services.opportunity_scoring import OpportunityScoringService
from app.services.opportunity_recommendation import OpportunityRecommendationService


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


def _evaluate_job(title: str, content: str, scope, extractor, evaluator, scoring_service, recommendation_service):
    raw_doc = RawDocument(
        source=SourceType.MANUAL,
        document_type=DocumentType.JOB_POSTING,
        raw_content=f"Job Title: {title}\n{content}",
    )
    evidence = extractor.extract(raw_doc)
    det_result = evaluator.evaluate(scope, evidence)
    score_result = scoring_service.score(scope, det_result, evidence=evidence)
    rec_result = recommendation_service.recommend(scope, det_result, score_result, evidence=evidence)

    skills = [e.value for e in evidence if e.category.value in ("skill", "technology")]
    cap_result = classify_role_and_capabilities(
        job_title=title,
        job_content=content,
        extracted_skills=skills,
        is_disqualified=(det_result.status.value == "disqualified"),
    )
    return score_result, cap_result, rec_result


# --- Core Marketing Capabilities (CORE_FIT / ADJACENT_FIT >= 80 - 95+) ---

def test_case_1_seo_manager_python_automation(personalized_scope, extractor, evaluator, scoring_service, recommendation_service):
    title = "SEO Manager — Python Automation"
    content = "Lead SEO and search strategy using Python scripting and workflow automation for technical SEO."
    score_result, cap_result, rec_result = _evaluate_job(title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service)

    assert cap_result.role_fit == RoleFitClassification.CORE_FIT
    assert score_result.overall_score >= 90.0


def test_case_2_ai_marketing_automation_specialist(personalized_scope, extractor, evaluator, scoring_service, recommendation_service):
    title = "AI Marketing & Automation Specialist"
    content = "Drive AI marketing campaigns, generative AI content workflows, and marketing automation systems."
    score_result, cap_result, rec_result = _evaluate_job(title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service)

    assert cap_result.role_fit == RoleFitClassification.CORE_FIT
    assert score_result.overall_score >= 90.0


def test_case_3_digital_marketing_manager_seo_wordpress(personalized_scope, extractor, evaluator, scoring_service, recommendation_service):
    title = "Digital Marketing Manager — SEO & WordPress"
    content = "Oversee digital marketing, organic search SEO strategy, and WordPress website management."
    score_result, cap_result, rec_result = _evaluate_job(title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service)

    assert cap_result.role_fit == RoleFitClassification.CORE_FIT
    assert score_result.overall_score >= 90.0


def test_case_4_content_marketing_manager_ai_content(personalized_scope, extractor, evaluator, scoring_service, recommendation_service):
    title = "Content Marketing Manager — AI Content"
    content = "Lead content strategy, editorial calendar, and AI content creation for organic growth."
    score_result, cap_result, rec_result = _evaluate_job(title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service)

    assert cap_result.role_fit in (RoleFitClassification.ADJACENT_FIT, RoleFitClassification.CORE_FIT)
    assert score_result.overall_score >= 80.0


def test_case_5_wordpress_seo_specialist_html_css(personalized_scope, extractor, evaluator, scoring_service, recommendation_service):
    title = "WordPress SEO Specialist — HTML/CSS"
    content = "Manage WordPress site content, technical SEO optimization, and HTML/CSS styling."
    score_result, cap_result, rec_result = _evaluate_job(title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service)

    assert cap_result.role_fit in (RoleFitClassification.CORE_FIT, RoleFitClassification.ADJACENT_FIT)
    assert score_result.overall_score >= 85.0


def test_case_6_marketing_automation_specialist_python(personalized_scope, extractor, evaluator, scoring_service, recommendation_service):
    title = "Marketing Automation Specialist — Python"
    content = "Build CRM automation workflows, lead scoring systems, and Python automation scripts."
    score_result, cap_result, rec_result = _evaluate_job(title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service)

    assert cap_result.role_fit == RoleFitClassification.CORE_FIT
    assert score_result.overall_score >= 85.0


# --- Strict SUPPORT_FIT & Technical Role Gate Refinement Tests (Capped <= 60.0) ---

def test_case_7_technical_writer_python(personalized_scope, extractor, evaluator, scoring_service, recommendation_service):
    title = "Technical Writer — Developer Documentation"
    content = "Write comprehensive API guides and SDK documentation with Python code snippets."
    score_result, cap_result, rec_result = _evaluate_job(title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service)

    assert len(cap_result.primary_matched) == 0
    assert len(cap_result.secondary_matched) == 0
    assert "Python" in cap_result.technical_support_matched
    assert cap_result.role_fit == RoleFitClassification.SUPPORT_FIT
    assert score_result.overall_score <= 60.0


def test_case_8_solutions_architect_python(personalized_scope, extractor, evaluator, scoring_service, recommendation_service):
    title = "Solutions Architect — Enterprise Systems"
    content = "Design enterprise integration architectures with Python scripts and REST APIs."
    score_result, cap_result, rec_result = _evaluate_job(title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service)

    assert len(cap_result.primary_matched) == 0
    assert len(cap_result.secondary_matched) == 0
    assert score_result.overall_score <= 60.0


def test_case_9_product_manager_infrastructure(personalized_scope, extractor, evaluator, scoring_service, recommendation_service):
    title = "Product Manager — Cloud Infrastructure"
    content = "Lead product roadmap for enterprise cloud platform and container services."
    score_result, cap_result, rec_result = _evaluate_job(title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service)

    assert len(cap_result.primary_matched) == 0
    assert len(cap_result.secondary_matched) == 0
    assert cap_result.role_fit == RoleFitClassification.SUPPORT_FIT
    assert score_result.overall_score <= 60.0


def test_case_10_product_designer_dashboard(personalized_scope, extractor, evaluator, scoring_service, recommendation_service):
    title = "Product Designer — Developer Dashboard"
    content = "Design UI and UX workflows for developer portal and dashboard analytics."
    score_result, cap_result, rec_result = _evaluate_job(title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service)

    assert len(cap_result.primary_matched) == 0
    assert len(cap_result.secondary_matched) == 0
    assert cap_result.role_fit == RoleFitClassification.SUPPORT_FIT
    assert score_result.overall_score <= 60.0


def test_case_11_security_engineer_cloud(personalized_scope, extractor, evaluator, scoring_service, recommendation_service):
    title = "Security Engineer — Cloud Infrastructure"
    content = "Implement automated cloud security scanning and Python vulnerability audit scripts."
    score_result, cap_result, rec_result = _evaluate_job(title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service)

    assert cap_result.role_fit == RoleFitClassification.LOW_FIT_TECHNICAL
    assert score_result.overall_score <= 55.0


def test_case_12_support_engineer_python(personalized_scope, extractor, evaluator, scoring_service, recommendation_service):
    title = "Support Engineer — Tier 3 Technical"
    content = "Troubleshoot customer webhook delivery issues and write Python reproduction scripts."
    score_result, cap_result, rec_result = _evaluate_job(title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service)

    assert cap_result.role_fit == RoleFitClassification.LOW_FIT_TECHNICAL
    assert score_result.overall_score <= 55.0


# --- Pure Software Engineering Roles (LOW_FIT_TECHNICAL < 60) ---

def test_case_13_python_backend_engineer_fastapi(personalized_scope, extractor, evaluator, scoring_service, recommendation_service):
    title = "Python Backend Engineer — FastAPI"
    content = "Develop high-throughput REST APIs and distributed backend services using Python and FastAPI."
    score_result, cap_result, rec_result = _evaluate_job(title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service)

    assert cap_result.role_fit == RoleFitClassification.LOW_FIT_TECHNICAL
    assert score_result.overall_score < 60.0


def test_case_14_senior_software_engineer_python(personalized_scope, extractor, evaluator, scoring_service, recommendation_service):
    title = "Senior Software Engineer — Python"
    content = "Design and implement core scalable software systems using Python, Linux, and cloud platforms."
    score_result, cap_result, rec_result = _evaluate_job(title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service)

    assert cap_result.role_fit == RoleFitClassification.LOW_FIT_TECHNICAL
    assert score_result.overall_score < 60.0


def test_case_15_frontend_engineer_react_javascript(personalized_scope, extractor, evaluator, scoring_service, recommendation_service):
    title = "Frontend Engineer — React/JavaScript"
    content = "Build complex web applications and modern user interfaces with React, JavaScript, and CSS."
    score_result, cap_result, rec_result = _evaluate_job(title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service)

    assert cap_result.role_fit == RoleFitClassification.LOW_FIT_TECHNICAL
    assert score_result.overall_score < 60.0


# --- Disqualified Roles (DISQUALIFIED == 0.0 & SKIP) ---

def test_case_16_account_executive(personalized_scope, extractor, evaluator, scoring_service, recommendation_service):
    title = "Account Executive"
    content = "Direct sales closing and outbound prospect hunting with fast-growing enterprise accounts."
    score_result, cap_result, rec_result = _evaluate_job(title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service)

    assert cap_result.role_fit == RoleFitClassification.DISQUALIFIED
    assert score_result.overall_score == 0.0
    assert rec_result.recommendation == Recommendation.SKIP


def test_case_17_corporate_counsel(personalized_scope, extractor, evaluator, scoring_service, recommendation_service):
    title = "Corporate Counsel"
    content = "Draft and negotiate enterprise commercial contracts, SaaS agreements, and compliance terms."
    score_result, cap_result, rec_result = _evaluate_job(title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service)

    assert cap_result.role_fit == RoleFitClassification.DISQUALIFIED
    assert score_result.overall_score == 0.0
    assert rec_result.recommendation == Recommendation.SKIP


def test_case_18_sales_operations_specialist(personalized_scope, extractor, evaluator, scoring_service, recommendation_service):
    title = "Sales Operations Specialist"
    content = "Manage sales pipelines, CRM data hygiene, and sales team commission tracking."
    score_result, cap_result, rec_result = _evaluate_job(title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service)

    assert cap_result.role_fit == RoleFitClassification.DISQUALIFIED
    assert score_result.overall_score == 0.0
    assert rec_result.recommendation == Recommendation.SKIP


# --- Phase 1G.1 Regression Tests: Engineering + Marketing Product Tokens (LOW_FIT_TECHNICAL <= 55.0) ---

def test_phase1g1_software_engineer_seo_platform(personalized_scope, extractor, evaluator, scoring_service, recommendation_service):
    title = "Software Engineer — SEO Platform"
    content = "Build crawling, data ingestion, and indexing engines for our SEO software platform in Python."
    score_result, cap_result, rec_result = _evaluate_job(title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service)

    assert cap_result.role_fit == RoleFitClassification.LOW_FIT_TECHNICAL
    assert score_result.overall_score <= 55.0


def test_phase1g1_backend_engineer_ai_marketing_saas(personalized_scope, extractor, evaluator, scoring_service, recommendation_service):
    title = "Backend Engineer — AI Marketing SaaS"
    content = "Develop distributed APIs and microservices for our AI marketing automation SaaS product in Python."
    score_result, cap_result, rec_result = _evaluate_job(title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service)

    assert cap_result.role_fit == RoleFitClassification.LOW_FIT_TECHNICAL
    assert score_result.overall_score <= 55.0


def test_phase1g1_python_developer_seo_tools(personalized_scope, extractor, evaluator, scoring_service, recommendation_service):
    title = "Python Developer — SEO Tools"
    content = "Develop REST APIs and database models for our SEO analysis software tools in Python."
    score_result, cap_result, rec_result = _evaluate_job(title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service)

    assert cap_result.role_fit == RoleFitClassification.LOW_FIT_TECHNICAL
    assert score_result.overall_score <= 55.0


def test_phase1g1_full_stack_engineer_marketing_automation_platform(personalized_scope, extractor, evaluator, scoring_service, recommendation_service):
    title = "Full Stack Engineer — Marketing Automation Platform"
    content = "Develop full-stack web applications for our marketing automation platform in Python and JavaScript."
    score_result, cap_result, rec_result = _evaluate_job(title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service)

    assert cap_result.role_fit == RoleFitClassification.LOW_FIT_TECHNICAL
    assert score_result.overall_score <= 55.0


def test_phase1g1_frontend_engineer_digital_marketing_dashboard(personalized_scope, extractor, evaluator, scoring_service, recommendation_service):
    title = "Frontend Engineer — Digital Marketing Dashboard"
    content = "Build interactive analytics charts and web dashboards for our digital marketing dashboard in React and JavaScript."
    score_result, cap_result, rec_result = _evaluate_job(title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service)

    assert cap_result.role_fit == RoleFitClassification.LOW_FIT_TECHNICAL
    assert score_result.overall_score <= 55.0


def test_phase1g1_software_engineer_ai_marketing_infrastructure(personalized_scope, extractor, evaluator, scoring_service, recommendation_service):
    title = "Software Engineer — AI Marketing Infrastructure"
    content = "Build distributed backend queues and cloud infrastructure for our AI marketing platform in Python."
    score_result, cap_result, rec_result = _evaluate_job(title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service)

    assert cap_result.role_fit == RoleFitClassification.LOW_FIT_TECHNICAL
    assert score_result.overall_score <= 55.0


def test_phase1g1_backend_engineer_wordpress_platform(personalized_scope, extractor, evaluator, scoring_service, recommendation_service):
    title = "Backend Engineer — WordPress Platform"
    content = "Develop custom WordPress platform plugins, REST endpoints, and backend PHP/Python services."
    score_result, cap_result, rec_result = _evaluate_job(title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service)

    assert cap_result.role_fit == RoleFitClassification.LOW_FIT_TECHNICAL
    assert score_result.overall_score <= 55.0


def test_phase1g1_wordpress_developer(personalized_scope, extractor, evaluator, scoring_service, recommendation_service):
    title = "WordPress Developer"
    content = "Develop custom WordPress platform plugins, PHP REST endpoints, and themes."
    score_result, cap_result, rec_result = _evaluate_job(title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service)

    assert cap_result.role_fit == RoleFitClassification.LOW_FIT_TECHNICAL
    assert score_result.overall_score <= 55.0


def test_phase1g1_seo_platform_developer(personalized_scope, extractor, evaluator, scoring_service, recommendation_service):
    title = "SEO Platform Developer"
    content = "Build web applications and data ingestion tools for our SEO analytics platform."
    score_result, cap_result, rec_result = _evaluate_job(title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service)

    assert cap_result.role_fit == RoleFitClassification.LOW_FIT_TECHNICAL
    assert score_result.overall_score <= 55.0


def test_phase1g1_ai_marketing_engineer(personalized_scope, extractor, evaluator, scoring_service, recommendation_service):
    title = "AI Marketing Engineer"
    content = "Develop machine learning microservices and APIs for our AI marketing software."
    score_result, cap_result, rec_result = _evaluate_job(title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service)

    assert cap_result.role_fit == RoleFitClassification.LOW_FIT_TECHNICAL
    assert score_result.overall_score <= 55.0


# --- Phase 1G.1 Description-Level Terminology Isolation Tests (LOW_FIT_TECHNICAL <= 55.0) ---

def test_phase1g1_senior_backend_engineer_seo_in_description(personalized_scope, extractor, evaluator, scoring_service, recommendation_service):
    title = "Senior Backend Engineer"
    content = "Build backend systems, data pipelines, and indexing engines for an SEO analytics platform in Python."
    score_result, cap_result, rec_result = _evaluate_job(title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service)

    assert cap_result.role_fit == RoleFitClassification.LOW_FIT_TECHNICAL
    assert score_result.overall_score <= 55.0


def test_phase1g1_software_engineer_marketing_automation_in_description(personalized_scope, extractor, evaluator, scoring_service, recommendation_service):
    title = "Software Engineer"
    content = "Develop APIs and high-throughput services powering our digital marketing automation product."
    score_result, cap_result, rec_result = _evaluate_job(title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service)

    assert cap_result.role_fit == RoleFitClassification.LOW_FIT_TECHNICAL
    assert score_result.overall_score <= 55.0


def test_phase1g1_python_engineer_ai_marketing_in_description(personalized_scope, extractor, evaluator, scoring_service, recommendation_service):
    title = "Python Engineer"
    content = "Build cloud infrastructure and microservices for our AI marketing SaaS product."
    score_result, cap_result, rec_result = _evaluate_job(title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service)

    assert cap_result.role_fit == RoleFitClassification.LOW_FIT_TECHNICAL
    assert score_result.overall_score <= 55.0


# --- Phase 1G.1 Modern SEO / Search / MarTech Terminology Tests (CORE_FIT >= 80.0 - 90.0+) ---

def test_phase1g1_geo_specialist(personalized_scope, extractor, evaluator, scoring_service, recommendation_service):
    title = "GEO Specialist"
    content = "Lead Generative Engine Optimization initiatives, optimizing brand visibility in AI answer engines."
    score_result, cap_result, rec_result = _evaluate_job(title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service)

    assert cap_result.role_fit == RoleFitClassification.CORE_FIT
    assert "SEO" in cap_result.primary_matched
    assert score_result.overall_score >= 80.0


def test_phase1g1_generative_engine_optimization_specialist(personalized_scope, extractor, evaluator, scoring_service, recommendation_service):
    title = "Generative Engine Optimization Specialist"
    content = "Manage Generative Engine Optimization campaigns to maximize visibility across AI search engines."
    score_result, cap_result, rec_result = _evaluate_job(title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service)

    assert cap_result.role_fit == RoleFitClassification.CORE_FIT
    assert "SEO" in cap_result.primary_matched
    assert score_result.overall_score >= 80.0


def test_phase1g1_ai_search_optimization_specialist(personalized_scope, extractor, evaluator, scoring_service, recommendation_service):
    title = "AI Search Optimization Specialist"
    content = "Lead AI search optimization team, tracking generative search citations and organic visibility."
    score_result, cap_result, rec_result = _evaluate_job(title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service)

    assert cap_result.role_fit == RoleFitClassification.CORE_FIT
    assert "SEO" in cap_result.primary_matched
    assert score_result.overall_score >= 80.0


def test_phase1g1_martech_specialist(personalized_scope, extractor, evaluator, scoring_service, recommendation_service):
    title = "MarTech Specialist"
    content = "Administer MarTech stack, tag management, CRM data hygiene, and campaign operations."
    score_result, cap_result, rec_result = _evaluate_job(title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service)

    assert cap_result.role_fit == RoleFitClassification.CORE_FIT
    assert "Marketing Automation" in cap_result.primary_matched
    assert score_result.overall_score >= 80.0


def test_phase1g1_marketing_technology_specialist(personalized_scope, extractor, evaluator, scoring_service, recommendation_service):
    title = "Marketing Technology Specialist"
    content = "Oversee marketing technology platforms, integration workflows, and analytics tracking."
    score_result, cap_result, rec_result = _evaluate_job(title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service)

    assert cap_result.role_fit == RoleFitClassification.CORE_FIT
    assert "Marketing Automation" in cap_result.primary_matched
    assert score_result.overall_score >= 80.0


# --- Phase 1G.4 Edge-Case Boundary Refinement Tests (LOW_FIT_TECHNICAL <= 55.0 & Control CORE_FIT >= 85.0) ---

def test_phase1g4_marketing_technology_engineer(personalized_scope, extractor, evaluator, scoring_service, recommendation_service):
    title = "Marketing Technology Engineer"
    content = "Build and maintain integrations and data pipelines for our marketing technology stack in Python."
    score_result, cap_result, rec_result = _evaluate_job(title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service)

    assert cap_result.role_fit == RoleFitClassification.LOW_FIT_TECHNICAL
    assert score_result.overall_score <= 55.0


def test_phase1g4_senior_marketing_technology_engineer(personalized_scope, extractor, evaluator, scoring_service, recommendation_service):
    title = "Senior Marketing Technology Engineer"
    content = "Lead software development for our enterprise marketing technology automation platform in Python."
    score_result, cap_result, rec_result = _evaluate_job(title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service)

    assert cap_result.role_fit == RoleFitClassification.LOW_FIT_TECHNICAL
    assert score_result.overall_score <= 55.0


def test_phase1g4_marketing_technology_developer(personalized_scope, extractor, evaluator, scoring_service, recommendation_service):
    title = "Marketing Technology Developer"
    content = "Develop web applications and API connectors for our marketing technology software."
    score_result, cap_result, rec_result = _evaluate_job(title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service)

    assert cap_result.role_fit == RoleFitClassification.LOW_FIT_TECHNICAL
    assert score_result.overall_score <= 55.0


def test_phase1g4_ai_marketing_developer(personalized_scope, extractor, evaluator, scoring_service, recommendation_service):
    title = "AI Marketing Developer"
    content = "Build AI marketing SaaS tools, backend services, and automation scripts."
    score_result, cap_result, rec_result = _evaluate_job(title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service)

    assert cap_result.role_fit == RoleFitClassification.LOW_FIT_TECHNICAL
    assert score_result.overall_score <= 55.0


def test_phase1g4_digital_marketing_developer(personalized_scope, extractor, evaluator, scoring_service, recommendation_service):
    title = "Digital Marketing Developer"
    content = "Develop custom web tools and landing page applications for digital marketing software in JavaScript."
    score_result, cap_result, rec_result = _evaluate_job(title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service)

    assert cap_result.role_fit == RoleFitClassification.LOW_FIT_TECHNICAL
    assert score_result.overall_score <= 55.0


def test_phase1g4_developer_delimited_marketing_technology(personalized_scope, extractor, evaluator, scoring_service, recommendation_service):
    title = "Developer — Marketing Technology"
    content = "Build custom software integrations and web services for our marketing technology platform."
    score_result, cap_result, rec_result = _evaluate_job(title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service)

    assert cap_result.role_fit == RoleFitClassification.LOW_FIT_TECHNICAL
    assert score_result.overall_score <= 55.0


def test_phase1g4_developer_delimited_seo(personalized_scope, extractor, evaluator, scoring_service, recommendation_service):
    title = "Developer — SEO"
    content = "Develop crawling and indexing software for our SEO analytics platform in Python."
    score_result, cap_result, rec_result = _evaluate_job(title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service)

    assert cap_result.role_fit == RoleFitClassification.LOW_FIT_TECHNICAL
    assert score_result.overall_score <= 55.0


def test_phase1g4_developer_delimited_martech(personalized_scope, extractor, evaluator, scoring_service, recommendation_service):
    title = "Developer — MarTech"
    content = "Develop backend APIs and database schemas for our MarTech cloud SaaS."
    score_result, cap_result, rec_result = _evaluate_job(title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service)

    assert cap_result.role_fit == RoleFitClassification.LOW_FIT_TECHNICAL
    assert score_result.overall_score <= 55.0


def test_phase1g4_developer_delimited_wordpress(personalized_scope, extractor, evaluator, scoring_service, recommendation_service):
    title = "Developer — WordPress"
    content = "Develop custom WordPress platform plugins, backend services, and PHP/Python REST endpoints."
    score_result, cap_result, rec_result = _evaluate_job(title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service)

    assert cap_result.role_fit == RoleFitClassification.LOW_FIT_TECHNICAL
    assert score_result.overall_score <= 55.0


def test_phase1g4_developer_delimited_aeo(personalized_scope, extractor, evaluator, scoring_service, recommendation_service):
    title = "Developer — AEO"
    content = "Build answer engine optimization software tools and LLM data pipelines."
    score_result, cap_result, rec_result = _evaluate_job(title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service)

    assert cap_result.role_fit == RoleFitClassification.LOW_FIT_TECHNICAL
    assert score_result.overall_score <= 55.0


def test_phase1g4_seo_architect(personalized_scope, extractor, evaluator, scoring_service, recommendation_service):
    title = "SEO Architect"
    content = "Design enterprise architecture for our global SEO platform and data pipelines."
    score_result, cap_result, rec_result = _evaluate_job(title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service)

    assert cap_result.role_fit == RoleFitClassification.LOW_FIT_TECHNICAL
    assert score_result.overall_score <= 55.0


def test_phase1g4_martech_architect(personalized_scope, extractor, evaluator, scoring_service, recommendation_service):
    title = "MarTech Architect"
    content = "Design software architecture for our enterprise MarTech integration platform."
    score_result, cap_result, rec_result = _evaluate_job(title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service)

    assert cap_result.role_fit == RoleFitClassification.LOW_FIT_TECHNICAL
    assert score_result.overall_score <= 55.0


def test_phase1g4_marketing_technology_manager_control(personalized_scope, extractor, evaluator, scoring_service, recommendation_service):
    title = "Marketing Technology Manager"
    content = "Lead digital marketing technology strategy, CRM automation, and marketing stack operations."
    score_result, cap_result, rec_result = _evaluate_job(title, content, personalized_scope, extractor, evaluator, scoring_service, recommendation_service)

    assert cap_result.role_fit == RoleFitClassification.CORE_FIT
    assert "Marketing Automation" in cap_result.primary_matched
    assert score_result.overall_score >= 85.0


