"""We build the full OCR archive in batches so we can resume after an interruption."""

import csv
import hashlib
import json
import os
from collections import Counter
from fcntl import LOCK_EX, flock
from itertools import batched
from pathlib import Path
from time import perf_counter
from urllib.request import urlopen

import numpy as np
from psycopg import sql

from database import SOURCE_REVISION, connect, create_collection_tables
from passages import (
    EMBEDDING_MODEL,
    EMBEDDING_REVISION,
    OVERLAP_TOKENS,
    WINDOW_TOKENS,
    PassageEncoder,
    passage_prefix,
    passage_rows,
    source_page_key,
    split_page,
    stable_id,
)

# Use the expected digests to check both cached and downloaded files.
FILES = {
    "pages.jsonl": "9f2fbd63f34e796ae8cd23a93e0968183f93a0279afe6aa5fe12a92fec52c024",
    "page_signals.csv": "e93c2d2b4dda0bddb4890c29c63ac3601df44e89b608b98c0d473423aa4414d2",
    "patrol_periods.csv": "0e10f8ebffcff49dbbcbbef9d1cb64f873ed7efd4e4b930b0417614aee2330bc",
    "event_candidates.csv": "91e93fdf877fc18bac11d62c0f1e8bbfdd042d7b5a1bfa6a90503043f48ece1b",
}
PAGE_COUNT = 52886
BOAT_COUNT = 251
LIST_COUNT = 512
GROUP_SIZE = 128


def fetch_sources(directory):
    directory.mkdir(parents=True, exist_ok=True)
    for name, digest in FILES.items():
        path = directory / name
        if path.exists():
            with path.open("rb") as stream:
                # Reuse a local file only when its bytes match the pinned archive.
                if hashlib.file_digest(stream, "sha256").hexdigest() == digest:
                    continue
        url = f"https://huggingface.co/datasets/wfzimmerman/us-submarine-war-patrol-reports/resolve/{SOURCE_REVISION}/{name}"
        # Write to a temporary path until the complete file passes its checksum.
        partial = path.with_suffix(path.suffix + ".part")
        check = hashlib.sha256()
        with urlopen(url, timeout=120) as response, partial.open("wb") as output:
            # Read a megabyte at a time so large downloads fit in memory.
            while block := response.read(1024 * 1024):
                output.write(block)
                # Hash each block as it arrives to avoid reading the file twice.
                check.update(block)
        if check.hexdigest() != digest:
            raise ValueError(f"The checksum for {name} does not match the published file.")
        # Replace the cached copy only after verification succeeds.
        partial.replace(path)


def page_batches(path):
    # Count repeated source pages across batch boundaries.
    occurrences = Counter()
    with path.open(encoding="utf-8") as source:
        # Preserve the original one-based line numbers for resume checkpoints.
        for lines in batched(enumerate(source, 1), GROUP_SIZE):
            batch = []
            for line_number, line in lines:
                row = json.loads(line)
                # Group OCR copies by hull, PDF, report part and printed page number.
                key = source_page_key(row)
                occurrences[key] += 1
                occurrence = occurrences[key]
                # Keep the original page ID for the first OCR copy and give later copies their own IDs.
                identity = key if occurrence == 1 else (*key, occurrence)
                # Scope each copy's ID to the pinned dataset release.
                page_id = stable_id(SOURCE_REVISION, *identity)
                batch.append((line_number, occurrence, page_id, row))
            yield batch


def encode_batch(batch, encoder):
    # Sort by token count to reduce padding. Reuse exact duplicates within this batch.
    spans = []
    inputs = {}
    for line, _, _, row in batch:
        # Replace null characters before calculating offsets so they match the stored text.
        text = row["ocr_text"].replace("\x00", "\ufffd")
        title = passage_prefix(row)
        for position, (start, end, count) in enumerate(split_page(text, encoder.tokenizer, "entries")):
            # Include the boat title in the key because it changes the embedding.
            key = title + text[start:end]
            if key not in inputs:
                # Keep each unique input's vector slot and token length.
                inputs[key] = (len(inputs), count)
            # Let repeated text reuse a vector while retaining every original passage location.
            spans.append((line, position, start, end, count, inputs[key][0]))
    ordered = sorted(inputs, key=lambda text: inputs[text][1])
    # Allocate one 768-dimensional row for each unique model input.
    vectors = np.empty((len(inputs), 768), dtype=np.float32)
    for texts in batched(ordered, 64):
        # Write the sorted results into the slots recorded before sorting.
        vectors[[inputs[text][0] for text in texts]] = encoder.encode(list(texts))
    # Keep six columns even when a batch contains no spans.
    return np.asarray(spans, dtype=np.int64).reshape(-1, 6), vectors


def copy_rows(connection, table, rows, columns=()):
    # Stream rows through PostgreSQL COPY to avoid one SQL command per row.
    fields = sql.SQL("({})").format(sql.SQL(", ").join(map(sql.Identifier, columns))) if columns else sql.SQL("")
    with connection.cursor().copy(
        sql.SQL("COPY {}{} FROM STDIN").format(sql.Identifier(table), fields)
    ) as writer:
        for row in rows:
            writer.write_row(row)


