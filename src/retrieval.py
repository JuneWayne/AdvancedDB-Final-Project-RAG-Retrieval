"""We find passages by cosine distance, by matching words with BM25 or by combining both rankings."""

import os
from collections import defaultdict
from operator import itemgetter

from database import vector_literal
from passages import words


def load_reranker():
    from sentence_transformers import CrossEncoder

    device = "cuda" if os.environ.get("PATROL_REQUIRE_CUDA") == "1" else None
    return CrossEncoder("BAAI/bge-reranker-base", revision="2cfc18c9415c912f9d8155881c133215df768a70", device=device)


def vector_search(connection, question_vector, hull_number, limit, method, probes):
    # Use the same distance and filters for both plans. Force the intended plan on small samples.
    setting = "enable_indexscan = off" if method == "exact" else "enable_seqscan = off"
    connection.execute("SET LOCAL " + setting)
    connection.execute("SELECT set_config('ivfflat.probes', %s, true)", (str(probes),))
    # A hull filter can leave hybrid fusion with too few vector candidates.
    # Let that shortlist expand while keeping the IVFFlat benchmark's fixed probe budget.
    scan_mode = "relaxed_order" if method == "hybrid" and hull_number else "off"
    connection.execute("SELECT set_config('ivfflat.iterative_scan', %s, true)", (scan_mode,))
    hull_filter = ""
    parameters = [vector_literal(question_vector)]
    if hull_number:
        # Look up the hull for each candidate so PostgreSQL can still walk the cosine index.
        hull_filter = """WHERE (
            SELECT hull_number FROM passages JOIN report_pages USING (page_id)
            WHERE passages.passage_id = passage_embeddings.passage_id) = %s"""
        parameters.append(hull_number)
    parameters.append(limit)
    # pgvector needs an ascending distance operator and a LIMIT to use its IVFFlat index.
    rows = connection.execute(
        f"""
        SELECT passage_id, embedding <=> %s::vector AS distance
        FROM passage_embeddings {hull_filter} ORDER BY distance LIMIT %s
        """,
        parameters,
    ).fetchall()
    connection.execute("SET LOCAL enable_indexscan = on")
    connection.execute("SET LOCAL enable_seqscan = on")
    return [
        row["passage_id"] for row in sorted(rows, key=lambda row: (row["distance"], row["passage_id"]))
    ]


def keyword_matches(connection, question, hull_number, limit, *, cached=False):
    # BM25 uses collection-wide word rarity and length statistics even for a filtered query.
    # k1=1.2 controls repeated matches and b=0.75 adjusts for passage length.
    corpus = "SELECT count(*) AS passage_count, avg(word_count) AS mean_length FROM passages"
    matches = """SELECT word, passage_id, occurrence_count,
                        count(*) OVER (PARTITION BY word) AS passages_with_word
                 FROM keyword_postings WHERE word = ANY(%s)"""
    # The archive uses stored word counts and searches the eight rarest eligible terms from the question.
    if cached:
        corpus = "SELECT passage_count, mean_length FROM archive_corpus_stats"
        matches = """SELECT word, passage_id, occurrence_count, passages_with_word
                     FROM keyword_postings JOIN (
                         SELECT word, passages_with_word FROM archive_term_stats
                         WHERE word = ANY(%s) AND cardinality(ts_lexize('english_stem', word)) > 0
                         ORDER BY passages_with_word, word LIMIT 8
                     ) terms USING (word)"""
    page_join = "JOIN report_pages USING (page_id)" if hull_number else ""
    hull_filter = "WHERE hull_number = %s" if hull_number else ""
    params = [words(question), hull_number, limit] if hull_number else [words(question), limit]
    rows = connection.execute(
        f"""
        WITH corpus AS ({corpus}), word_matches AS ({matches})
        SELECT passage_id, sum(
            ln(1 + (passage_count - passages_with_word + 0.5) / (passages_with_word + 0.5)) *
            occurrence_count * 2.2 /
            (occurrence_count + 1.2 * (0.25 + 0.75 * word_count / nullif(mean_length, 0)))
        ) AS bm25_score
        FROM word_matches JOIN passages USING (passage_id) {page_join}
        CROSS JOIN corpus {hull_filter}
        GROUP BY passage_id ORDER BY bm25_score DESC, passage_id LIMIT %s
        """,
        params,
    ).fetchall()
    return rows


def keyword_search(connection, question, hull_number, limit, *, cached=False):
    rows = keyword_matches(connection, question, hull_number, limit, cached=cached)
    return [row["passage_id"] for row in rows]


def fusion_scores(*rankings):
    """We combine the rank of each passage in the keyword and vector results."""
    scores = defaultdict(float)
    for ranking in rankings:
        for rank, passage_id in enumerate(ranking, start=1):
            # A passage ranked second earns 1/62 from that list. Appearing in both lists adds a second contribution.
            scores[passage_id] += 1 / (60 + rank)
    return sorted(scores.items(), key=lambda item: (-item[1], item[0]))


def fuse_rankings(*rankings):
    return [passage_id for passage_id, _ in fusion_scores(*rankings)]


def first_pages(passages, limit):
    """If two passages come from the same printed page, we keep the one that ranked higher."""
    source_key = itemgetter("hull_number", "pdf_filename", "report_part", "page_number")
    pages = {}
    for passage in passages:
        pages.setdefault(source_key(passage), passage)
        if len(pages) == limit:
            break
    return list(pages.values())


def rerank_passages(reranker, question, passages):
    if not passages:
        return []
    # BGE reads each question and passage together and returns one relevance score per pair.
    pairs = [(question, row["passage_text"]) for row in passages]
    scores = reranker.predict(pairs)
    return sorted(zip(scores, passages, strict=True), key=itemgetter(0), reverse=True)


def retrieve(connection, encoder, question, method, hull_number, probes, limit=5, reranker=None, *, question_vector=None):
    candidate_limit = max(20, limit) if method == "hybrid" or reranker is not None else limit
    ranking = []
    if method != "bm25":
        if question_vector is None:
            question_vector = encoder.encode_question(question)
        ranking = vector_search(
            connection, question_vector, hull_number, candidate_limit, method, probes
        )
    if method in {"bm25", "hybrid"}:
        matches = keyword_search(connection, question, hull_number, candidate_limit)
        ranking = fuse_rankings(ranking, matches) if method == "hybrid" else matches

    # Attach the original text and citation after ranking so joins cannot change the order.
    rows = connection.execute(
        """
        SELECT passage_id, page_id, passage_text, start_character, end_character_exclusive,
               pdf_filename, report_part, page_number, hull_number
        FROM passages JOIN report_pages USING (page_id) WHERE passage_id = ANY(%s::uuid[])
        """,
        (ranking[:candidate_limit],),
    ).fetchall()
    passages_by_id = {row["passage_id"]: row for row in rows}
    passages = [passages_by_id[passage_id] for passage_id in ranking[:candidate_limit]]
    if reranker is not None:
        passages = [row for _, row in rerank_passages(reranker, question, passages)]
    return passages[:limit]
