-- Migration: Add UNIQUE constraint on (source, source_url) for raw_documents
-- Phase 4O - Stage 14E.29
-- Explicitly authorized production schema change

ALTER TABLE raw_documents
ADD CONSTRAINT uq_raw_documents_source_url
UNIQUE (source, source_url);