def load_sources(connection, directory):
    connection.execute("CREATE SCHEMA patrol_archive")
    create_collection_tables(connection)
    # Keep the vector bytes in the table row for scans across all embeddings.
    connection.execute("ALTER TABLE embeddings ALTER COLUMN vector SET STORAGE PLAIN")
    # Track source positions, publisher records and import progress alongside the searchable tables.
    connection.execute("""
        CREATE TABLE archive_sources (
            source_row integer PRIMARY KEY, page_id uuid UNIQUE REFERENCES documents,
            null_offsets integer[] NOT NULL
        );
        CREATE TABLE publisher_records (
            source_file text NOT NULL, source_row integer NOT NULL, record jsonb NOT NULL,
            PRIMARY KEY (source_file, source_row)
        );
        CREATE TABLE archive_build (
            fingerprint text PRIMARY KEY, indexed_through integer NOT NULL DEFAULT 0
        )
    """)
    for batch in page_batches(directory / "pages.jsonl"):
        pages, provenance = [], []
        for line, occurrence, page_id, r in batch:
            text = r["ocr_text"]
            pages.append(
                (
                    page_id,
                    r["hull_number"],
                    r["boat_name"],
                    r["source_pdf"],
                    str(r["part"]),
                    r["page"],
                    text.replace("\x00", "\ufffd"),
                    r["ocr_model"],
                    r["ocr_chars"],
                    r["source"],
                    occurrence,
                )
            )
            # PostgreSQL text cannot contain a null character. These positions let us recover it from the stored text.
            offsets = [i for i, c in enumerate(text) if c == "\x00"] if "\x00" in text else []
            # Keep null positions tied to the original JSONL line and its page ID.
            provenance.append((line, page_id, offsets))
        copy_rows(connection, "documents", pages, (
            "doc_id", "hull_number", "boat_name", "pdf_filename", "report_part", "page_number",
            "original_ocr_text", "ocr_model_name", "ocr_character_count", "source", "source_occurrence",
        ))
        # Insert the provenance rows after the page IDs they reference.
        copy_rows(connection, "archive_sources", provenance)
    for name in FILES:
        # Preserve the original publisher metadata before linking it to searchable pages.
        if name.endswith(".csv"):
            with (directory / name).open(encoding="utf-8", newline="") as source:
                copy_rows(
                    connection,
                    "publisher_records",
                    (
                        (name, line, json.dumps(row, ensure_ascii=False))
                        for line, row in enumerate(csv.DictReader(source), 1)
                    ),
                )
    counts = connection.execute("""
        SELECT count(*) AS pages, count(DISTINCT hull_number) AS boats FROM report_pages
    """).fetchone()
    # Check page and boat totals against the pinned release before encoding.
    if (counts["pages"], counts["boats"]) != (PAGE_COUNT, BOAT_COUNT):
        raise ValueError(f"Unexpected archive coverage: {counts}")
    # Link the imported metadata to its source pages.
    connection.execute(Path(__file__).with_name("archive_metadata.sql").read_text())
    # Save the build signature so a later run can verify its checkpoint.
    connection.execute("INSERT INTO archive_build(fingerprint) VALUES (%s)", (fingerprint(),))
    connection.commit()
    print(
        f"Loaded {PAGE_COUNT} OCR rows from {BOAT_COUNT} submarines and all three publisher tables.",
        flush=True,
    )


def fingerprint():
    # Include batch size because checkpoint positions follow batch boundaries.
    return ":".join(
        [
            SOURCE_REVISION,
            EMBEDDING_REVISION,
            str(WINDOW_TOKENS),
            str(OVERLAP_TOKENS),
            str(GROUP_SIZE),
            "entries",
            *FILES.values(),
        ]
    )


def load_vectors(connection, batch, spans, vectors):
    # Map the source line in each span back to its stored page ID and OCR.
    pages = {line: (page_id, r["ocr_text"].replace("\x00", "\ufffd")) for line, _, page_id, r in batch}
    passages, postings, embeddings = [], [], []
    # A binary pgvector value starts with the dimension and a reserved 16-bit word.
    # Reject invalid numbers or a vector whose length differs from one beyond tolerance.
    if not np.isfinite(vectors).all() or not np.allclose(
        np.linalg.norm(vectors, axis=1), 1, atol=0.001
    ):
        raise ValueError("The encoder returned an invalid passage vector.")
    # PostgreSQL binary COPY expects each float in network byte order.
    vector_bytes = vectors.astype(">f4")
    for line, position, start, end, count, vector_index in spans.tolist():
        page_id, text = pages[line]
        # Use the same passage IDs and word counts as the smaller collection builder.
        row, word_postings = passage_rows(page_id, "entries", position, start, end, count, text)
        passages.append(row)
        postings.extend(word_postings)
        # Prefix the vector bytes with the dimension 768 and a reserved zero word.
        embeddings.append((row[0], b"\x03\x00\x00\x00" + vector_bytes[vector_index].tobytes()))
    copy_rows(connection, "chunks", passages)
    copy_rows(connection, "keyword_postings", postings)
    with connection.cursor().copy("COPY embeddings (chunk_id, vector) FROM STDIN (FORMAT BINARY)") as writer:
        # Send the prepared vector bytes directly through the binary COPY writer.
        writer.set_types(["uuid", "bytea"])
        for row in embeddings:
            writer.write_row(row)
    # Commit the checkpoint with its vectors so a restart can resume at the next source row.
    connection.execute("UPDATE archive_build SET indexed_through=%s", (batch[-1][0],))
    connection.commit()


