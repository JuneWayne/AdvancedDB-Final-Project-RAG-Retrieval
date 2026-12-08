"""Check the evaluation scores and report files with small hand-made rankings. No database is needed."""

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from eval_metrics import document_scores, neighbor_recall, ranked_pages, span_scores, summarize


def passage(page, start=0, end=100, page_id=None, copy=1):
    # Two OCR copies share the printed page fields but have different page IDs.
    return {
        "hull_number": "SS-116", "pdf_filename": "SS-116_S-11.pdf", "report_part": "1",
        "page_number": page, "page_id": page_id or f"p{page}c{copy}",
        "start_character": start, "end_character_exclusive": end,
    }


def key(page):
    return ("SS-116", "SS-116_S-11.pdf", "1", page)


class DocumentScoreTest(unittest.TestCase):
    def test_pages_keep_the_rank_of_their_best_passage(self):
        ranking = [passage(3), passage(3, 100, 200), passage(24), passage(3, copy=2)]
        self.assertEqual(ranked_pages(ranking), [key(3), key(24)])

    def test_recall_and_reciprocal_rank_count_distinct_pages(self):
        # Page 24 is the second distinct page even though it is the third passage.
        ranking = [passage(3), passage(3, 100, 200), passage(24), passage(25)]
        scores = document_scores({key(24), key(40)}, ranking)
        self.assertEqual(scores["doc_recall_at_1"], 0)
        self.assertEqual(scores["doc_recall_at_5"], 0.5)
        self.assertEqual(scores["doc_mrr_at_10"], 0.5)
        self.assertEqual(scores["first_relevant_page_rank"], 2)
        self.assertEqual(scores["distinct_pages_returned"], 3)

    def test_another_ocr_copy_of_the_labeled_page_counts(self):
        scores = document_scores({key(24)}, [passage(24, copy=2)])
        self.assertEqual(scores["doc_recall_at_1"], 1)

    def test_a_page_after_the_tenth_distinct_page_scores_zero(self):
        ranking = [passage(page) for page in range(1, 12)]
        scores = document_scores({key(11)}, ranking)
        self.assertEqual(scores["doc_recall_at_10"], 0)
        self.assertEqual(scores["doc_mrr_at_10"], 0)
        self.assertIsNone(scores["first_relevant_page_rank"])

    def test_a_question_needs_a_relevant_page(self):
        with self.assertRaises(ValueError):
            document_scores(set(), [passage(1)])


class SpanScoreTest(unittest.TestCase):
    def test_a_passage_must_contain_the_whole_quote(self):
        spans = {("p24c1", 50, 80)}
        # The first passage cuts the quote at character 60. The second contains all of it.
        ranking = [passage(24, 0, 60), passage(24, 40, 120)]
        self.assertEqual(span_scores(spans, ranking), {"span_recall_at_5": 1.0, "span_mrr_at_5": 0.5})

    def test_only_the_first_k_passages_count(self):
        spans = {("p24c1", 50, 80)}
        ranking = [passage(page) for page in range(1, 6)] + [passage(24)]
        self.assertEqual(span_scores(spans, ranking)["span_recall_at_5"], 0)

    def test_each_quote_counts_once(self):
        spans = {("p24c1", 10, 20), ("p25c1", 10, 20)}
        ranking = [passage(24), passage(24, 0, 50)]
        self.assertEqual(span_scores(spans, ranking)["span_recall_at_5"], 0.5)


class SummaryTest(unittest.TestCase):
    def test_neighbor_recall_needs_a_full_reference_list(self):
        self.assertEqual(neighbor_recall(list("abcdefghij"), list("abcdefghzz")), 0.8)
        self.assertIsNone(neighbor_recall(["a"], ["a", "b"]))

    def test_summary_groups_by_set_configuration_and_probes(self):
        rows = [
            {"question_set": "team", "configuration": "ivfflat", "probes": 2, "m": 1.0, "ranking_ms": 4},
            {"question_set": "team", "configuration": "ivfflat", "probes": 2, "m": 0.0, "ranking_ms": 8},
            {"question_set": "team", "configuration": "ivfflat", "probes": 8, "m": 1.0, "ranking_ms": 20},
            {"question_set": "team", "configuration": "bm25", "probes": None, "m": None, "ranking_ms": 30},
        ]
        summary = {(row["configuration"], row["probes"]): row for row in summarize(rows, ["m"])}
        self.assertEqual(summary["ivfflat", 2]["m"], 0.5)
        self.assertEqual(summary["ivfflat", 2]["median_ranking_ms"], 6)
        self.assertEqual(summary["ivfflat", 8]["question_count"], 1)
        # A metric that does not apply to a configuration stays empty.
        self.assertIsNone(summary["bm25", None]["m"])


@unittest.skipUnless(importlib.util.find_spec("matplotlib"), "matplotlib draws the report charts")
class ReportFilesTest(unittest.TestCase):
    def test_report_writes_tables_and_charts(self):
        summary = []
        for question_set in ("team", "partner"):
            for configuration, probes, recall in [
                ("exact", None, 0.8), ("bm25", None, 0.5), ("hybrid_rerank", 2, 0.9),
                ("ivfflat", 1, 0.4), ("ivfflat", 2, 0.6), ("ivfflat", 8, 0.75),
            ]:
                summary.append({
                    "question_set": question_set, "configuration": configuration, "probes": probes,
                    "question_count": 25 if question_set == "team" else 10, "doc_recall_at_5": recall,
                })
        evaluation = {"summary": summary, "results": [{"question_id": "q1", "top_pages": ["a", "b"]}]}
        benchmark = {
            "metadata": {"index_lists": 512, "indexed_passages": 410219},
            "index_build_seconds": 61.2,
            "results": [
                {"probes": p, "samples_per_method": 16, "index_recall_at_10": r,
                 "median_ms": {"exact": 180.0, "ivfflat": ms, "bm25": 300.0, "hybrid": 320.0},
                 "queries_per_second": {"exact": 5.5, "ivfflat": 1000 / ms, "bm25": 3.3, "hybrid": 3.1}}
                for p, r, ms in [(1, 0.3, 4.0), (2, 0.475, 6.3), (8, 0.8, 18.0)]
            ],
        }
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            (folder / "evaluation.json").write_text(json.dumps(evaluation))
            (folder / "benchmark.json").write_text(json.dumps(benchmark))
            subprocess.run(
                [sys.executable, str(Path(__file__).with_name("report_eval.py")),
                 "--evaluation", str(folder / "evaluation.json"), "--benchmark", str(folder / "benchmark.json"),
                 "--output", str(folder / "out")],
                check=True, capture_output=True,
            )
            names = {path.name for path in (folder / "out").iterdir()}
            self.assertEqual(names, {
                "evaluation_summary.csv", "evaluation_results.csv", "configurations.png",
                "probe_recall.png", "benchmark.csv", "tradeoff.png",
            })
            # Lists of pages share one cell so each question stays on one row.
            self.assertIn("a; b", (folder / "out/evaluation_results.csv").read_text())


if __name__ == "__main__":
    unittest.main()
