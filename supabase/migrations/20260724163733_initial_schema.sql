-- Migration: Initial Schema for Raw Documents and Evidence
-- Sprint 2: Step 1 - Relational Schema Definition

-- Table: raw_documents
CREATE TABLE IF NOT EXISTS raw_documents (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    source TEXT NOT NULL,
    document_type TEXT NOT NULL,
    raw_content TEXT NOT NULL,
    source_url TEXT,
    collected_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT chk_raw_documents_source CHECK (
        source IN ('linkedin', 'indeed', 'naukri', 'company_website', 'email', 'manual')
    ),
    CONSTRAINT chk_raw_documents_document_type CHECK (
        document_type IN ('job_posting', 'company_page', 'email', 'resume', 'article')
    )
);

-- Table: evidence
CREATE TABLE IF NOT EXISTS evidence (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    category TEXT NOT NULL,
    value TEXT NOT NULL,
    supporting_text TEXT NOT NULL,
    source_document_id UUID NOT NULL REFERENCES raw_documents(id) ON DELETE CASCADE,
    confidence DOUBLE PRECISION NOT NULL DEFAULT 1.0,
    extracted_by TEXT NOT NULL DEFAULT 'DocumentIntakeAgent',
    extracted_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT chk_evidence_category CHECK (
        category IN (
            'job_title',
            'company',
            'location',
            'technology',
            'skill',
            'experience',
            'salary',
            'benefit',
            'employment_type',
            'contact',
            'language',
            'visa',
            'remote_policy'
        )
    ),
    CONSTRAINT chk_evidence_confidence_range CHECK (
        confidence >= 0.0 AND confidence <= 1.0
    )
);

-- Index for foreign key lookups and document evidence queries
CREATE INDEX IF NOT EXISTS idx_evidence_source_document_id ON evidence(source_document_id);
