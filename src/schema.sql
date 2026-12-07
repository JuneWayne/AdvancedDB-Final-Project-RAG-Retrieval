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
CREATE TABLE report_pages (
    page_id uuid PRIMARY KEY,
    hull_number text NOT NULL,
    boat_name text NOT NULL,
    pdf_filename text NOT NULL,
    report_part text NOT NULL,
    page_number integer NOT NULL,
    original_ocr_text text NOT NULL,
    ocr_model_name text NOT NULL,
    ocr_character_count integer NOT NULL,
    source_description text NOT NULL,
    -- Distinguish separate OCR copies of the same printed page.
    source_occurrence integer NOT NULL DEFAULT 1,
    UNIQUE (hull_number, pdf_filename, report_part, page_number, source_occurrence)
);

-- Character offsets refer to the original page text. The end offset is the first character after the passage.
CREATE TABLE passages (
    passage_id uuid PRIMARY KEY,
    page_id uuid NOT NULL REFERENCES report_pages,
    -- Count passage positions from zero within each stored OCR copy.
    position_on_page integer NOT NULL,
    start_character integer NOT NULL,
    end_character_exclusive integer NOT NULL CHECK (end_character_exclusive > start_character),
    passage_text text NOT NULL,
    -- Count model tokens for the window size and words for BM25 length adjustment.
    token_count integer NOT NULL,
    word_count integer NOT NULL,
    UNIQUE (page_id, position_on_page)
);

-- The collection fixes the model revision so each passage needs only one vector here.
CREATE TABLE passage_embeddings (
    -- Use the passage key to join a search hit to its text and page.
    passage_id uuid PRIMARY KEY REFERENCES passages,
    embedding vector(768) NOT NULL
);

-- A posting records how often a word occurs in one passage.
CREATE TABLE keyword_postings (
    word text NOT NULL,
    passage_id uuid NOT NULL REFERENCES passages,
    occurrence_count integer NOT NULL,
    -- Order the key by word so a lookup can go directly to matching passages.
    PRIMARY KEY (word, passage_id)
);

-- These optional records come from the dataset publisher and keep page provenance.
CREATE TABLE page_signals (
    page_id uuid PRIMARY KEY REFERENCES report_pages,
    page_format text NOT NULL,
    -- Preserve the complete publisher record for fields outside the normalized schema.
    source_fields jsonb NOT NULL
);

CREATE TABLE patrol_period_candidates (
    patrol_period_id uuid PRIMARY KEY,
    page_id uuid NOT NULL REFERENCES report_pages,
    patrol_number text NOT NULL,
    -- Keep the publisher's date spelling so uncertain OCR remains visible.
    start_date_text text NOT NULL,
    end_date_text text NOT NULL,
    evidence_text text NOT NULL,
    extraction_confidence double precision
);

CREATE TABLE event_candidates (
    event_id text PRIMARY KEY,
    page_id uuid NOT NULL REFERENCES report_pages,
    event_categories text NOT NULL,
    evidence_text text NOT NULL,
    -- Allow a missing confidence score when the publisher did not supply one.
    extraction_confidence double precision
);

-- Human reviewers label source characters so changing the window size preserves the labels.
CREATE TABLE evaluation_questions (
    question_id text PRIMARY KEY,
    question_text text NOT NULL,
    author_name text NOT NULL,
    -- Use the set name to report team and partner questions separately.
    question_set text NOT NULL
);

-- Tie each label to a location in the source page independently of the chunking method.
CREATE TABLE evidence_spans (
    question_id text NOT NULL REFERENCES evaluation_questions,
    page_id uuid NOT NULL REFERENCES report_pages,
    start_character integer NOT NULL CHECK (start_character >= 0),
    end_character_exclusive integer NOT NULL CHECK (end_character_exclusive > start_character),
    PRIMARY KEY (question_id, page_id, start_character, end_character_exclusive)
);
