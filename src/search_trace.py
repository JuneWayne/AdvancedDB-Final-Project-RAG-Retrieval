"""We read the IVFFlat index to show which clusters and passages the search used."""

import struct
from functools import lru_cache
from operator import itemgetter

import numpy as np

from database import vector_literal
from retrieval import first_pages, fusion_scores, keyword_matches

# PostgreSQL 17 page and index tuple layouts; pgvector 0.8 IVFFlat format version 1.
# https://github.com/pgvector/pgvector/blob/v0.8.7/src/ivfflat.h
# https://github.com/postgres/postgres/blob/REL_17_STABLE/src/include/storage/itemid.h
END_OF_CHAIN = 0xFFFFFFFF
COMPARISON_LIMIT = 100


def prepare_trace(connection):
    """At startup we use pageinspect to read the stored IVFFlat centers and cluster membership."""
    # Allow only one snapshot builder per collection at a time.
    connection.execute("SELECT pg_advisory_xact_lock(hashtext(current_schema() || '/ivf-trace'))")
    # Keep embedding rows stable while reading their physical locations.
    connection.execute("LOCK TABLE embeddings IN SHARE MODE")
    # Read the index identity and its size in PostgreSQL blocks.
    index_file = connection.execute("""
        SELECT pg_relation_filenode('passage_cosine_index') AS file_id,
               'passage_cosine_index'::regclass::text AS index_name,
               pg_relation_size('passage_cosine_index') / current_setting('block_size')::int AS blocks
        """).fetchone()
    # Store the physical centers and the cluster assigned to each passage.
    connection.execute("""
        CREATE TABLE IF NOT EXISTS ivf_trace_centers (
            cluster_id integer PRIMARY KEY, center vector(768) NOT NULL, index_file oid NOT NULL
        );
        CREATE TABLE IF NOT EXISTS ivf_trace_members (
            passage_id uuid PRIMARY KEY REFERENCES chunks, cluster_id integer NOT NULL
                REFERENCES ivf_trace_centers
        )""")
    # A matching file ID means the snapshot belongs to this index build.
    if connection.execute(
        "SELECT 1 FROM ivf_trace_centers WHERE index_file = %s LIMIT 1", (index_file["file_id"],)
    ).fetchone():
        return

    # The server has no SQL view of IVFFlat cluster centers. Read the physical index once.
    # After REINDEX, the new file ID triggers a fresh snapshot in the same transaction.
    connection.execute("CREATE EXTENSION IF NOT EXISTS pageinspect WITH SCHEMA public")
    # Discard the old snapshot before inserting the replacement rows.
    connection.execute("TRUNCATE ivf_trace_members, ivf_trace_centers")

    @lru_cache(maxsize=4)
    def block_group(start):
        # Read adjacent blocks together to reduce database round trips.
        rows = connection.execute(
            """SELECT public.get_raw_page(%s, n) AS bytes
               FROM generate_series(%s::bigint, %s::bigint) n ORDER BY n""",
            (index_file["index_name"], start, min(start + 128, index_file["blocks"]) - 1),
        )
        return [row["bytes"] for row in rows]

    def read_block(block_number):
        # Round down to the first block in this group of 128.
        start = block_number // 128 * 128
        # Use the offset within the cached group to locate the requested block.
        return block_group(start)[block_number - start]

    meta = read_block(0)
    # Read the index signature, layout version, vector width and number of clusters.
    magic, version, dimensions, list_count = struct.unpack_from("<IIHH", meta, 24)
    # Verify the format before interpreting offsets inside the file.
    if (magic, version, dimensions) != (0x14FF1A7, 1, 768):
        raise ValueError("The trace requires a little-endian pgvector IVFFlat v1 index on vector(768).")

    def list_items(first_block):
        block_number = first_block
        # Follow the block chain until its end marker.
        while block_number != END_OF_CHAIN:
            block = read_block(block_number)
            # Locate the end of the line pointers and the start of the page metadata.
            lower, _, special = struct.unpack_from("<HHH", block, 12)
            # Read the link to the next block from the metadata area.
            next_block, _, page_id = struct.unpack_from("<IHH", block, special)
            if page_id != 0xFF84:
                raise ValueError("The index contains an unexpected IVFFlat page.")
            # Four-byte line pointers follow the 24-byte PostgreSQL page header.
            for pointer in range(24, lower, 4):
                flags = struct.unpack_from("<I", block, pointer)[0]
                if (flags >> 15) & 3 == 1:  # LP_NORMAL
                    # The low 15 bits hold the byte offset of the tuple.
                    offset = flags & 0x7FFF
                    # The upper bits hold its length in bytes.
                    yield block[offset : offset + (flags >> 17)]
            block_number = next_block

    # Index tuples point to heap locations. Translate those into stable passage IDs.
    locations = {
        row["location"]: row["passage_id"]
        for row in connection.execute(
            "SELECT ctid::text AS location, chunk_id AS passage_id FROM embeddings"
        )
    }
    members = []
    centers = []
    # Block one starts the cluster directory. Assign one ID per center in directory order.
    for cluster_id, item in enumerate(list_items(1), start=1):
        # The start of the directory entry points to the first block of members.
        first_member_block = struct.unpack_from("<I", item)[0]
        if struct.unpack_from("<H", item, 12)[0] != dimensions:
            raise ValueError("IVFFlat center dimensions disagree with the index header.")
        # Read the center coordinates directly as 32-bit floats.
        center = np.frombuffer(item, dtype="<f4", count=dimensions, offset=16)
        centers.append((cluster_id, vector_literal(center), index_file["file_id"]))
        for entry in list_items(first_member_block):
            # A tuple identifies its table row by a block number and slot.
            high, low, slot = struct.unpack_from("<HHH", entry)
            # Combine the two halves of the block number to recover the table row address.
            passage_id = locations.pop(f"({high * 65536 + low},{slot})", None)
            if passage_id is not None:
                members.append((passage_id, cluster_id))
    # Require every visible embedding and every expected center to appear in the snapshot.
    if locations or len(centers) != list_count:
        raise ValueError("The IVFFlat snapshot does not cover every indexed passage and cluster.")

    with connection.cursor() as cursor:
        cursor.executemany("INSERT INTO ivf_trace_centers VALUES (%s,%s::vector,%s)", centers)
        # Stream the larger membership table after writing its parent centers.
        with cursor.copy("COPY ivf_trace_members (passage_id, cluster_id) FROM STDIN") as copy:
            for member in members:
                copy.write_row(member)
    # Index membership by cluster so queries can find its passages directly.
    connection.execute(
        "CREATE INDEX IF NOT EXISTS trace_list_members ON ivf_trace_members (cluster_id, passage_id)"
    )
    connection.execute("ANALYZE ivf_trace_members")


