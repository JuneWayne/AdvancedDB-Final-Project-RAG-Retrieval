"""We check whether each search configuration finds the pages and passages a reader marked as evidence."""

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter

from database import connect
from eval_metrics import (
    DOCUMENT_KS,
    NEIGHBOR_K,
    SPAN_K,
    document_scores,
    neighbor_recall,
    page_key,
    ranked_pages,
    span_scores,
    summarize,
)
from passages import EMBEDDING_MODEL, EMBEDDING_REVISION, PassageEncoder
from retrieval import (
    RERANKER_MODEL,
    RERANKER_REVISION,
    fusion_scores,
    keyword_matches,
    load_reranker,
    rerank_passages,
    vector_search,
)

# Every configuration returns this many passages. The archive demo gives BGE the same number.
CANDIDATES = 32
# exact is the brute-force baseline. hybrid_rerank follows the archive demo's ranking.
CONFIGURATIONS = ("exact", "ivfflat", "bm25", "hybrid", "hybrid_rerank")
# These configurations search IVFFlat lists, so they run once per probe count.
USES_PROBES = {"ivfflat", "hybrid", "hybrid_rerank"}
METRICS = (
    *(f"doc_recall_at_{k}" for k in DOCUMENT_KS),
    f"doc_mrr_at_{max(DOCUMENT_KS)}",
    f"span_recall_at_{SPAN_K}",
    f"span_mrr_at_{SPAN_K}",
    f"index_recall_at_{NEIGHBOR_K}",
)


def resolve_evidence(connection, question):
    """We find the one page and character offset that each labeled quote identifies."""
    spans, pages = set(), set()
    for label in question["evidence"]:
        quote = label.get("quote")
        # Match the source coordinates and require the quote to appear in the OCR.
        rows = connection.execute(
            """
            SELECT page_id, original_ocr_text, hull_number, pdf_filename, report_part, page_number
            FROM report_pages p
            WHERE hull_number=%s AND pdf_filename=%s AND report_part=%s AND page_number=%s
              AND (%s::integer IS NULL OR coalesce((to_jsonb(p)->>'source_occurrence')::int, 1)=%s)
              AND strpos(original_ocr_text, %s) > 0
            """,
            (
                label["hull_number"],
                label["pdf_filename"],
                label["report_part"],
                label["page_number"],
                label.get("source_occurrence"),
                label.get("source_occurrence"),
                quote,
            ),
        ).fetchall() if quote else []
        # Reject a label when several pages or several offsets could satisfy it.
        if len(rows) != 1 or rows[0]["original_ocr_text"].count(quote) != 1:
            raise ValueError(
                f"Evidence must identify one quote on one page for {question['question_id']}."
            )
        page = rows[0]
        # Store the quote location on the page so the same label works with different passage sizes.
        start = page["original_ocr_text"].index(quote)
        spans.add((page["page_id"], start, start + len(quote)))
        # The document-level label is the printed page, whichever OCR copy holds the quote.
        pages.add(page_key(page))
    # A recall fraction needs at least one labeled span.
    if not spans:
        raise ValueError("Each evaluation question needs at least one evidence span.")
    return spans, pages


def save_question(connection, question):
    spans, pages = resolve_evidence(connection, question)
    # Reuse the question ID when a reader revises a question or its labels.
    connection.execute(
        """INSERT INTO eval_questions (q_id,question,author,question_set) VALUES (%s,%s,%s,%s)
           ON CONFLICT (q_id) DO UPDATE SET question=excluded.question,
           author=excluded.author, question_set=excluded.question_set""",
        (
            question["question_id"],
            question["question_text"],
            question["author_name"],
            question["question_set"],
        ),
    )
    # Replace only this question's labels. A trigger refreshes relevant_doc_ids from these spans.
    connection.execute("DELETE FROM evidence_spans WHERE question_id=%s", (question["question_id"],))
    with connection.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO evidence_spans VALUES (%s,%s,%s,%s)",
            [(question["question_id"], *span) for span in spans],
        )
    return spans, pages


