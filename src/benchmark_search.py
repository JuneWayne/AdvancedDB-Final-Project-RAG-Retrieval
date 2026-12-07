"""Compare passage lookup times on the full archive using the same question vectors."""

import argparse
import json
import random
from pathlib import Path
from statistics import mean, median
from time import perf_counter

from database import connect
from passages import PassageEncoder
from retrieval import fusion_scores, keyword_matches, vector_search

QUESTIONS = Path(__file__).resolve().parents[1] / "data/timing-questions.txt"
METHODS = ("exact", "ivfflat", "bm25", "hybrid")


def lookup(connection, method, question, vector, probes):
    if method in ("exact", "ivfflat"):
        # Request ten passage IDs for both cosine methods.
        return vector_search(connection, vector, None, 10, method, probes)
    # Hybrid search combines two longer lists before taking ten results, as in the archive search.
    limit = 32 if method == "hybrid" else 10
    dense = vector_search(connection, vector, None, limit, "ivfflat", probes) if method == "hybrid" else []
    # Use the same precomputed word statistics as the full archive API.
    keywords = [row["passage_id"] for row in keyword_matches(connection, question, None, limit, cached=True)]
    if method == "bm25":
        return keywords
    # Stop timing hybrid retrieval at the fused ranking before BGE or Qwen runs.
    return [passage_id for passage_id, _ in fusion_scores(dense, keywords)[:10]]


def benchmark(probes):
    questions = QUESTIONS.read_text().splitlines()
    encoder = PassageEncoder()
    # Encode each question once so the timer measures retrieval.
    vectors = [encoder.encode_question(question) for question in questions]
    times = {method: [] for method in METHODS}
    overlaps = []
    connection, _ = connect("archive")
    with connection:
        # Keep the benchmark read-only across all rounds.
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
                    rankings[method] = lookup(connection, method, question, vector, probes)
                    if run:  # The first round warms the database cache.
                        times[method].append(perf_counter() - start)
                # Measure neighbor overlap once per question to avoid counting repeat runs twice.
                if run == 1:
                    overlaps.append(len(set(rankings["ivfflat"]) & set(rankings["exact"])) / 10)
    return {
        "questions": len(questions),
        "probes": probes,
        "samples_per_method": len(times["exact"]),
        # Convert elapsed seconds to milliseconds for the latency table.
        "median_ms": {m: round(median(t) * 1000, 2) for m, t in times.items()},
        # Divide completed queries by total retrieval time for each method.
        "queries_per_second": {m: round(len(t) / sum(t), 2) for m, t in times.items()},
        "index_recall_at_10": mean(overlaps),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--probes", type=int, default=2)
    args = parser.parse_args()
    if args.probes < 1:
        parser.error("--probes must be positive")
    print(json.dumps(benchmark(args.probes)))