def score_passages(connection, query, limit, *, exact):
    """We return the same score fields for exact search and IVFFlat so we can compare their results."""
    # Only the bare ascending distance operator is eligible for pgvector's ANN index.
    # Sorting by descending similarity makes PostgreSQL score every vector before the display limit.
    order = "cosine_similarity DESC, passage_id" if exact else "embedding <=> %(query)s::vector"
    rows = connection.execute(
        f"""
        WITH scored AS MATERIALIZED (
            SELECT passage_id, 1 - (embedding <=> %(query)s::vector) AS cosine_similarity,
                   -(embedding <#> %(query)s::vector) AS dot_product, vector_norm(embedding) AS vector_norm
            FROM passage_embeddings ORDER BY {order} LIMIT %(limit)s
        )
        SELECT passage_id, cluster_id, page_id, position_on_page, pdf_filename, page_number, boat_name, hull_number, report_part,
               cosine_similarity, dot_product, vector_norm
        FROM scored JOIN ivf_trace_members USING (passage_id) JOIN passages USING (passage_id)
             JOIN report_pages USING (page_id)
        ORDER BY cosine_similarity DESC, passage_id
        """,
        {"query": query, "limit": limit},
    ).fetchall()
    # Record one-based cosine ranks before any reranking occurs.
    for rank, row in enumerate(rows, start=1):
        row["rank"] = rank
    return rows


def cluster_sizes(connection):
    # Membership is fixed for this index. Count it once when the map loads.
    return {row["cluster_id"]: row["n"] for row in connection.execute("""
        SELECT cluster_id, count(*) AS n FROM ivf_trace_members GROUP BY cluster_id
    """)}


