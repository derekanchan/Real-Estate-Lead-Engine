-- Migration: Update public.client_leads_view to split contact_name, phone, email, and property_address
-- Note: DROP VIEW is required when replacing existing columns with a new column order/set.

DROP VIEW IF EXISTS public.client_leads_view;

CREATE OR REPLACE VIEW public.client_leads_view AS
WITH ev AS (
    SELECT
        e.source_document_id,
        MAX(e.value) FILTER (
            WHERE e.category = 'contact'
              AND (
                  e.supporting_text ILIKE 'Contact name:%'
                  OR (
                      e.supporting_text NOT ILIKE 'Contact phone:%'
                      AND e.supporting_text NOT ILIKE 'Contact email:%'
                      AND e.value !~ '@'
                      AND e.value !~ '^[+0-9][0-9\s.-]{7,}$'
                  )
              )
        ) AS contact_name,
        MAX(e.value) FILTER (
            WHERE e.category = 'contact'
              AND (
                  e.supporting_text ILIKE 'Contact phone:%'
                  OR e.value ~ '^[+0-9][0-9\s.-]{7,}$'
              )
        ) AS phone,
        MAX(e.value) FILTER (
            WHERE e.category = 'contact'
              AND (
                  e.supporting_text ILIKE 'Contact email:%'
                  OR e.value ~* '^[^@\s]+@[^@\s]+\.[^@\s]+$'
              )
        ) AS email,
        STRING_AGG(DISTINCT e.value, ', ') FILTER (
            WHERE e.category = 'contact'
        ) AS contacts,
        MAX(e.value) FILTER (
            WHERE e.category = 'location'
              AND e.supporting_text ILIKE 'Property address:%'
        ) AS property_address,
        STRING_AGG(DISTINCT e.value, ', ') FILTER (
            WHERE e.category = 'location'
              AND e.supporting_text NOT ILIKE 'Property address:%'
        ) AS location_area,
        MAX(e.value) FILTER (
            WHERE e.category = 'salary'
        ) AS budget_text,
        REPLACE(
            MAX(e.value) FILTER (
                WHERE e.category = 'skill' AND e.value ILIKE 'intent:%'
            ),
            'intent:',
            ''
        ) AS intent,
        MAX(e.value) FILTER (
            WHERE e.category = 'skill'
              AND e.value ~* '^([0-9]+(\.[0-9]+)?\+?\s*(BHK|RK)|Studio)$'
        ) AS bhk,
        REPLACE(
            MAX(e.value) FILTER (
                WHERE e.category = 'skill' AND e.value ILIKE 'timeline:%'
            ),
            'timeline:',
            ''
        ) AS timeline
    FROM public.evidence e
    GROUP BY e.source_document_id
)
SELECT
    o.id AS opportunity_id,
    d.id AS document_id,
    o.status,
    o.opportunity_score AS stage_a_score,
    o.priority AS stage_a_priority,
    o.recommendation,
    ev.intent,
    ev.bhk,
    ev.budget_text,
    ev.location_area,
    ev.property_address,
    ev.timeline,
    ev.contact_name,
    ev.phone,
    ev.email,
    ev.contacts,
    d.source,
    d.document_type,
    d.source_url,
    o.evaluated_at,
    d.collected_at
FROM public.opportunities o
JOIN public.raw_documents d
    ON d.id = o.source_document_id
LEFT JOIN ev
    ON ev.source_document_id = d.id
WHERE COALESCE(d.source_url, '') NOT ILIKE '%example.com%'
  AND COALESCE(ev.location_area, '') NOT ILIKE '%Austin%'
  AND COALESCE(ev.email, '') NOT ILIKE '%test-lead@example.com%'
  AND (
      NULLIF(TRIM(COALESCE(ev.phone, '')), '') IS NOT NULL
      OR NULLIF(TRIM(COALESCE(ev.email, '')), '') IS NOT NULL
  )
ORDER BY o.evaluated_at DESC;