def keyword_statistics_ready(connection):
    # The archive stores BM25 statistics in advance. The demo uses them, so the evaluation does too.
    return connection.execute(
        """SELECT to_regclass('archive_term_stats') IS NOT NULL
                  AND to_regclass('archive_corpus_stats') IS NOT NULL AS ready"""
    ).fetchone()["ready"]


def fetch_passages(connection, passage_ids):
    rows = connection.execute(
        """
        SELECT passage_id, page_id, passage_text, start_character, end_character_exclusive,
               hull_number, pdf_filename, report_part, page_number
        FROM passages JOIN report_pages USING (page_id) WHERE passage_id = ANY(%s::uuid[])
        """,
        (list(passage_ids),),
    ).fetchall()
    # The database can return rows in any order. Restore the ranking.
    by_id = {row["passage_id"]: row for row in rows}
    return [by_id[passage_id] for passage_id in passage_ids]


def rank(connection, configuration, question, vector, probes, reranker, cached_keywords):
    """We return the passage IDs one configuration ranks for a question, best first."""
    if configuration in ("exact", "ivfflat"):
        return vector_search(connection, vector, None, CANDIDATES, configuration, probes)
    keywords = [
        row["passage_id"]
        for row in keyword_matches(connection, question, None, CANDIDATES, cached=cached_keywords)
    ]
    if configuration == "bm25":
        return keywords
    # Hybrid search fuses the IVFFlat and BM25 lists by rank, as the archive demo does.
    dense = vector_search(connection, vector, None, CANDIDATES, "ivfflat", probes)
    fused = [passage_id for passage_id, _ in fusion_scores(dense, keywords)[:CANDIDATES]]
    if configuration == "hybrid":
        return fused
    # BGE reads each fused passage beside the question and reorders the shortlist.
    shortlist = fetch_passages(connection, fused)
    return [row["passage_id"] for _, row in rerank_passages(reranker, question, shortlist)]


def page_label(key):
    _, pdf_filename, report_part, page_number = key
    return f"{pdf_filename} part {report_part} page {page_number}"


def check_labels(connection, questions, resolve=resolve_evidence):
    """We resolve every question's quotes and report all the labels that fail together."""
    labels, problems = {}, []
    for question in questions:
        try:
            labels[question["question_id"]] = resolve(connection, question)
        except ValueError as error:
            problems.append(str(error))
    if problems:
        raise ValueError("Fix these labels before evaluating:\n" + "\n".join(problems))
    return labels


def evaluate(connection, encoder, questions, configurations, probe_counts, reranker=None):
    # Check every label before running any search so a bad quote stops the run early.
    labels = check_labels(connection, questions, resolve=save_question)
    cached_keywords = keyword_statistics_ready(connection)
    # exact and bm25 ignore the probe count, so they run once per question.
    runs = [(name, None) for name in configurations if name not in USES_PROBES]
    runs += [(name, probes) for probes in probe_counts for name in configurations if name in USES_PROBES]
    for number, question in enumerate(questions, start=1):
        spans, pages = labels[question["question_id"]]
        text = question["question_text"]
        # Encode once. The timings below cover ranking from this vector onward.
        vector = encoder.encode_question(text)
        rankings, rows = {}, []
        for configuration, probes in runs:
            started = perf_counter()
            passage_ids = rank(connection, configuration, text, vector, probes or 1, reranker, cached_keywords)
            elapsed = perf_counter() - started
            rankings[configuration, probes] = passage_ids
            passages = fetch_passages(connection, passage_ids)
            rows.append({
                "question_id": question["question_id"],
                "question_set": question["question_set"],
                "author": question["author_name"],
                "question": text,
                "configuration": configuration,
                "probes": probes,
                "ranking_ms": elapsed * 1000,
                **document_scores(pages, passages),
                **span_scores(spans, passages),
                f"index_recall_at_{NEIGHBOR_K}": None,
                "relevant_pages": [page_label(key) for key in sorted(pages)],
                "top_pages": [page_label(key) for key in ranked_pages(passages)[:5]],
            })
        if "ivfflat" in configurations:
            # Exact search on the same vector is the reference for IVFFlat's nearest neighbors.
            reference = rankings.get(("exact", None)) or vector_search(
                connection, vector, None, NEIGHBOR_K, "exact", 1
            )
            for row in rows:
                if row["configuration"] == "ivfflat":
                    row[f"index_recall_at_{NEIGHBOR_K}"] = neighbor_recall(
                        rankings["ivfflat", row["probes"]], reference
                    )
        print(f"[{number}/{len(questions)}] {question['question_id']}", file=sys.stderr, flush=True)
        yield from rows


