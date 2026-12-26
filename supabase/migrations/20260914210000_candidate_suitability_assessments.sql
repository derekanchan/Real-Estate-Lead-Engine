-- Migration: Stage B Candidate Suitability Assessments Schema
-- Phase 3B: Step 1 - Dedicated Candidate Suitability Persistence & Immutability

CREATE TABLE IF NOT EXISTS candidate_suitability_assessments (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    opportunity_id UUID NOT NULL REFERENCES opportunities(id) ON DELETE RESTRICT,
    candidate_profile_version TEXT NOT NULL,
    evaluator_version TEXT NOT NULL,
    assessment_schema_version INTEGER NOT NULL DEFAULT 1,
    suitability_score DOUBLE PRECISION NOT NULL,
    recommendation TEXT NOT NULL,
    confidence DOUBLE PRECISION NOT NULL,
    dimensions JSONB NOT NULL,
    badges JSONB NOT NULL DEFAULT '[]'::jsonb,
    critical_blockers JSONB NOT NULL DEFAULT '[]'::jsonb,
    review_reasons JSONB NOT NULL DEFAULT '[]'::jsonb,
    positive_highlights JSONB NOT NULL DEFAULT '[]'::jsonb,
    summary TEXT NOT NULL DEFAULT '',
    job_input_fingerprint TEXT NOT NULL,
    assessed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT chk_csa_score_range CHECK (
        suitability_score >= 0.0 AND suitability_score <= 100.0
    ),
    CONSTRAINT chk_csa_confidence_range CHECK (
        confidence >= 0.0 AND confidence <= 1.0
    ),
    CONSTRAINT chk_csa_recommendation CHECK (
        recommendation IN (
            'strong_fit',
            'good_fit',
            'review',
            'low_fit',
            'disqualified'
        )
    ),
    CONSTRAINT chk_csa_disqualified_zero_score CHECK (
        recommendation != 'disqualified' OR suitability_score = 0.0
    ),
    CONSTRAINT uq_csa_idempotency UNIQUE (
        opportunity_id,
        candidate_profile_version,
        evaluator_version,
        job_input_fingerprint
    )
);

-- Primary composite lookup index for parameterized current-assessment retrieval
CREATE INDEX IF NOT EXISTS idx_csa_current_lookup ON candidate_suitability_assessments (
    opportunity_id,
    candidate_profile_version,
    evaluator_version,
    assessed_at DESC,
    id DESC
);

-- Index for foreign key lookups by opportunity
CREATE INDEX IF NOT EXISTS idx_csa_opportunity_id ON candidate_suitability_assessments (opportunity_id);

-- Index for fingerprint lookup and staleness verification
CREATE INDEX IF NOT EXISTS idx_csa_fingerprint ON candidate_suitability_assessments (job_input_fingerprint);

-- Immutability enforcement trigger: prevents UPDATE and DELETE at database engine level
CREATE OR REPLACE FUNCTION trg_enforce_csa_immutable()
RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'candidate_suitability_assessments is append-only and physically immutable';
END;
$$ LANGUAGE plpgsql;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_trigger WHERE tgname = 'trg_csa_prevent_update_delete'
    ) THEN
        CREATE TRIGGER trg_csa_prevent_update_delete
        BEFORE UPDATE OR DELETE ON candidate_suitability_assessments
        FOR EACH ROW
        EXECUTE FUNCTION trg_enforce_csa_immutable();
    END IF;
END $$;

-- Privilege restrictions: revoke destructive permissions, grant SELECT and INSERT only
DO $$
BEGIN
    EXECUTE 'REVOKE UPDATE, DELETE ON candidate_suitability_assessments FROM authenticated, anon, public';
    EXECUTE 'GRANT SELECT, INSERT ON candidate_suitability_assessments TO authenticated, service_role';
EXCEPTION
    WHEN OTHERS THEN
        NULL;
END $$;
