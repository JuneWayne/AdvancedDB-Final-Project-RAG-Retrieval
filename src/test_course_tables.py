"""Check that an edited question keeps the document IDs of its current evidence."""

import unittest
from uuid import uuid4

from psycopg import sql

from database import connect, create_collection_tables
from evaluate import save_question


class CourseTablesTest(unittest.TestCase):
    def test_question_edits_update_document_ids(self):
        connection, schema = connect("test_" + uuid4().hex)
        try:
            connection.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
            create_collection_tables(connection)
            ids = [uuid4(), uuid4()]
            for number, doc_id in enumerate(ids, 1):
                connection.execute("""
                    INSERT INTO documents (doc_id, hull_number, boat_name, pdf_filename, report_part,
                        page_number, original_ocr_text, ocr_model_name, ocr_character_count, source)
                    VALUES (%s, 'SS-116', 'S-11', 'test.pdf', '1', %s, 'Patrol began.', 'test', 13, 'test')
                """, (doc_id, number))
            label = {"hull_number": "SS-116", "pdf_filename": "test.pdf", "report_part": "1", "quote": "Patrol began."}
            question = {"question_id": "test", "question_text": "When?", "author_name": "test", "question_set": "test"}
            # Reuse one question ID and move its evidence from the first page to the second.
            for number, doc_id in enumerate(ids, 1):
                save_question(connection, dict(question, evidence=[dict(label, page_number=number)]))
                row = connection.execute("SELECT relevant_doc_ids FROM eval_questions WHERE q_id='test'").fetchone()
                self.assertEqual(row["relevant_doc_ids"], [doc_id])
        finally:
            # Roll back the test schema and both OCR pages together.
            connection.rollback()
            connection.close()