def search_trace(connection, query_vector, probes=2, *, comparison_future=None, sizes=None, on_clusters=None,
                 on_center_batch=None, on_candidates=None):
    """We record the passages the index searched and keep the highest-ranked passage from each page."""
    # Convert the query to the same precision as the stored embeddings.
    query = vector_literal(np.asarray(query_vector, dtype=np.float32))
    # Rank the actual stored centers without visiting every passage.
    # Report the running leaders as we read the center scores in index directory order.
    cursor = connection.execute("""
        SELECT cluster_id, center <#> %s::vector AS distance,
               1 - (center <=> %s::vector) AS cosine_similarity
        FROM ivf_trace_centers ORDER BY cluster_id
    """, (query, query))
    clusters = []
    order = itemgetter("distance", "cluster_id")
    while batch := cursor.fetchmany(64):
        clusters.extend(batch)
        if on_center_batch:
            leaders = sorted(clusters, key=order)[:max(1, probes)]
            on_center_batch(batch, leaders, len(clusters))
    clusters.sort(key=order)
    if not clusters:
        raise ValueError("Build the IVFFlat trace before searching.")
    if sizes is None:
        sizes = cluster_sizes(connection)
    for cluster in clusters:
        cluster["passage_count"] = sizes.get(cluster["cluster_id"], 0)
    indexed_count = sum(cluster["passage_count"] for cluster in clusters)
    # Keep the probe count within the number of clusters in this index.
    probe_count = min(max(1, probes), len(clusters))
    query_norm = float(np.linalg.norm(np.asarray(query_vector, dtype=np.float64)))

    # LIMIT covers the whole collection so the native index returns every row in the probed clusters.
    connection.execute("SET LOCAL enable_seqscan = off")
    # Let this loop control when the search expands into another cluster.
    connection.execute("SET LOCAL ivfflat.iterative_scan = off")
    while True:
        if on_clusters:
            # Publish likely clusters before the native passage scan, including any expansion.
            on_clusters(clusters, [c["cluster_id"] for c in clusters[:probe_count]], False)
        connection.execute("SELECT set_config('ivfflat.probes', %s, true)", (str(probe_count),))
        candidates = score_passages(connection, query, indexed_count, exact=False)
        # Several passages from one printed page count as one candidate page here.
        best_passages = first_pages(candidates, 5)
        if len(best_passages) >= 5 or probe_count == len(clusters):
            break
        # Search one additional cluster if the current results cover too few pages.
        probe_count += 1
    # Let the planner choose its normal scan for later queries.
    connection.execute("SET LOCAL enable_seqscan = on")

    # A centroid tie can change the last selected cluster. Use the actual scan membership.
    probed = {row["cluster_id"] for row in candidates}
    for cluster in clusters:
        # An empty cluster has no returned passage to identify it.
        if len(probed) < probe_count and cluster["passage_count"] == 0:
            probed.add(cluster["cluster_id"])
    # Check the recorded cluster count against the actual probe budget.
    if len(probed) != probe_count:
        raise ValueError("The database query did not scan the requested number of IVFFlat clusters.")
    for index, cluster in enumerate(clusters):
        cluster["nearest"] = index == 0
        cluster["probed"] = cluster["cluster_id"] in probed

    if on_clusters:
        # Resolve centroid ties using the clusters that actually returned passages.
        on_clusters(clusters, [c["cluster_id"] for c in clusters if c["probed"]], True)

    if on_candidates:
        # These are the real cosine hits forwarded to reciprocal rank fusion.
        on_candidates(candidates[:32])

    # Exact comparisons also include vectors outside the probed clusters and never select a result.
    comparisons = (
        # Reuse the exact scan running on a separate connection when available.
        comparison_future.result()
        if comparison_future is not None
        else score_passages(connection, query, COMPARISON_LIMIT, exact=True)
    )
    for row in comparisons:
        row["probed"] = row["cluster_id"] in probed

    # Fetch full OCR only for the five distinct pages that the UI actually displays.
    documents = fetch_documents(connection, [item["passage_id"] for item in best_passages], query)
    return {
        "dimensions": len(query_vector),
        "indexed_count": indexed_count,
        "probes": probe_count,
        "query_norm": query_norm,
        "clusters": clusters,
        "candidates": candidates,
        "comparisons": comparisons,
        "comparison_limit": COMPARISON_LIMIT,
        "documents": documents,
    }


