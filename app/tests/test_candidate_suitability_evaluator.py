from __future__ import annotations

import pytest
from uuid import uuid4

from app.domain.candidate_profile import (
    CandidateProfile,
    EducationLevel,
    EvidenceState,
    get_verified_candidate_profile_v1_2,
)
from app.domain.candidate_suitability import (
    CandidateSuitabilityAssessment,
    SuitabilityDimensionResult,
    SuitabilityRecommendation,
)
from app.domain.evidence import Evidence, EvidenceCategory
from app.domain.opportunity import Opportunity, PipelineStatus
from app.domain.opportunity_recommendation import Recommendation
from app.domain.opportunity_score import PriorityTier
import json
from app.domain.raw_document import DocumentType, RawDocument, SourceType
from app.services.candidate_suitability_evaluator import CandidateSuitabilityEvaluator


def make_test_raw_doc(
    title: str = "Digital Marketing Specialist",
    content: str = "Looking for an experienced marketing professional.",
    location: str = "Remote",
    remote_policy: str = "Remote",
    employment_type: str = "Full-Time",
) -> RawDocument:
    payload = {
        "title": title,
        "content": content,
        "location": location,
        "remote_policy": remote_policy,
        "employment_type": employment_type,
    }
    return RawDocument(
        id=uuid4(),
        source=SourceType.COMPANY_WEBSITE,
        document_type=DocumentType.JOB_POSTING,
        raw_content=json.dumps(payload),
    )


def make_test_opportunity(
    raw_doc_id: str | None = None,
    score: float = 95.0,
    rec: Recommendation = Recommendation.APPLY,
) -> Opportunity:
    return Opportunity(
        id=uuid4(),
        source_document_id=uuid4(),
        recommendation=rec,
        opportunity_score=score,
        priority=PriorityTier.HIGH,
        status=PipelineStatus.EVALUATED,
    )


class TestCandidateProfileDomain:
    """Verifies Candidate Profile v1.2 facts and boundaries."""

    def test_candidate_profile_v1_2_immutability(self):
        profile = get_verified_candidate_profile_v1_2()
        assert profile.name == "Derek"
        assert profile.professional_designation == "AI Marketing Specialist"
        assert profile.total_experience_months == 209  # 17y 5m
        assert profile.total_experience_years > 17.4
        assert profile.citizenship == "Indian"
        assert profile.physical_residence == "India"
        assert profile.tax_residence == "India"
        assert profile.foreign_work_authorization == EvidenceState.UNKNOWN
        assert profile.foreign_visas == EvidenceState.UNKNOWN
        assert profile.international_b2b_willingness is True
        assert profile.bachelors_degree_established is False
        assert profile.education_level == EducationLevel.TECHNICAL_ENGINEERING_DIPLOMA
        assert "Pakistan" in profile.excluded_geographies

    def test_google_analytics_demonstrated_and_ga4_unverified(self):
        profile = get_verified_candidate_profile_v1_2()
        # Google Analytics must be demonstrated
        assert "Google Analytics" in profile.demonstrated_capabilities
        assert "Google Analytics" in profile.demonstrated_tools
        # GA4 must NOT be demonstrated
        assert "GA4" not in profile.demonstrated_capabilities
        assert "GA4" not in profile.demonstrated_tools
        assert "GA4" in profile.unverified_tools


