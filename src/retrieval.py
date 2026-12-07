"""We find passages by cosine distance, by matching words with BM25 or by combining both rankings."""

import os
from collections import defaultdict
from operator import itemgetter

from database import vector_literal
from passages import words

RERANKER_MODEL = "BAAI/bge-reranker-base"
RERANKER_REVISION = "2cfc18c9415c912f9d8155881c133215df768a70"


def load_reranker():
    from sentence_transformers import CrossEncoder

    # Use CUDA explicitly when the deployment requires GPU inference.
    device = "cuda" if os.environ.get("PATROL_REQUIRE_CUDA") == "1" else None
    # Pin the cross-encoder revision so its scores remain comparable across runs.
    return CrossEncoder(RERANKER_MODEL, revision=RERANKER_REVISION, device=device)


def vector_search(connection, question_vector, hull_number, limit, method, probes):
    # Use the same distance and filters for both plans. Force the intended plan on small samples.
    setting = "enable_indexscan = off" if method == "exact" else "enable_seqscan = off"
    # Limit the planner change to the transaction that runs this search.
    connection.execute("SET LOCAL " + setting)
    # The probe count sets how many nearby lists the initial search can inspect.
    connection.execute("SELECT set_config('ivfflat.probes', %s, true)", (str(probes),))
    # A hull filter can leave hybrid fusion with too few vector candidates.
    # Let that shortlist expand while keeping the IVFFlat benchmark's fixed probe budget.
    scan_mode = "relaxed_order" if method == "hybrid" and hull_number else "off"
    connection.execute("SELECT set_config('ivfflat.iterative_scan', %s, true)", (scan_mode,))
    hull_filter = ""
    # Bind the vector first because it appears before the optional hull filter in SQL.
    parameters = [vector_literal(question_vector)]
    if hull_number:
        # Look up the hull for each candidate so PostgreSQL can still walk the cosine index.
        hull_filter = """WHERE (
            SELECT hull_number FROM passages JOIN report_pages USING (page_id)
            WHERE passages.passage_id = passage_embeddings.passage_id) = %s"""
        parameters.append(hull_number)
    # Apply the candidate limit after any hull restriction.
    parameters.append(limit)
    # pgvector needs an ascending distance operator and a LIMIT to use its IVFFlat index.
    rows = connection.execute(
        f"""
        SELECT passage_id, embedding <=> %s::vector AS distance
        FROM passage_embeddings {hull_filter} ORDER BY distance LIMIT %s
        """,
        parameters,
    ).fetchall()
    # Restore both scan types for the keyword and metadata queries that follow.
    connection.execute("SET LOCAL enable_indexscan = on")
    connection.execute("SET LOCAL enable_seqscan = on")
    # Give equal distances a repeatable order using the passage ID.
    return [
        row["passage_id"] for row in sorted(rows, key=lambda row: (row["distance"], row["passage_id"]))
    ]


def keyword_matches(connection, question, hull_number, limit, *, cached=False):
    # BM25 uses collection-wide word rarity and length statistics even for a filtered query.
    # k1=1.2 controls repeated matches and b=0.75 adjusts for passage length.
    corpus = "SELECT count(*) AS passage_count, avg(word_count) AS mean_length FROM passages"
    # Count how many passages contain each query word to estimate its rarity.
    matches = """SELECT word, passage_id, occurrence_count,
                        count(*) OVER (PARTITION BY word) AS passages_with_word
                 FROM keyword_postings WHERE word = ANY(%s)"""
    # The archive uses stored word counts and searches the eight rarest eligible terms from the question.
    if cached:
        # Read collection statistics from the full archive's precomputed tables.
        corpus = "SELECT passage_count, mean_length FROM archive_corpus_stats"
        matches = """SELECT word, passage_id, occurrence_count, passages_with_word
                     FROM keyword_postings JOIN (
                         SELECT word, passages_with_word FROM archive_term_stats
                         WHERE word = ANY(%s) AND cardinality(ts_lexize('english_stem', word)) > 0
                         ORDER BY passages_with_word, word LIMIT 8
                     ) terms USING (word)"""
    # Only a hull-specific question needs the extra join to source pages.
    page_join = "JOIN report_pages USING (page_id)" if hull_number else ""
    hull_filter = "WHERE hull_number = %s" if hull_number else ""
    # Match the order of SQL placeholders for each filter configuration.
    params = [words(question), hull_number, limit] if hull_number else [words(question), limit]
    # Sum the word contributions per passage after adjusting for its length.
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
    # Fusion uses each passage's position in this list.
    return [row["passage_id"] for row in rows]


def fusion_scores(*rankings):
    """We combine the rank of each passage in the keyword and vector results."""
    # Accumulate contributions under the same ID across both rankings.
    scores = defaultdict(float)
    for ranking in rankings:
        # The first hit in each list has rank one.
        for rank, passage_id in enumerate(ranking, start=1):
            # A passage ranked second earns 1/62 from that list. Appearing in both lists adds a second contribution.
            scores[passage_id] += 1 / (60 + rank)
    # Sort by total contribution and use the ID to break ties.
    return sorted(scores.items(), key=lambda item: (-item[1], item[0]))


def fuse_rankings(*rankings):
    return [passage_id for passage_id, _ in fusion_scores(*rankings)]


def first_pages(passages, limit):
    """If two passages come from the same printed page, we keep the one that ranked higher."""
    # Identify a printed page across repeat copies of the same report.
    source_key = itemgetter("hull_number", "pdf_filename", "report_part", "page_number")
    pages = {}
    for passage in passages:
        # Keep the first passage encountered for each printed page.
        pages.setdefault(source_key(passage), passage)
        # Stop once enough distinct pages have evidence.
        if len(pages) == limit:
            break
    return list(pages.values())


def rerank_passages(reranker, question, passages):
    # Skip model inference when neither search returns candidates.
    if not passages:
        return []
    # BGE reads each question and passage together and returns one relevance score per pair.
    pairs = [(question, row["passage_text"]) for row in passages]
    # Score all pairs in their original order to keep each score attached to its passage.
    scores = reranker.predict(pairs)
    # Sort by decreasing relevance and reject a mismatch in the number of scores.
    return sorted(zip(scores, passages, strict=True), key=itemgetter(0), reverse=True)


def retrieve(connection, encoder, question, method, hull_number, probes, limit=5, reranker=None, *, question_vector=None):
    # Fetch extra candidates so fusion or reranking can change which passages reach the answer.
    candidate_limit = max(20, limit) if method == "hybrid" or reranker is not None else limit
    ranking = []
    if method != "bm25":
        # Evaluation can supply one precomputed query vector to several methods.
        if question_vector is None:
            question_vector = encoder.encode_question(question)
        ranking = vector_search(
            connection, question_vector, hull_number, candidate_limit, method, probes
        )
    if method in {"bm25", "hybrid"}:
        # Keyword search uses the original question text.
        matches = keyword_search(connection, question, hull_number, candidate_limit)
        # Combine positions only when both retrieval methods participate.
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
    # Key rows by ID because the database can return them in any order.
    passages_by_id = {row["passage_id"]: row for row in rows}
    # Restore the retrieval order before passing the shortlist to BGE.
    passages = [passages_by_id[passage_id] for passage_id in ranking[:candidate_limit]]
    if reranker is not None:
        passages = [row for _, row in rerank_passages(reranker, question, passages)]
    # Apply the requested result count after the final ranking.
    return passages[:limit]