def fetch_documents(connection, passage_ids, query):
    # Fetch both the matching excerpt and the complete OCR page behind its citation.
    rows = connection.execute(
        """
        SELECT passage_id, page_id, position_on_page, passage_text, original_ocr_text, start_character,
               end_character_exclusive, pdf_filename, report_part, page_number, hull_number, boat_name,
               coalesce((to_jsonb(report_pages)->>'source_occurrence')::int, 1) AS source_occurrence,
               cluster_id, 1 - (embedding <=> %s::vector) AS cosine_similarity
        FROM passages JOIN report_pages USING (page_id) JOIN passage_embeddings USING (passage_id)
             JOIN ivf_trace_members USING (passage_id) WHERE passage_id = ANY(%s::uuid[])
        """,
        (query, passage_ids),
    ).fetchall()
    # The SQL join can return rows in any order. Restore the order of the requested IDs.
    by_id = {row["passage_id"]: row for row in rows}
    return [by_id[passage_id] for passage_id in passage_ids]


def hybrid_candidates(connection, question, vector, candidates):
    limit = 32
    # Use the best 32 cosine hits from the clusters the index actually searched.
    dense_ids = [row["passage_id"] for row in candidates[:limit]]
    # Retrieve keyword hits independently so they can add passages outside those clusters.
    matches = keyword_matches(connection, question, None, limit, cached=True)
    # Keep BM25's ranked order and its raw scores for the same passage IDs.
    bm25 = {row["passage_id"]: float(row["bm25_score"]) for row in matches}
    # Give BGE the first 32 passages from the combined vector and keyword rankings.
    shortlist = fusion_scores(dense_ids, bm25)[:limit]
    # Load model inputs in the order chosen by reciprocal rank fusion.
    documents = fetch_documents(connection, [pid for pid, _ in shortlist], vector_literal(vector))
    for doc, (pid, score) in zip(documents, shortlist, strict=True):
        # Leave BM25 absent for passages that entered through vector search alone.
        doc.update(bm25_score=bm25.get(pid), fusion_score=score)
    return documents


class ClusterMap:
    """We use two fixed axes to draw the stored passage vectors and each new question on the same map."""

    def __init__(self, connection):
        self.sizes = cluster_sizes(connection)
        centers = connection.execute(
            "SELECT cluster_id, center::text AS vector FROM ivf_trace_centers ORDER BY cluster_id"
        ).fetchall()
        if len(centers) > 16:
            members = connection.execute("""
                SELECT s.passage_id, c.cluster_id, e.embedding::text AS vector,
                       r.pdf_filename, r.page_number, r.boat_name, r.report_part, p.position_on_page
                FROM ivf_trace_centers c CROSS JOIN LATERAL (
                    SELECT passage_id FROM ivf_trace_members WHERE cluster_id = c.cluster_id
                    ORDER BY passage_id LIMIT 4
                ) s JOIN passage_embeddings e USING (passage_id)
                JOIN passages p USING (passage_id) JOIN report_pages r USING (page_id)
                ORDER BY c.cluster_id, s.passage_id
            """).fetchall()
        else:
            members = connection.execute("""
            SELECT passage_id, cluster_id, embedding::text AS vector, pdf_filename,
                   page_number, position_on_page, boat_name, report_part
            FROM ivf_trace_members JOIN passage_embeddings USING (passage_id)
                 JOIN passages USING (passage_id) JOIN report_pages USING (page_id)
            ORDER BY passage_id LIMIT 400
            """).fetchall()
        rows = centers + members
        vectors = np.array([np.fromstring(row.pop("vector")[1:-1], sep=",") for row in rows])
        self.mean = vectors.mean(axis=0)
        centered = vectors - self.mean
        # Fit the display once per index. Retrieval still uses all 768 dimensions.
        _, _, axes = np.linalg.svd(centered, full_matrices=False)
        self.axes = axes[:2].T
        for row, point in zip(rows, centered @ self.axes, strict=True):
            row["xy"] = point.tolist()
        self.data = {"centers": centers, "members": members}

    def passage_points(self, connection, rows):
        # Apply the same projection as the background map to the actual retrieved passage IDs.
        ids = [row["passage_id"] for row in rows]
        vectors = connection.execute("""
            SELECT passage_id, embedding::text AS vector FROM passage_embeddings
            WHERE passage_id = ANY(%s::uuid[])
        """, (ids,)).fetchall()
        xy = {v["passage_id"]: self.project(np.fromstring(v["vector"][1:-1], sep=","))
              for v in vectors}
        return [dict(passage_id=row["passage_id"], cluster_id=row["cluster_id"],
                     boat_name=row["boat_name"], report_part=row["report_part"],
                     page_number=row["page_number"], position_on_page=row["position_on_page"],
                     xy=xy[row["passage_id"]]) for row in rows]

    def project(self, vector):
        return ((vector - self.mean) @ self.axes).tolist()