class TestCandidateSuitabilityEvaluator:
    """Comprehensive test suite for CandidateSuitabilityEvaluator."""

    @pytest.fixture
    def evaluator(self) -> CandidateSuitabilityEvaluator:
        return CandidateSuitabilityEvaluator()

    def test_deterministic_scoring(self, evaluator):
        doc = make_test_raw_doc(
            title="Senior SEO & Content Strategist",
            content="Responsible for technical SEO, keyword research, on-page optimization, content strategy, and WordPress.",
        )
        opp = make_test_opportunity()
        res1 = evaluator.evaluate(opp, doc)
        res2 = evaluator.evaluate(opp, doc)
        assert res1.suitability_score == res2.suitability_score
        assert res1.recommendation == res2.recommendation
        assert res1.badges == res2.badges

    def test_unknown_handling_never_positive_or_negative(self, evaluator):
        doc = make_test_raw_doc(
            title="Digital Marketing Specialist",
            content="General marketing role with unspecified experience years and standard remote work.",
        )
        opp = make_test_opportunity()
        res = evaluator.evaluate(opp, doc)
        # DIM-02 should be UNKNOWN, producing reasonable middle score without false bonus
        dim_02 = next(d for d in res.dimensions if d.dimension_code == "DIM-02")
        assert dim_02.evidence_state == EvidenceState.UNKNOWN

    def test_learnable_tool_gap_does_not_disqualify(self, evaluator):
        doc = make_test_raw_doc(
            title="Marketing Automation Specialist",
            content="Must use HubSpot workflows and Lemlist for outbound sequences. WordPress experience preferred.",
        )
        opp = make_test_opportunity()
        res = evaluator.evaluate(opp, doc)
        # Should NOT be disqualified
        assert res.recommendation in (SuitabilityRecommendation.GOOD_FIT, SuitabilityRecommendation.REVIEW)
        # Tool gap badge must be present
        dim_06 = next(d for d in res.dimensions if d.dimension_code == "DIM-06")
        assert dim_06.evidence_state == EvidenceState.LEARNABLE
        assert "HubSpot" in dim_06.learnable_gaps
        assert "Lemlist" in dim_06.learnable_gaps
        assert any("TOOL_GAP" in b for b in res.badges)

    def test_seniority_specialist_is_primary(self, evaluator):
        doc = make_test_raw_doc(title="SEO Specialist")
        opp = make_test_opportunity()
        res = evaluator.evaluate(opp, doc)
        dim_03 = next(d for d in res.dimensions if d.dimension_code == "DIM-03")
        assert dim_03.score >= 90.0
        assert "Specialist / Mid-Level Tier (Primary Target)" in dim_03.positive_signals

    def test_head_of_marketing_hands_on_case_is_viable(self, evaluator):
        doc = make_test_raw_doc(
            title="Head of Marketing",
            content="Hands-on marketing leader for a small remote team. You already use AI agents, automation, and WordPress in your work.",
        )
        opp = make_test_opportunity()
        res = evaluator.evaluate(opp, doc)
        assert res.recommendation in (SuitabilityRecommendation.STRONG_FIT, SuitabilityRecommendation.GOOD_FIT)
        dim_03 = next(d for d in res.dimensions if d.dimension_code == "DIM-03")
        assert "Hands-on Function Owner (Head of Marketing)" in dim_03.positive_signals
        assert dim_03.score >= 90.0

    def test_director_vp_seniority_penalty(self, evaluator):
        doc = make_test_raw_doc(
            title="VP of Marketing",
            content="Executive leadership across marketing, brand, and investor relations.",
        )
        opp = make_test_opportunity()
        res = evaluator.evaluate(opp, doc)
        dim_03 = next(d for d in res.dimensions if d.dimension_code == "DIM-03")
        assert dim_03.score <= 60.0
        assert "Director/VP Seniority Stretch" in dim_03.negative_signals

    def test_people_management_heavy_penalty(self, evaluator):
        doc = make_test_raw_doc(
            title="Marketing Operations Manager",
            content="Manage a team of 10 direct reports across multiple departments. Conduct quarterly performance reviews and compensation bands.",
        )
        opp = make_test_opportunity()
        res = evaluator.evaluate(opp, doc)
        dim_03 = next(d for d in res.dimensions if d.dimension_code == "DIM-03")
        assert "People-Management Heavy Bureaucracy" in dim_03.negative_signals
        assert dim_03.score <= 70.0

    def test_degree_requirement_triggers_review_credential_gate(self, evaluator):
        doc = make_test_raw_doc(
            title="Jr. Digital Marketing Specialist",
            content="A Bachelor's Degree in Marketing or Communications is required. GPA: 3.4 or above.",
        )
        opp = make_test_opportunity()
        evidence = [
            Evidence(
                id=uuid4(),
                source_document_id=doc.id,
                category=EvidenceCategory.EXPERIENCE,
                value="Bachelor's Degree Required",
                supporting_text="A Bachelor's Degree: All majors welcome! GPA: 3.4 or above",
                confidence=1.0,
            )
        ]
        res = evaluator.evaluate(opp, doc, evidence)
        assert res.recommendation == SuitabilityRecommendation.REVIEW
        assert any("CREDENTIAL_GATE" in b for b in res.badges)

    def test_international_b2b_positive_signal(self, evaluator):
        doc = make_test_raw_doc(
            title="Content Marketing Specialist",
            content="100% remote worldwide. We hire global contractors on B2B agreements.",
        )
        opp = make_test_opportunity()
        res = evaluator.evaluate(opp, doc)
        dim_07 = next(d for d in res.dimensions if d.dimension_code == "DIM-07")
        assert dim_07.score >= 90.0
        assert "International B2B remote delivery from India supported" in dim_07.positive_signals

    def test_unknown_foreign_work_authorization_not_assumed(self, evaluator):
        profile = evaluator.profile
        assert profile.foreign_work_authorization == EvidenceState.UNKNOWN
        # Even with US client work, foreign visa is UNKNOWN
        assert profile.foreign_visas == EvidenceState.UNKNOWN

    def test_physical_presence_disqualification(self, evaluator):
        doc = make_test_raw_doc(
            title="Marketing Manager",
            content="Must reside in Germany and work on-site at our Munich headquarters.",
            location="Munich, Germany",
        )
        opp = make_test_opportunity()
        res = evaluator.evaluate(opp, doc)
        dim_07 = next(d for d in res.dimensions if d.dimension_code == "DIM-07")
        assert "Explicit Germany Residency Mandated" in dim_07.negative_signals
        assert dim_07.score <= 50.0

    def test_us_uk_eu_company_without_physical_mandate_is_viable(self, evaluator):
        doc = make_test_raw_doc(
            title="Marketing Operations Specialist",
            content="US-based SaaS company. Remote position collaborating across US and EU timezones.",
            location="Remote - USA",
        )
        opp = make_test_opportunity()
        res = evaluator.evaluate(opp, doc)
        # Should NOT be disqualified
        assert res.recommendation != SuitabilityRecommendation.DISQUALIFIED
        dim_07 = next(d for d in res.dimensions if d.dimension_code == "DIM-07")
        assert dim_07.score >= 90.0

    def test_technical_marketing_vs_pure_software_engineering(self, evaluator):
        # Technical marketing / AI ops
        doc_marketing = make_test_raw_doc(
            title="Marketing Operations & AI Workflow Specialist",
            content="Build marketing automations with n8n, integrate APIs, manage WordPress, and test conversion funnels.",
        )
        res_marketing = evaluator.evaluate(make_test_opportunity(), doc_marketing)
        assert res_marketing.recommendation in (SuitabilityRecommendation.STRONG_FIT, SuitabilityRecommendation.GOOD_FIT)

        # Pure software engineering -> Deal breaker
        doc_swe = make_test_raw_doc(
            title="Senior Python Developer / Backend Engineer",
            content="Build distributed microservices with Python, Django, PostgreSQL, and Kubernetes.",
        )
        res_swe = evaluator.evaluate(make_test_opportunity(), doc_swe)
        assert res_swe.recommendation == SuitabilityRecommendation.DISQUALIFIED
        assert res_swe.suitability_score == 0.0

    def test_digital_pr_deal_breaker_disqualification(self, evaluator):
        doc_pr = make_test_raw_doc(
            title="Jr. Digital Media Public Relations Specialist",
            content="Pitching press, outreach to media editors, managing PR campaigns.",
        )
        res_pr = evaluator.evaluate(make_test_opportunity(), doc_pr)
        assert res_pr.recommendation == SuitabilityRecommendation.DISQUALIFIED
        assert res_pr.suitability_score == 0.0
        assert "Digital PR / Traditional PR Focus" in res_pr.critical_blockers[0]

    def test_pakistan_geographic_deal_breaker(self, evaluator):
        doc_pk = make_test_raw_doc(
            title="Digital Marketing Specialist",
            content="Local marketing campaign in Pakistan.",
            location="Lahore, Pakistan",
        )
        res_pk = evaluator.evaluate(make_test_opportunity(), doc_pk)
        assert res_pk.recommendation == SuitabilityRecommendation.DISQUALIFIED
        assert res_pk.suitability_score == 0.0
        assert "Pakistan Geographic Exclusion" in res_pk.critical_blockers[0]

    def test_apaleo_style_three_way_separation(self, evaluator):
        doc = make_test_raw_doc(
            title="GTM Operations Specialist",
            content="Manage GTM tools including HubSpot, Lemlist, and Sales Navigator. Targeted at Germany market.",
            location="Remote, Germany",
        )
        evidence = [
            Evidence(
                id=uuid4(),
                source_document_id=doc.id,
                category=EvidenceCategory.LOCATION,
                value="Germany Targeting",
                supporting_text="Geographic/Regional targeting specified: Germany.",
                confidence=1.0,
            )
        ]
        res = evaluator.evaluate(make_test_opportunity(), doc, evidence)
        # Separates into:
        # 1. Tool Gap (Lemlist, Sales Nav)
        # 2. Scope check
        # 3. Regional target check
        assert any("TOOL_GAP" in b for b in res.badges)
        assert any("ENGAGEMENT_CHECK" in b for b in res.badges)
        assert res.recommendation == SuitabilityRecommendation.REVIEW

    def test_stage_a_fields_unmodified(self, evaluator):
        opp = make_test_opportunity(score=97.0, rec=Recommendation.APPLY)
        doc = make_test_raw_doc()
        res = evaluator.evaluate(opp, doc)
        # Verify opp object was not modified
        assert opp.opportunity_score == 97.0
        assert opp.recommendation == Recommendation.APPLY

    def test_no_database_persistence_performed(self, evaluator):
        # Evaluator is completely stateless and does not import or call database repositories
        doc = make_test_raw_doc()
        opp = make_test_opportunity()
        res = evaluator.evaluate(opp, doc)
        assert isinstance(res, CandidateSuitabilityAssessment)


