"""We time passage lookups and measure how IVFFlat recall and speed change with the number of lists searched."""

import argparse
import json
import random
import sys
from datetime import datetime, timezone
from pathlib import Path
from statistics import median
from time import perf_counter

from psycopg import Rollback, sql

from database import connect
from eval_metrics import NEIGHBOR_K, neighbor_recall
from evaluate import keyword_statistics_ready
from passages import PassageEncoder
from retrieval import fusion_scores, keyword_matches, vector_search

QUESTIONS = Path(__file__).resolve().parents[1] / "data/timing-questions.txt"
METHODS = ("exact", "ivfflat", "bm25", "hybrid")
# Doubling the probe count traces the recall and speed curve from one list upward.
DEFAULT_PROBES = (1, 2, 4, 8, 16, 32)


def lookup(connection, method, question, vector, probes, cached_keywords=True):
    if method in ("exact", "ivfflat"):
        # Request ten passage IDs for both cosine methods.
        return vector_search(connection, vector, None, NEIGHBOR_K, method, probes)
    # Hybrid search combines two longer lists before taking ten results, as in the archive search.
    limit = 32 if method == "hybrid" else NEIGHBOR_K
    dense = vector_search(connection, vector, None, limit, "ivfflat", probes) if method == "hybrid" else []
    # Use the same precomputed word statistics as the full archive API.
    keywords = [
        row["passage_id"]
        for row in keyword_matches(connection, question, None, limit, cached=cached_keywords)
    ]
    if method == "bm25":
        return keywords
    # Stop timing hybrid retrieval at the fused ranking before BGE or Qwen runs.
    return [passage_id for passage_id, _ in fusion_scores(dense, keywords)[:NEIGHBOR_K]]


def time_index_build(connection, lists):
    """We build a second IVFFlat index with the archive's settings, time it and roll it back."""
    with connection.transaction():
        # Use the memory settings of the archive build so the two times are comparable.
        connection.execute("SET LOCAL maintenance_work_mem = '384MB'")
        connection.execute("SET LOCAL max_parallel_maintenance_workers = 0")
        started = perf_counter()
        connection.execute(
            sql.SQL("""CREATE INDEX benchmark_cosine_index ON embeddings
                       USING ivfflat (vector vector_cosine_ops) WITH (lists={})""").format(sql.Literal(lists))
        )
        seconds = perf_counter() - started
        # Discard the copy. The live index and the search trace stay unchanged.
        raise Rollback()
    return seconds


def benchmark(connection, questions, vectors, probes, cached_keywords=True):
    times = {method: [] for method in METHODS}
    overlaps = []
    with connection.transaction():
        # Keep each probe setting's measurements read-only.
        connection.execute("SET TRANSACTION READ ONLY")
        for run in range(3):
            for i, (question, vector) in enumerate(zip(questions, vectors, strict=True)):
                order = list(METHODS)
                # Vary the order between rounds and keep it repeatable across probe settings.
                random.Random(run * 100 + i).shuffle(order)
                # Keep all four rankings for this question so their passage IDs can be compared.
                rankings = {}
                for method in order:
                    start = perf_counter()
                    rankings[method] = lookup(connection, method, question, vector, probes, cached_keywords)
                    if run:  # The first round warms the database cache.
                        times[method].append(perf_counter() - start)
                # Measure neighbor overlap once per question to avoid counting repeat runs twice.
                if run == 1:
                    overlaps.append(neighbor_recall(rankings["ivfflat"], rankings["exact"]))
    comparable = [overlap for overlap in overlaps if overlap is not None]
    return {
        "questions": len(questions),
        "probes": probes,
        "samples_per_method": len(times["exact"]),
        # Convert elapsed seconds to milliseconds for the latency table.
        "median_ms": {m: round(median(t) * 1000, 2) for m, t in times.items()},
        # Divide completed queries by total retrieval time for each method.
        "queries_per_second": {m: round(len(t) / sum(t), 2) for m, t in times.items()},
        f"index_recall_at_{NEIGHBOR_K}": sum(comparable) / len(comparable) if comparable else None,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--collection", default="archive")
    parser.add_argument(
        "--probes", nargs="+", type=int, default=list(DEFAULT_PROBES),
        help="IVFFlat probe counts to measure, one setting after another",
    )
    parser.add_argument(
        "--time-build", action="store_true",
        help="Also time a fresh IVFFlat build in a transaction that is rolled back",
    )
    args = parser.parse_args()
    if min(args.probes) < 1:
        parser.error("--probes must be positive")
    questions = [line for line in QUESTIONS.read_text().splitlines() if line.strip()]
    encoder = PassageEncoder()
    # Encode each question once so the timer measures retrieval.
    vectors = [encoder.encode_question(question) for question in questions]
    connection, _ = connect(args.collection)
    with connection:
        lists = connection.execute("SELECT index_lists FROM collection_settings").fetchone()["index_lists"]
        passages = connection.execute("SELECT count(*) AS total FROM embeddings").fetchone()["total"]
        cached_keywords = keyword_statistics_ready(connection)
        # Keep the search path and start each measurement below in its own transaction.
        connection.commit()
        build_seconds = time_index_build(connection, lists) if args.time_build else None
        results = []
        for probes in sorted(set(args.probes)):
            results.append(benchmark(connection, questions, vectors, probes, cached_keywords))
            print(f"Measured {probes} probe(s).", file=sys.stderr, flush=True)
    print(json.dumps({
        "metadata": {
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "collection": args.collection,
            "index_lists": lists,
            "indexed_passages": passages,
            "questions_file": QUESTIONS.name,
        },
        "index_build_seconds": build_seconds,
        "results": results,
    }, indent=2))