def run_metadata(connection, args, label_bytes, cached_keywords):
    settings = connection.execute("SELECT * FROM collection_settings LIMIT 1").fetchone()
    counts = connection.execute(
        "SELECT (SELECT count(*) FROM report_pages) AS documents, (SELECT count(*) FROM passages) AS chunks"
    ).fetchone()
    return {
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "collection": args.collection,
        "collection_settings": settings,
        **counts,
        "questions_sha256": hashlib.sha256(label_bytes).hexdigest(),
        "configurations": args.configurations,
        "probes": args.probes,
        "candidates_per_configuration": CANDIDATES,
        "bm25_statistics": "stored archive statistics" if cached_keywords else "computed per query",
        "embedding_model": f"{EMBEDDING_MODEL}@{EMBEDDING_REVISION}",
        "reranker_model": f"{RERANKER_MODEL}@{RERANKER_REVISION}",
        "note": args.note,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("labels", type=Path, help="JSONL questions with exact source quotes")
    parser.add_argument("--collection", default="demo")
    parser.add_argument(
        "--configurations", nargs="+", choices=CONFIGURATIONS, default=list(CONFIGURATIONS),
        help="Retrieval configurations to compare on the same questions",
    )
    parser.add_argument(
        "--probes", nargs="+", type=int, default=[2],
        help="IVFFlat lists to search. Give several values to see how recall changes.",
    )
    parser.add_argument("--note", default="", help="Text saved with the results, such as the git commit")
    parser.add_argument(
        "--check-labels", action="store_true",
        help="Only check that every quote identifies one page. Loads no model and saves nothing.",
    )
    args = parser.parse_args()
    if min(args.probes) < 1:
        parser.error("--probes must be positive")
    # Run each configuration and probe count once, in a repeatable order.
    args.configurations = list(dict.fromkeys(args.configurations))
    args.probes = sorted(set(args.probes))
    label_bytes = args.labels.read_bytes()
    questions = [json.loads(line) for line in label_bytes.decode("utf-8").splitlines() if line.strip()]
    # Require unique question IDs so labels from two inputs cannot overwrite each other.
    if not questions or len({row["question_id"] for row in questions}) != len(questions):
        parser.error("Supply at least one question and give each question a unique ID.")
    if args.check_labels:
        database, _ = connect(args.collection)
        with database:
            try:
                labels = check_labels(database, questions)
            except ValueError as error:
                sys.exit(str(error))
            finally:
                # The check only reads. Leave the evaluation tables unchanged.
                database.rollback()
        print(f"All {len(labels)} questions identify their evidence pages.")
        sys.exit(0)
    encoder = PassageEncoder()
    reranker = load_reranker() if "hybrid_rerank" in args.configurations else None
    database, _ = connect(args.collection)
    with database:
        results = list(evaluate(database, encoder, questions, args.configurations, args.probes, reranker))
        metadata = run_metadata(database, args, label_bytes, keyword_statistics_ready(database))
    # One JSON document holds the settings, the averages and every question's result.
    print(json.dumps(
        {"metadata": metadata, "summary": summarize(results, METRICS), "results": results}, indent=2
    ))