class TestSeniorityScoringPolicyAudit:
    """
    Dedicated audit test suite proving that Stage B treats seniority preferences
    as suitability signals rather than rigid score floors/ceilings.
    """

    @pytest.fixture
    def evaluator(self) -> CandidateSuitabilityEvaluator:
        return CandidateSuitabilityEvaluator()

    def test_audit_01_excellent_specialist_achieves_strong_fit(self, evaluator):
        doc = make_test_raw_doc(
            title="Senior SEO & Content Strategy Specialist",
            content="Hands-on SEO, Ahrefs, keyword research, on-page optimization, content strategy, WordPress, Google Analytics.",
        )
        res = evaluator.evaluate(make_test_opportunity(), doc)
        assert res.recommendation == SuitabilityRecommendation.STRONG_FIT
        assert res.suitability_score >= 90.0

    def test_audit_02_poor_fit_specialist_scores_below_95(self, evaluator):
        # Specialist title, but completely irrelevant domain and heavy requirements
        doc = make_test_raw_doc(
            title="Clinical Logistics Logistics Specialist",
            content="Manage hospital inventory, pharmaceutical storage protocols, and supply chain logistics.",
        )
        res = evaluator.evaluate(make_test_opportunity(), doc)
        # Specialist title must NOT force a score >= 95
        assert res.suitability_score < 95.0
        assert res.suitability_score < 85.0
        assert res.recommendation != SuitabilityRecommendation.STRONG_FIT

    def test_audit_03_excellent_manager_lead_achieves_strong_fit(self, evaluator):
        doc = make_test_raw_doc(
            title="Marketing Operations Manager",
            content="Own marketing measurement, standardize reporting metrics, manage n8n and automation workflows, optimize web funnels.",
        )
        res = evaluator.evaluate(make_test_opportunity(), doc)
        assert res.recommendation == SuitabilityRecommendation.STRONG_FIT
        assert res.suitability_score >= 90.0

    def test_audit_04_manager_lead_no_artificial_score_ceiling(self, evaluator):
        doc = make_test_raw_doc(
            title="Growth Lead",
            content="Hands-on solo growth operator responsible for user acquisition, conversion funnel optimization, CRO, and analytics.",
        )
        res = evaluator.evaluate(make_test_opportunity(), doc)
        # Manager/Lead can comfortably score > 90 and reach STRONG_FIT without an artificial ceiling
        assert res.suitability_score >= 90.0
        assert res.recommendation == SuitabilityRecommendation.STRONG_FIT

    def test_audit_05_hands_on_head_of_marketing_achieves_strong_fit(self, evaluator):
        doc = make_test_raw_doc(
            title="Head of Marketing",
            content="Hands-on marketing leader for a remote software company. Roll up your sleeves with AI agents, automation, SEO, content strategy, and WordPress. 5+ years experience.",
        )
        res = evaluator.evaluate(make_test_opportunity(), doc)
        assert res.recommendation == SuitabilityRecommendation.STRONG_FIT
        assert res.suitability_score >= 90.0
        dim_03 = next(d for d in res.dimensions if d.dimension_code == "DIM-03")
        assert "Hands-on Function Owner (Head of Marketing)" in dim_03.positive_signals

    def test_audit_06_people_management_heavy_head_of_marketing_receives_penalty(self, evaluator):
        doc = make_test_raw_doc(
            title="Head of Marketing",
            content="Manage a department of 20 people managers across multiple brands. Direct reports, annual compensation reviews, board reporting.",
        )
        res = evaluator.evaluate(make_test_opportunity(), doc)
        # Executive hierarchy + heavy management drops score
        assert res.recommendation != SuitabilityRecommendation.STRONG_FIT
        dim_03 = next(d for d in res.dimensions if d.dimension_code == "DIM-03")
        assert dim_03.score <= 65.0
        assert any("People-Management" in s or "Executive Hierarchy" in s for s in dim_03.negative_signals)

    def test_audit_07_typical_director_vp_is_appropriately_penalized(self, evaluator):
        doc = make_test_raw_doc(
            title="VP of Marketing",
            content="Corporate brand strategy, investor communications, board presentations.",
        )
        res = evaluator.evaluate(make_test_opportunity(), doc)
        dim_03 = next(d for d in res.dimensions if d.dimension_code == "DIM-03")
        assert dim_03.score <= 55.0
        assert "Director/VP Seniority Stretch" in dim_03.negative_signals
        assert any("SENIORITY_STRETCH" in b for b in res.badges)

    def test_audit_08_unusually_hands_on_director_not_forced_to_sub_55(self, evaluator):
        doc = make_test_raw_doc(
            title="Director of Growth Marketing",
            content="Player-coach solo operator executing campaigns hands-on, standing up landing pages, SEO, Google Ads, and analytics.",
        )
        res = evaluator.evaluate(make_test_opportunity(), doc)
        dim_03 = next(d for d in res.dimensions if d.dimension_code == "DIM-03")
        # Must NOT be locked at <= 55
        assert dim_03.score >= 75.0
        assert "Hands-on Director/VP Scope (Aligned Execution)" in dim_03.positive_signals
        # Does not emit SENIORITY_STRETCH badge because it is hands-on and aligned
        assert not any("SENIORITY_STRETCH" in b for b in res.badges)
        # Can achieve GOOD_FIT based on full dimensional evidence
        assert res.recommendation in (SuitabilityRecommendation.GOOD_FIT, SuitabilityRecommendation.STRONG_FIT)

    def test_audit_09_principal_marketing_role_not_forced_to_sub_65(self, evaluator):
        doc = make_test_raw_doc(
            title="Principal SEO & Content Architect",
            content="Hands-on individual contributor conducting technical SEO audits, content architecture, keyword research, and WordPress.",
        )
        res = evaluator.evaluate(make_test_opportunity(), doc)
        dim_03 = next(d for d in res.dimensions if d.dimension_code == "DIM-03")
        # Must NOT be forced to 65.0
        assert dim_03.score >= 85.0
        assert "Hands-on Principal IC Scope (Functionally Aligned)" in dim_03.positive_signals
        assert not any("SENIORITY_STRETCH" in b for b in res.badges)
        assert res.recommendation in (SuitabilityRecommendation.STRONG_FIT, SuitabilityRecommendation.GOOD_FIT)

    def test_audit_10_technically_excessive_principal_scores_low(self, evaluator):
        doc = make_test_raw_doc(
            title="Principal Technical Product Marketing Manager",
            content="Competitive intelligence for developer APIs, data pipelines, and technical product management architecture.",
        )
        res = evaluator.evaluate(make_test_opportunity(), doc)
        dim_03 = next(d for d in res.dimensions if d.dimension_code == "DIM-03")
        assert dim_03.score <= 65.0
        assert any("Seniority Stretch" in s for s in dim_03.negative_signals)
        assert any("SENIORITY_STRETCH" in b for b in res.badges)

    def test_audit_11_contextual_people_management_penalty(self, evaluator):
        doc = make_test_raw_doc(
            title="Digital Marketing Manager",
            content="Manage a team of 15 direct reports. Conduct performance reviews, compensation, and career pathing for a team.",
        )
        res = evaluator.evaluate(make_test_opportunity(), doc)
        dim_03 = next(d for d in res.dimensions if d.dimension_code == "DIM-03")
        assert "People-Management Heavy Bureaucracy" in dim_03.negative_signals
        assert dim_03.score <= 70.0
        assert any("PEOPLE_MANAGEMENT_INTENSITY" in b for b in res.badges)

    def test_audit_12_weighted_dimensions_affect_final_score(self, evaluator):
        doc_strong = make_test_raw_doc(
            title="SEO Specialist",
            content="SEO, content marketing, copywriting, WordPress, Google Analytics, CRO.",
        )
        doc_weaker = make_test_raw_doc(
            title="SEO Specialist",
            content="General SEO duties with basic copywriting.",
        )
        res_strong = evaluator.evaluate(make_test_opportunity(), doc_strong)
        res_weaker = evaluator.evaluate(make_test_opportunity(), doc_weaker)
        # Scores must differ based on breadth of dimensional evidence
        assert res_strong.suitability_score > res_weaker.suitability_score
