-- Migration: Human Opportunity Review and Decision Persistence Schema
-- Phase 4B.1: Dedicated Human Review & Decision Persistence Layer

CREATE TABLE IF NOT EXISTS human_opportunity_reviews (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    opportunity_id UUID NOT NULL REFERENCES opportunities(id) ON DELETE RESTRICT,
    decision TEXT NOT NULL,
    sub_status TEXT NOT NULL,
    decision_reason TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    reviewer_identity TEXT NOT NULL DEFAULT 'operator',
    stage_a_recommendation_snapshot TEXT NOT NULL,
    stage_a_score_snapshot DOUBLE PRECISION NOT NULL,
    stage_b_recommendation_snapshot TEXT NOT NULL,
    stage_b_suitability_score_snapshot DOUBLE PRECISION NOT NULL,
    candidate_profile_version TEXT NOT NULL,
    evaluator_version TEXT NOT NULL,
    job_input_fingerprint TEXT NOT NULL,
    decided_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT chk_hor_decision CHECK (
        decision IN ('yes', 'maybe', 'no')
    ),
    CONSTRAINT chk_hor_decision_sub_status CHECK (
        (decision = 'yes' AND sub_status IN ('ready_for_tailoring')) OR
        (decision = 'maybe' AND sub_status IN ('needs_info', 'deferred')) OR
        (decision = 'no' AND sub_status IN ('rejected_compensation', 'rejected_credential', 'rejected_deal_breaker', 'rejected_other'))
    ),
    CONSTRAINT chk_hor_stage_a_score CHECK (
        stage_a_score_snapshot >= 0.0 AND stage_a_score_snapshot <= 100.0
    ),
    CONSTRAINT chk_hor_stage_b_score CHECK (
        stage_b_suitability_score_snapshot >= 0.0 AND stage_b_suitability_score_snapshot <= 100.0
    ),
    CONSTRAINT chk_hor_fingerprint_len CHECK (
        length(job_input_fingerprint) = 64
    )
);

-- Primary composite lookup index for latest-decision retrieval
CREATE INDEX IF NOT EXISTS idx_hor_opportunity_latest ON human_opportunity_reviews (
    opportunity_id,
    decided_at DESC,
    id DESC
);

-- Foreign key lookup index
CREATE INDEX IF NOT EXISTS idx_hor_opportunity_id ON human_opportunity_reviews (opportunity_id);

-- Fingerprint lookup index for staleness and trace audits
CREATE INDEX IF NOT EXISTS idx_hor_fingerprint ON human_opportunity_reviews (job_input_fingerprint);

-- Decision / sub_status index for reviewer filtering
CREATE INDEX IF NOT EXISTS idx_hor_decision ON human_opportunity_reviews (decision, sub_status);

-- Immutability enforcement trigger: prevents UPDATE and DELETE at database engine level
CREATE OR REPLACE FUNCTION trg_enforce_hor_immutable()
RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'human_opportunity_reviews is append-only and physically immutable';
END;
$$ LANGUAGE plpgsql;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_trigger WHERE tgname = 'trg_hor_prevent_update_delete'
    ) THEN
        CREATE TRIGGER trg_hor_prevent_update_delete
        BEFORE UPDATE OR DELETE ON human_opportunity_reviews
        FOR EACH ROW
        EXECUTE FUNCTION trg_enforce_hor_immutable();
    END IF;
END $$;

-- Privilege restrictions: revoke destructive permissions, grant SELECT and INSERT only
DO $$
BEGIN
    EXECUTE 'REVOKE UPDATE, DELETE ON human_opportunity_reviews FROM authenticated, anon, public';
    EXECUTE 'GRANT SELECT, INSERT ON human_opportunity_reviews TO authenticated, service_role';
EXCEPTION
    WHEN OTHERS THEN
        NULL;
END $$;