def finish_index(connection):
    counts = connection.execute("""
        SELECT (SELECT count(*) FROM passage_embeddings) AS vectors,
               count(*) AS passages, count(DISTINCT page_id) AS pages FROM passages
    """).fetchone()
    # Require one vector per passage and at least one passage from every source page.
    if counts["vectors"] != counts["passages"] or counts["pages"] != PAGE_COUNT:
        raise ValueError(f"Incomplete vector coverage: {counts}")
    # Compute collection and word statistics once for archive BM25 queries.
    connection.execute(Path(__file__).with_name("archive_keywords.sql").read_text())
    connection.execute("SET LOCAL maintenance_work_mem = '384MB'")
    connection.execute("SET LOCAL max_parallel_maintenance_workers = 0")
    started = perf_counter()
    # Train the cosine index after the complete set of vectors is available.
    connection.execute(
        sql.SQL("""CREATE INDEX passage_cosine_index ON embeddings
        USING ivfflat (vector vector_cosine_ops) WITH (lists={})""").format(sql.Literal(LIST_COUNT))
    )
    build_seconds = perf_counter() - started
    # Update the planner's estimates for each table used by retrieval.
    for name in ("documents", "chunks", "embeddings", "keyword_postings"):
        connection.execute(sql.SQL("ANALYZE {}").format(sql.Identifier(name)))
    # Record the completed build settings in the same transaction as the index.
    connection.execute(
        "INSERT INTO collection_settings VALUES (%s,%s,%s,%s,%s,%s)",
        (
            SOURCE_REVISION,
            "entries",
            EMBEDDING_MODEL,
            EMBEDDING_REVISION,
            LIST_COUNT,
            ":".join(FILES.values()),
        ),
    )
    connection.commit()
    print(f"Built IVFFlat for {counts['vectors']} passages in {build_seconds:.3f} seconds.", flush=True)


def build_archive(directory):
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / "build.lock").open("a") as lock:
        # Serialize builds that share this download directory.
        flock(lock, LOCK_EX)
        connection, schema = connect("archive")
        with connection:
            # Protect the database even when two builders use different download directories.
            connection.execute("SELECT pg_advisory_lock(hashtext(%s))", (schema,))
            connection.execute("CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public")
            exists = connection.execute("SELECT to_regnamespace(%s) AS schema", (schema,)).fetchone()[
                "schema"
            ]
            if exists:
                # Check that this schema belongs to the resumable archive builder.
                marker = connection.execute("SELECT to_regclass('archive_build') AS name").fetchone()
                if not marker["name"]:
                    raise ValueError("The archive schema already exists with a different source.")
                state = connection.execute("SELECT * FROM archive_build").fetchone()
                # A partial build can resume only with the same source files and encoding settings.
                if state["fingerprint"] != fingerprint():
                    raise ValueError("The stored archive uses different source or encoder settings.")
                # A completed collection can reuse its vectors and index.
                if connection.execute("SELECT 1 FROM collection_settings").fetchone():
                    if not connection.execute(
                        "SELECT to_regclass('archive_term_stats') AS name"
                    ).fetchone()["name"]:
                        # Supply the cached BM25 statistics for an older completed build.
                        connection.execute(Path(__file__).with_name("archive_keywords.sql").read_text())
                    return
            fetch_sources(directory)
            # Import source pages only when the schema has not been created yet.
            if not exists:
                load_sources(connection, directory)
            state = connection.execute("SELECT * FROM archive_build").fetchone()
            encoder = None
            for batch in page_batches(directory / "pages.jsonl"):
                # Skip batches whose vectors and checkpoint already committed together.
                if batch[-1][0] <= state["indexed_through"]:
                    continue
                # Delay model loading until the first unfinished batch.
                if encoder is None:
                    encoder = PassageEncoder()
                spans, vectors = encode_batch(batch, encoder)
                load_vectors(connection, batch, spans, vectors)
                print(f"Stored vectors through source row {batch[-1][0]}/{PAGE_COUNT}.", flush=True)
            # Build the search index once all remaining batches have committed.
            finish_index(connection)


if __name__ == "__main__":
    if os.environ.get("PATROL_COLLECTION", "archive") == "archive":
        build_archive(Path(os.environ.get("PATROL_ARCHIVE_DIR", ".archive")))
