-- Migration: Persistent Source Registry and Acquisition Checkpoints
-- Sprint 6: Step 2 - Durable Operational Source State

CREATE TABLE IF NOT EXISTS source_registrations (
    source_name TEXT PRIMARY KEY,
    source_type TEXT NOT NULL,
    adapter_version TEXT NOT NULL DEFAULT '1.0.0',
    enabled BOOLEAN NOT NULL DEFAULT true,
    configuration_status TEXT NOT NULL DEFAULT 'registered',
    operational_health TEXT NOT NULL DEFAULT 'unavailable',
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT chk_source_registrations_type CHECK (
        source_type IN ('linkedin', 'indeed', 'naukri', 'company_website', 'email', 'manual')
    ),
    CONSTRAINT chk_source_registrations_config_status CHECK (
        configuration_status IN ('registered', 'enabled', 'disabled')
    ),
    CONSTRAINT chk_source_registrations_op_health CHECK (
        operational_health IN ('healthy', 'degraded', 'unavailable')
    )
);

CREATE TABLE IF NOT EXISTS source_acquisition_checkpoints (
    source_name TEXT PRIMARY KEY REFERENCES source_registrations(source_name) ON DELETE CASCADE,
    last_successful_retrieval_at TIMESTAMPTZ,
    last_attempted_retrieval_at TIMESTAMPTZ,
    cursor TEXT,
    records_retrieved_last_run INTEGER NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT chk_source_checkpoints_records_count CHECK (
        records_retrieved_last_run >= 0
    )
);

CREATE INDEX IF NOT EXISTS idx_source_registrations_enabled ON source_registrations(enabled);
CREATE INDEX IF NOT EXISTS idx_source_registrations_config_status ON source_registrations(configuration_status);
CREATE INDEX IF NOT EXISTS idx_source_registrations_op_health ON source_registrations(operational_health);
