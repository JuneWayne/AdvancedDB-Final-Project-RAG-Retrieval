-- PostgreSQL keeps the existing IDs, citations and IVFFlat index during these renames.
ALTER TABLE report_pages RENAME TO documents;
ALTER TABLE documents RENAME COLUMN page_id TO doc_id;
ALTER TABLE documents RENAME COLUMN source_description TO source;
ALTER TABLE documents ADD COLUMN IF NOT EXISTS source_occurrence integer NOT NULL DEFAULT 1;
ALTER TABLE documents ADD COLUMN title text GENERATED ALWAYS AS (pdf_filename || ', page ' || page_number::text) STORED;
-- Older versions did not record import time. Leave those dates unknown.
ALTER TABLE documents ADD COLUMN ingested_at timestamptz;
ALTER TABLE documents ALTER COLUMN ingested_at SET DEFAULT CURRENT_TIMESTAMP;

ALTER TABLE passages RENAME TO chunks;
ALTER TABLE chunks RENAME COLUMN passage_id TO chunk_id;
ALTER TABLE chunks RENAME COLUMN page_id TO doc_id;
ALTER TABLE chunks RENAME COLUMN position_on_page TO ordinal;
ALTER TABLE chunks RENAME COLUMN passage_text TO text;
ALTER TABLE chunks RENAME COLUMN token_count TO n_tokens;

ALTER TABLE passage_embeddings RENAME TO embeddings;
ALTER TABLE embeddings RENAME COLUMN passage_id TO chunk_id;
ALTER TABLE embeddings RENAME COLUMN embedding TO vector;
ALTER TABLE embeddings ADD COLUMN model text NOT NULL DEFAULT 'google/embeddinggemma-2' CHECK (model = 'google/embeddinggemma-2');
ALTER TABLE embeddings ADD COLUMN dim integer NOT NULL DEFAULT 768 CHECK (dim = 768);
-- The trace stores a chunk's list in this collection's single model index.
ALTER TABLE IF EXISTS ivf_trace_members DROP CONSTRAINT IF EXISTS ivf_trace_members_passage_id_fkey;
ALTER TABLE IF EXISTS ivf_trace_members ADD FOREIGN KEY (passage_id) REFERENCES chunks;
ALTER TABLE embeddings DROP CONSTRAINT passage_embeddings_pkey, ADD PRIMARY KEY (chunk_id, model);

ALTER TABLE evaluation_questions RENAME TO eval_questions;
ALTER TABLE eval_questions RENAME COLUMN question_id TO q_id;
ALTER TABLE eval_questions RENAME COLUMN question_text TO question;
ALTER TABLE eval_questions RENAME COLUMN author_name TO author;
ALTER TABLE eval_questions ADD COLUMN relevant_doc_ids uuid[] NOT NULL DEFAULT ARRAY[]::uuid[];
UPDATE eval_questions q SET relevant_doc_ids = ARRAY(
    SELECT DISTINCT s.page_id FROM evidence_spans s WHERE s.question_id = q.q_id ORDER BY s.page_id
);
