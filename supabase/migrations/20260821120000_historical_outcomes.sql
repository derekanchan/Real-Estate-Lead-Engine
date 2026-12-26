-- Migration: Historical Opportunity Outcomes and Audit Trail Schema
-- Sprint 4: Step 4 - Historical Outcome Tracking & Adaptive Opportunity Intelligence

CREATE TABLE IF NOT EXISTS opportunity_outcomes (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    opportunity_id UUID NOT NULL REFERENCES opportunities(id) ON DELETE CASCADE,
    source_document_id UUID NOT NULL REFERENCES raw_documents(id) ON DELETE CASCADE,
    current_status TEXT NOT NULL DEFAULT 'selected',
    decision_snapshot JSONB NOT NULL,
    selected_at TIMESTAMPTZ,
    applied_at TIMESTAMPTZ,
    first_response_at TIMESTAMPTZ,
    closed_at TIMESTAMPTZ,
    response_time_hours DOUBLE PRECISION,
    earned_compensation DOUBLE PRECISION,
    supporting_evidence_ids UUID[],
    notes TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT chk_opportunity_outcomes_status CHECK (
        current_status IN (
            'discovered',
            'selected',
            'reviewed',
            'applied',
            'response_received',
            'interview',
            'offer',
            'won',
            'rejected',
            'withdrawn',
            'no_response',
            'expired'
        )
    ),
    CONSTRAINT chk_opportunity_outcomes_response_time CHECK (
        response_time_hours IS NULL OR response_time_hours >= 0.0
    ),
    CONSTRAINT chk_opportunity_outcomes_earned_compensation CHECK (
        earned_compensation IS NULL OR earned_compensation >= 0.0
    )
);

CREATE TABLE IF NOT EXISTS opportunity_outcome_events (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    outcome_id UUID REFERENCES opportunity_outcomes(id) ON DELETE CASCADE,
    opportunity_id UUID NOT NULL REFERENCES opportunities(id) ON DELETE CASCADE,
    source_document_id UUID NOT NULL REFERENCES raw_documents(id) ON DELETE CASCADE,
    event_type TEXT NOT NULL,
    occurred_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    reason TEXT,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT chk_opportunity_outcome_events_type CHECK (
        event_type IN (
            'discovered',
            'selected',
            'reviewed',
            'applied',
            'response_received',
            'interview',
            'offer',
            'won',
            'rejected',
            'withdrawn',
            'no_response',
            'expired',
            'note_added'
        )
    )
);

-- Indexes for performance and foreign key lookups
CREATE INDEX IF NOT EXISTS idx_opportunity_outcomes_opportunity_id ON opportunity_outcomes(opportunity_id);
CREATE INDEX IF NOT EXISTS idx_opportunity_outcomes_source_document_id ON opportunity_outcomes(source_document_id);
CREATE INDEX IF NOT EXISTS idx_opportunity_outcomes_status ON opportunity_outcomes(current_status);
CREATE INDEX IF NOT EXISTS idx_opportunity_outcome_events_outcome_id ON opportunity_outcome_events(outcome_id);
CREATE INDEX IF NOT EXISTS idx_opportunity_outcome_events_opportunity_id ON opportunity_outcome_events(opportunity_id);
CREATE INDEX IF NOT EXISTS idx_opportunity_outcome_events_occurred_at ON opportunity_outcome_events(occurred_at);
