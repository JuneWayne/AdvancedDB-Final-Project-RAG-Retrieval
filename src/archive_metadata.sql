-- Match repeated page numbers by the PDF, OCR model, character count and occurrence.
WITH source_pages AS (
    SELECT p.*, row_number() OVER (
        PARTITION BY hull_number, pdf_filename, report_part, page_number, ocr_model_name, ocr_character_count
        ORDER BY source_occurrence
    ) AS ordinal FROM report_pages p
), signals AS (
    -- Number the publisher copies in their original file order.
    SELECT record, row_number() OVER (
        PARTITION BY record->>'hull_number', record->>'source_pdf', record->>'part', record->>'page',
                     record->>'ocr_model', record->>'ocr_chars'
        ORDER BY source_row
    ) AS ordinal FROM publisher_records WHERE source_file = 'page_signals.csv'
)
INSERT INTO page_signals
SELECT p.page_id, s.record->>'structured_verdict', s.record
FROM signals s JOIN source_pages p
  -- Include the two occurrence numbers so duplicate copies match one to one.
  ON (p.hull_number, p.pdf_filename, p.report_part, p.page_number, p.ocr_model_name, p.ocr_character_count, p.ordinal)
   = (s.record->>'hull_number', s.record->>'source_pdf', s.record->>'part', (s.record->>'page')::integer,
      s.record->>'ocr_model', (s.record->>'ocr_chars')::integer, s.ordinal)
ON CONFLICT DO NOTHING;

-- A publisher event can refer to a page number shared by several OCR rows.
-- Keep every raw record. Attach a normalized record only if its page is identifiable.
CREATE TEMP TABLE matched_publisher_evidence ON COMMIT DROP AS
WITH evidence AS MATERIALIZED (
    SELECT source_file, source_row, record,
           -- Both publisher files carry evidence text under different field names.
           coalesce(record->>'evidence_snippet', record->>'evidence') AS snippet
    FROM publisher_records WHERE source_file IN ('event_candidates.csv', 'patrol_periods.csv')
), matches AS (
    -- Count candidate pages per publisher record before checking its excerpt.
    SELECT e.*, p.page_id, count(*) OVER (PARTITION BY source_file, source_row) AS num_pages
    FROM evidence e JOIN report_pages p
    ON p.hull_number = e.record->>'hull_number' AND p.pdf_filename = e.record->>'source_pdf'
        AND p.page_number = coalesce(e.record->>'page', e.record->>'source_page')::integer
        -- Require the report part to agree whenever the publisher supplies it.
        AND (NOT (e.record ? 'part') OR p.report_part = e.record->>'part')
)
SELECT DISTINCT ON (source_file, source_row) source_file, source_row, record, page_id
FROM (
    SELECT m.*, count(*) OVER (PARTITION BY source_file, source_row) AS matches_left
    FROM matches m
    -- Accept a unique source page directly. Use the excerpt to resolve multiple copies.
    WHERE num_pages = 1 OR EXISTS (
        SELECT 1 FROM report_pages p WHERE p.page_id = m.page_id AND m.snippet <> ''
            -- Fold case and whitespace on both sides when matching excerpts to OCR.
            AND strpos(lower(regexp_replace(p.original_ocr_text, '\s+', ' ', 'g')),
                       lower(regexp_replace(m.snippet, '\s+', ' ', 'g'))) > 0
    )
) identifiable WHERE matches_left = 1;

-- Store only event candidates that resolve to one source page.
INSERT INTO event_candidates
SELECT record->>'event_id', page_id, record->>'event_tags', record->>'evidence_snippet',
       nullif(record->>'confidence','')::double precision
FROM matched_publisher_evidence WHERE source_file = 'event_candidates.csv'
ON CONFLICT DO NOTHING;

-- The source filename and row number keep each patrol-period record identifiable across rebuilds.
INSERT INTO patrol_period_candidates
SELECT md5(source_file || '/' || source_row)::uuid, page_id, record->>'patrol_number',
       record->>'start_date_text', record->>'end_date_text', record->>'evidence',
       -- Preserve empty confidence values as SQL nulls.
       nullif(record->>'confidence','')::double precision
FROM matched_publisher_evidence WHERE source_file = 'patrol_periods.csv'
ON CONFLICT DO NOTHING;
