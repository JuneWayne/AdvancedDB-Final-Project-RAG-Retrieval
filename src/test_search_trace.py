"""We check the search results against PostgreSQL. Run this test after report_search.py build."""

import unittest
from unittest.mock import Mock

import numpy as np

from database import connect, vector_literal
from retrieval import first_pages, rerank_passages, vector_search
from search_trace import prepare_trace, score_passages, search_trace


class SearchTraceTest(unittest.TestCase):
    def test_reranking_groups_ocr_copies_by_printed_page(self):
        page = {"hull_number": "SS-116", "pdf_filename": "S-11.pdf", "report_part": "1", "page_number": 24}
        first = dict(page, source_occurrence=1, passage_text="first copy")
        second = dict(page, source_occurrence=2, passage_text="second copy")
        other_part = dict(page, report_part="2", passage_text="another report part")
        reranker = Mock()
        # The tied scores check ordering across report parts while the two OCR copies compete for one page.
        reranker.predict.return_value = [0.2, 0.8, 0.8]

        ranked = rerank_passages(reranker, "patrol dates", [first, second, other_part])
        pages = first_pages((row for _, row in ranked), 5)

        self.assertEqual(pages, [second, other_part])
        self.assertNotIn("rerank_score", second)

    def test_lists_and_document_ranking_match_the_index(self):
        connection, _ = connect("demo")
        with connection:
            prepare_trace(connection)
            centers = connection.execute(
                "SELECT cluster_id, center::text FROM ivf_trace_centers ORDER BY cluster_id"
            ).fetchall()
            for center in centers:
                query = np.fromstring(center["center"][1:-1], dtype=np.float32, sep=",")
                trace = search_trace(connection, query, probes=1)
                candidates = trace["candidates"]

                # The normal CLI uses a separate SQL query for its native IVFFlat search.
                native_ids = vector_search(
                    connection, query, None, trace["indexed_count"], "ivfflat", trace["probes"]
                )
                self.assertEqual(native_ids, [row["passage_id"] for row in candidates])
                self.assertEqual(trace["clusters"][0]["cluster_id"], center["cluster_id"])
                probed = [cluster for cluster in trace["clusters"] if cluster["probed"]]
                self.assertEqual(len(candidates), sum(cluster["passage_count"] for cluster in probed))
                self.assertEqual(len(probed), trace["probes"])
                for row in candidates:
                    self.assertAlmostEqual(
                        row["cosine_similarity"],
                        row["dot_product"] / (trace["query_norm"] * row["vector_norm"]),
                        places=5,
                    )

                # Compare the full diagnostic ranking and its truncated prefix to an independent exact scan.
                exact_ids = vector_search(connection, query, None, trace["indexed_count"], "exact", 1)
                comparisons = trace["comparisons"]
                self.assertEqual(
                    exact_ids[: trace["comparison_limit"]], [row["passage_id"] for row in comparisons]
                )
                just_three = score_passages(connection, vector_literal(query), 3, exact=True)
                self.assertEqual(exact_ids[:3], [row["passage_id"] for row in just_three])
                native_set = set(native_ids)
                for row in comparisons:
                    self.assertEqual(row["probed"], row["passage_id"] in native_set)
                    self.assertAlmostEqual(
                        row["cosine_similarity"],
                        row["dot_product"] / (trace["query_norm"] * row["vector_norm"]),
                        places=5,
                    )

                # Several high-scoring passages can come from the same page.
                pages = list(dict.fromkeys(row["page_id"] for row in candidates))[:5]
                self.assertEqual(len(pages), 5)
                self.assertEqual(pages, [row["page_id"] for row in trace["documents"]])
                for row in trace["documents"]:
                    text = row["original_ocr_text"][
                        row["start_character"] : row["end_character_exclusive"]
                    ]
                    self.assertEqual(row["passage_text"], text)


if __name__ == "__main__":
    unittest.main()
