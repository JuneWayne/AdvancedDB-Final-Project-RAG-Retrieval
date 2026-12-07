"""We check whether the search finds the passages a reader marked as evidence."""

import argparse
import json
from collections import defaultdict
from pathlib import Path
from time import perf_counter

from database import connect
from passages import PassageEncoder
from retrieval import retrieve, vector_search


def save_question(connection, question):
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
    # Replace only this question's labels. A bad quote rolls back the whole import.
    connection.execute("DELETE FROM evidence_spans WHERE question_id=%s", (question["question_id"],))
    # Deduplicate labels that identify the same quote at the same location.
    spans = set()
    for label in question["evidence"]:
        quote = label["quote"]
        # Match the source coordinates and require the quote to appear in the OCR.
        pages = connection.execute(
            """
            SELECT page_id, original_ocr_text FROM report_pages p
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
        ).fetchall()
        # Reject a label when several pages or several offsets could satisfy it.
        if not quote or len(pages) != 1 or pages[0]["original_ocr_text"].count(quote) != 1:
            raise ValueError(
                f"Evidence must identify one quote on one page for {question['question_id']}."
            )
        page = pages[0]
        # Store the quote location on the page so the same label works with different passage sizes.
        start = page["original_ocr_text"].index(quote)
        # Save an exclusive end offset to match the passage slicing convention.
        spans.add((page["page_id"], start, start + len(quote)))
    # A recall fraction needs at least one labeled span.
    if not spans:
        raise ValueError("Each evaluation question needs at least one evidence span.")
    with connection.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO evidence_spans VALUES (%s,%s,%s,%s)",
            [(question["question_id"], *span) for span in spans],
        )
    return spans


def evidence_scores(spans, passages):
    # Overlapping passages can contain the same quote. It counts once toward recall.
    covered = set()
    # A question gets zero reciprocal rank when its top five contain no labeled evidence.
    reciprocal_rank = 0
    # Examine only the first five results in retrieval order.
    for rank, passage in enumerate(passages[:5], start=1):
        for page_id, start, end in spans:
            # Count a hit only when this passage contains the entire labeled quote.
            if (
                page_id == passage["page_id"]
                and passage["start_character"] <= start
                and passage["end_character_exclusive"] >= end
            ):
                covered.add((page_id, start, end))
                # Only the first passage that contains a complete evidence span sets the reciprocal rank.
                if reciprocal_rank == 0:
                    reciprocal_rank = 1 / rank
    # Divide by the number of distinct labeled spans for this question.
    return len(covered) / len(spans), reciprocal_rank


def evaluate(connection, questions, method, probes):
    encoder = PassageEncoder()
    # Keep separate results for each named set of questions.
    groups = defaultdict(list)
    for question in questions:
        spans = save_question(connection, question)
        text = question["question_text"]
        # Time just the database index query. The reference uses exactly the same question vector.
        vector = encoder.encode_question(text)
        # Use the ten closest passages across the entire index as the reference.
        reference = vector_search(connection, vector, None, 10, "exact", probes)
        start = perf_counter()
        approximate = vector_search(connection, vector, None, 10, "ivfflat", probes)
        search_seconds = perf_counter() - start
        # Count the exact neighbors recovered by the approximate search.
        index_recall = len(set(approximate) & set(reference)) / 10 if len(reference) == 10 else None
        # Reuse the question vector when testing the selected retrieval method.
        passages = retrieve(connection, encoder, text, method, None, probes, question_vector=vector)
        # Score the results against the reader's labels independently of index recall.
        recall, reciprocal_rank = evidence_scores(spans, passages)
        groups[question["question_set"]].append((recall, reciprocal_rank, index_recall, search_seconds))

    for name, scores in groups.items():
        recalls, ranks, neighbor_recalls, times = zip(*scores)
        # Omit undersized reference sets from the ten-neighbor average.
        comparable = [score for score in neighbor_recalls if score is not None]
        yield {
            "question_set": name,
            "question_count": len(scores),
            "retrieval_method": method,
            "probes": probes,
            # Average each question's recall so questions carry equal weight.
            "recall_at_5": sum(recalls) / len(scores),
            # Average first-hit reciprocal ranks across the question set.
            "mrr_at_5": sum(ranks) / len(scores),
            "index_recall_at_10": sum(comparable) / len(comparable) if comparable else None,
            # Use total elapsed index time to calculate throughput.
            "ivfflat_queries_per_second": len(times) / sum(times),
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("labels", type=Path, help="JSONL questions with exact source quotes")
    parser.add_argument("--collection", default="demo")
    parser.add_argument("--method", choices=["exact", "ivfflat", "bm25", "hybrid"], default="ivfflat")
    parser.add_argument("--probes", type=int, default=2)
    args = parser.parse_args()
    if args.probes < 1:
        parser.error("--probes must be positive")
    database, schema = connect(args.collection)
    with database, args.labels.open(encoding="utf-8") as stream:
        questions = [json.loads(line) for line in stream if line.strip()]
        # Require unique question IDs so labels from two inputs cannot overwrite each other.
        if not questions or len({row["question_id"] for row in questions}) != len(questions):
            parser.error("Supply at least one question and give each question a unique ID.")
        for result in evaluate(database, questions, args.method, args.probes):
            print(json.dumps(result))
