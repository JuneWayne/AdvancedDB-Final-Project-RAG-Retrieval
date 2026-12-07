-- One schema holds one corpus revision, chunking method and embedding model.
CREATE TABLE collection_settings (
    dataset_revision text NOT NULL,
    chunking_method text NOT NULL,
    embedding_model text NOT NULL,
    embedding_revision text NOT NULL,
    index_lists integer NOT NULL CHECK (index_lists > 0),
    -- Fingerprint the source files so a rebuild can detect changed input.
    source_fingerprint text NOT NULL
);

-- Keep the OCR intact so every citation can recover the exact source characters.
CREATE TABLE documents (
    doc_id uuid PRIMARY KEY,
    hull_number text NOT NULL,
    boat_name text NOT NULL,
    pdf_filename text NOT NULL,
    report_part text NOT NULL,
    page_number integer NOT NULL,
    original_ocr_text text NOT NULL,
    ocr_model_name text NOT NULL,
    ocr_character_count integer NOT NULL,
    source text NOT NULL,
    -- Distinguish separate OCR copies of the same printed page.
    source_occurrence integer NOT NULL DEFAULT 1,
    title text GENERATED ALWAYS AS (pdf_filename || ', page ' || page_number::text) STORED,
    ingested_at timestamptz DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (hull_number, pdf_filename, report_part, page_number, source_occurrence)
);

-- Character offsets refer to the original page text. The end offset is the first character after the passage.
CREATE TABLE chunks (
    chunk_id uuid PRIMARY KEY,
    doc_id uuid NOT NULL REFERENCES documents,
    -- Count passage positions from zero within each stored OCR copy.
    ordinal integer NOT NULL,
    start_character integer NOT NULL,
    end_character_exclusive integer NOT NULL CHECK (end_character_exclusive > start_character),
    text text NOT NULL,
    -- Count model tokens for the window size and words for BM25 length adjustment.
    n_tokens integer NOT NULL,
    word_count integer NOT NULL,
    UNIQUE (doc_id, ordinal)
);

-- The collection fixes the model revision so each passage needs only one vector here.
CREATE TABLE embeddings (
    -- Use the passage key to join a search hit to its text and page.
    chunk_id uuid NOT NULL REFERENCES chunks,
    vector vector(768) NOT NULL,
    model text NOT NULL DEFAULT 'google/embeddinggemma-2' CHECK (model = 'google/embeddinggemma-2'),
    dim integer NOT NULL DEFAULT 768 CHECK (dim = 768),
    PRIMARY KEY (chunk_id, model)
);

-- A posting records how often a word occurs in one passage.
CREATE TABLE keyword_postings (
    word text NOT NULL,
    passage_id uuid NOT NULL REFERENCES chunks,
    occurrence_count integer NOT NULL,
    -- Order the key by word so a lookup can go directly to matching passages.
    PRIMARY KEY (word, passage_id)
);

-- These optional records come from the dataset publisher and keep page provenance.
CREATE TABLE page_signals (
    page_id uuid PRIMARY KEY REFERENCES documents,
    page_format text NOT NULL,
    -- Preserve the complete publisher record for fields outside the normalized schema.
    source_fields jsonb NOT NULL
);

CREATE TABLE patrol_period_candidates (
    patrol_period_id uuid PRIMARY KEY,
    page_id uuid NOT NULL REFERENCES documents,
    patrol_number text NOT NULL,
    -- Keep the publisher's date spelling so uncertain OCR remains visible.
    start_date_text text NOT NULL,
    end_date_text text NOT NULL,
    evidence_text text NOT NULL,
    extraction_confidence double precision
);

CREATE TABLE event_candidates (
    event_id text PRIMARY KEY,
    page_id uuid NOT NULL REFERENCES documents,
    event_categories text NOT NULL,
    evidence_text text NOT NULL,
    -- Allow a missing confidence score when the publisher did not supply one.
    extraction_confidence double precision
);

-- Human reviewers label source characters so changing the window size preserves the labels.
CREATE TABLE eval_questions (
    q_id text PRIMARY KEY,
    question text NOT NULL,
    author text NOT NULL,
    -- Use the set name to report team and partner questions separately.
    question_set text NOT NULL,
    relevant_doc_ids uuid[] NOT NULL DEFAULT ARRAY[]::uuid[]
);

-- Tie each label to a location in the source page independently of the chunking method.
CREATE TABLE evidence_spans (
    question_id text NOT NULL REFERENCES eval_questions,
    page_id uuid NOT NULL REFERENCES documents,
    start_character integer NOT NULL CHECK (start_character >= 0),
    end_character_exclusive integer NOT NULL CHECK (end_character_exclusive > start_character),
    PRIMARY KEY (question_id, page_id, start_character, end_character_exclusive)
);
