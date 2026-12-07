# Patrol report database

One document is one OCR page transcription. The archive has 52,886 documents from 301 distinct PDF filenames and 410,219 chunks. Each chunk has one embedding. Search joins `embeddings` to `chunks` by `chunk_id` and then joins `chunks` to `documents` by `doc_id` to cite the page. [Search methods](methods.md)

```sql
SELECT (SELECT count(*) FROM patrol_archive.documents) AS documents,
       (SELECT count(*) FROM patrol_archive.chunks) AS chunks;
```

Some PDFs have more than one OCR copy of a page. We keep each copy under its own `source_occurrence`. The `archive_sources` table records the source line and each null character’s position. PostgreSQL stores U+FFFD in its place and the original download keeps the bytes.

We also keep all three publisher CSV files in `publisher_records`, one row per source record. We link a record to a page when we can identify a single OCR copy.

## Entity–relationship diagram

The diagram uses `PK` for a primary key and `FK` for a foreign key. When several fields in one table carry the `PK` label, they form a single key. [Open the full-size diagram](patrol-erd.svg)

```mermaid
erDiagram
    documents ||--o{ chunks : contains
    chunks ||--|| embeddings : embeds
    chunks ||--o{ keyword_postings : contains
    documents ||--o| page_signals : describes
    documents ||--o{ patrol_period_candidates : supports
    documents ||--o{ event_candidates : mentions
    documents ||--o{ evidence_spans : supplies
    eval_questions ||--|{ evidence_spans : expects

    collection_settings {
        text dataset_revision
        text chunking_method
        text embedding_model
        text embedding_revision
        integer index_lists
        text source_fingerprint
    }

    documents {
        uuid doc_id PK
        text title
        timestamptz ingested_at
        text hull_number
        text boat_name
        text pdf_filename
        text report_part
        integer page_number
        integer source_occurrence
        text original_ocr_text
        text ocr_model_name
        integer ocr_character_count
        text source
    }

    chunks {
        uuid chunk_id PK
        uuid doc_id FK
        integer ordinal
        integer start_character
        integer end_character_exclusive
        text text
        integer n_tokens
        integer word_count
    }

    embeddings {
        uuid chunk_id PK, FK
        text model PK
        integer dim
        vector vector
    }

    keyword_postings {
        text word PK
        uuid passage_id PK, FK
        integer occurrence_count
    }

    page_signals {
        uuid page_id PK, FK
        text page_format
        jsonb source_fields
    }

    patrol_period_candidates {
        uuid patrol_period_id PK
        uuid page_id FK
        text patrol_number
        text start_date_text
        text end_date_text
        text evidence_text
        float extraction_confidence
    }

    event_candidates {
        text event_id PK
        uuid page_id FK
        text event_categories
        text evidence_text
        float extraction_confidence
    }

    eval_questions {
        text q_id PK
        text question
        text author
        uuid[] relevant_doc_ids
        text question_set
    }

    evidence_spans {
        text question_id PK, FK
        uuid page_id PK, FK
        integer start_character PK
        integer end_character_exclusive PK
    }
```

## How we identify pages and passages

We give each collection its own PostgreSQL schema. We save the dataset revision, source fingerprint, passage settings and model revision so we can rebuild the same index. The page ID uses the dataset revision, hull number, PDF, part and page number. In the full archive, a repeated copy also gets an occurrence number. The passage ID adds the passage settings and its position on that page.

New documents record their import time in `ingested_at`. Older documents have no recorded import time. The database keeps their timestamps empty.

Each evaluation question lists the distinct document IDs from its labeled evidence. We mark evidence in the original OCR using character positions. Both the passage and the label start counting at zero and stop just before the end position. For example, we can mark two lines on page 24 separately even if both appear in the same passage.

We keep patrol dates as the OCR recorded them. An event from the publisher gives us a place to look. To cite it, we read the page that describes it. [Dataset schema](https://huggingface.co/datasets/wfzimmerman/us-submarine-war-patrol-reports/blob/main/SCHEMA.md)

## How we index the data

| Lookup | How we use it |
|---|---|
| Hull and page | The B-tree on `documents(hull_number, pdf_filename, report_part, page_number)` helps us find S-11 or go to a page in its report. The unique B-tree on `chunks(doc_id, ordinal)` keeps that page’s passages in order. |
| Similar passages | Each collection uses one model revision and one set of passage settings. We build the IVFFlat index with `vector_cosine_ops`. We use `ivfflat.probes` to set how many lists to search and `vector <=> query_vector` to sort by cosine distance. |
| Exact reference | We scan every eligible vector under the same filters for comparison. We can check both query plans with `EXPLAIN ANALYZE`. |
| Keyword matches | We store each word and its count under `(word, passage_id)`. For example, a lookup for `balboa` tells us which passages mention the port and how often. BM25 also uses the passage length, average length, total passage count and number of passages that contain the word. |

Both methods return passage IDs so we can combine their rankings and open the original page. [pgvector index guide](https://github.com/pgvector/pgvector#ivfflat)
