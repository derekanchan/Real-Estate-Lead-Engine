-- Migration: Opportunities and Pipeline State Schema
-- Sprint 4: Step 2 - Persistent Opportunity Storage and Pipeline Lifecycle

CREATE TABLE IF NOT EXISTS opportunities (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    source_document_id UUID NOT NULL REFERENCES raw_documents(id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'evaluated',
    recommendation TEXT NOT NULL,
    opportunity_score DOUBLE PRECISION NOT NULL,
    priority TEXT NOT NULL,
    recommendation_confidence DOUBLE PRECISION NOT NULL DEFAULT 1.0,
    evaluated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    selected_at TIMESTAMPTZ,
    queue_position INTEGER,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT chk_opportunities_status CHECK (
        status IN (
            'discovered',
            'evaluated',
            'queued',
            'reviewed',
            'applied',
            'rejected',
            'withdrawn',
            'completed'
        )
    ),
    CONSTRAINT chk_opportunities_recommendation CHECK (
        recommendation IN ('apply', 'review', 'skip')
    ),
    CONSTRAINT chk_opportunities_priority CHECK (
        priority IN ('high', 'medium', 'low', 'disqualified')
    ),
    CONSTRAINT chk_opportunities_score_range CHECK (
        opportunity_score >= 0.0 AND opportunity_score <= 100.0
    ),
    CONSTRAINT chk_opportunities_confidence_range CHECK (
        recommendation_confidence >= 0.0 AND recommendation_confidence <= 1.0
    ),
    CONSTRAINT chk_opportunities_queue_position CHECK (
        queue_position IS NULL OR queue_position > 0
    )
);

-- Index for foreign key lookups by source document
CREATE INDEX IF NOT EXISTS idx_opportunities_source_document_id ON opportunities(source_document_id);

-- Index for querying opportunities by lifecycle/pipeline status
CREATE INDEX IF NOT EXISTS idx_opportunities_status ON opportunities(status);

-- Index for filtering by recommendation outcome
CREATE INDEX IF NOT EXISTS idx_opportunities_recommendation ON opportunities(recommendation);

-- Index for daily queue time-window queries
CREATE INDEX IF NOT EXISTS idx_opportunities_evaluated_at ON opportunities(evaluated_at);
