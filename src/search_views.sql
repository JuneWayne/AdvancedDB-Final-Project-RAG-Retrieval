-- These views preserve the OCR field names used in search results and older clients.
CREATE VIEW report_pages AS
SELECT doc_id AS page_id, hull_number, boat_name, pdf_filename, report_part, page_number,
       original_ocr_text, ocr_model_name, ocr_character_count, source AS source_description, source_occurrence
FROM documents;

CREATE VIEW passages AS
SELECT chunk_id AS passage_id, doc_id AS page_id, ordinal AS position_on_page,
       start_character, end_character_exclusive, text AS passage_text, n_tokens AS token_count, word_count
FROM chunks;

CREATE VIEW passage_embeddings AS
SELECT chunk_id AS passage_id, vector AS embedding FROM embeddings;

CREATE VIEW evaluation_questions AS
SELECT q_id AS question_id, question AS question_text, author AS author_name, question_set FROM eval_questions;

-- An evidence span has a document foreign key. Collect each labeled document once.
CREATE FUNCTION refresh_question_documents() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE
    old_id text;
    new_id text;
BEGIN
    IF TG_OP <> 'INSERT' THEN old_id := OLD.question_id; END IF;
    IF TG_OP <> 'DELETE' THEN new_id := NEW.question_id; END IF;
    UPDATE eval_questions q SET relevant_doc_ids = ARRAY(
        SELECT DISTINCT s.page_id FROM evidence_spans s WHERE s.question_id = q.q_id ORDER BY s.page_id
    ) WHERE q.q_id IN (old_id, new_id);
    RETURN NULL;
END;
$$;

CREATE TRIGGER label_documents AFTER INSERT OR UPDATE OR DELETE ON evidence_spans
FOR EACH ROW EXECUTE FUNCTION refresh_question_documents();

-- Reject a question whose listed documents disagree with its source labels.
CREATE FUNCTION check_question_documents() RETURNS trigger LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
BEGIN
    IF NEW.relevant_doc_ids IS DISTINCT FROM ARRAY(
        SELECT DISTINCT page_id FROM evidence_spans WHERE question_id = NEW.q_id ORDER BY page_id
    ) THEN
        RAISE EXCEPTION 'Set relevant documents through evidence_spans for question %', NEW.q_id;
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER check_labeled_documents AFTER INSERT OR UPDATE OF relevant_doc_ids ON eval_questions
FOR EACH ROW EXECUTE FUNCTION check_question_documents();
