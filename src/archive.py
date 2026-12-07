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

from database import SCHEMA_FILE, SOURCE_REVISION, connect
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
                if hashlib.file_digest(stream, "sha256").hexdigest() == digest:
                    continue
        url = f"https://huggingface.co/datasets/wfzimmerman/us-submarine-war-patrol-reports/resolve/{SOURCE_REVISION}/{name}"
        partial = path.with_suffix(path.suffix + ".part")
        check = hashlib.sha256()
        with urlopen(url, timeout=120) as response, partial.open("wb") as output:
            while block := response.read(1024 * 1024):
                output.write(block)
                check.update(block)
        if check.hexdigest() != digest:
            raise ValueError(f"The checksum for {name} does not match the published file.")
        partial.replace(path)


def page_batches(path):
    occurrences = Counter()
    with path.open(encoding="utf-8") as source:
        for lines in batched(enumerate(source, 1), GROUP_SIZE):
            batch = []
            for line_number, line in lines:
                row = json.loads(line)
                key = source_page_key(row)
                occurrences[key] += 1
                occurrence = occurrences[key]
                # Keep the original page ID for the first OCR copy and give later copies their own IDs.
                identity = key if occurrence == 1 else (*key, occurrence)
                page_id = stable_id(SOURCE_REVISION, *identity)
                batch.append((line_number, occurrence, page_id, row))
            yield batch


def encode_batch(batch, encoder):
    # Sort by token count to reduce padding. Reuse exact duplicates within this batch.
    spans = []
    inputs = {}
    for line, _, _, row in batch:
        text = row["ocr_text"].replace("\x00", "\ufffd")
        title = passage_prefix(row)
        for position, (start, end, count) in enumerate(split_page(text, encoder.tokenizer, "entries")):
            key = title + text[start:end]
            if key not in inputs:
                inputs[key] = (len(inputs), count)
            spans.append((line, position, start, end, count, inputs[key][0]))
    ordered = sorted(inputs, key=lambda text: inputs[text][1])
    vectors = np.empty((len(inputs), 768), dtype=np.float32)
    for texts in batched(ordered, 64):
        vectors[[inputs[text][0] for text in texts]] = encoder.encode(list(texts))
    return np.asarray(spans, dtype=np.int64).reshape(-1, 6), vectors


def copy_rows(connection, table, rows):
    with connection.cursor().copy(
        sql.SQL("COPY {} FROM STDIN").format(sql.Identifier(table))
    ) as writer:
        for row in rows:
            writer.write_row(row)


def load_sources(connection, directory):
    connection.execute("CREATE SCHEMA patrol_archive")
    connection.execute(SCHEMA_FILE.read_text())
    connection.execute("ALTER TABLE passage_embeddings ALTER COLUMN embedding SET STORAGE PLAIN")
    connection.execute("""
        CREATE TABLE archive_sources (
            source_row integer PRIMARY KEY, page_id uuid UNIQUE REFERENCES report_pages,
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
            provenance.append((line, page_id, offsets))
        copy_rows(connection, "report_pages", pages)
        copy_rows(connection, "archive_sources", provenance)
    for name in FILES:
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
    if (counts["pages"], counts["boats"]) != (PAGE_COUNT, BOAT_COUNT):
        raise ValueError(f"Unexpected archive coverage: {counts}")
    connection.execute(Path(__file__).with_name("archive_metadata.sql").read_text())
    connection.execute("INSERT INTO archive_build(fingerprint) VALUES (%s)", (fingerprint(),))
    connection.commit()
    print(
        f"Loaded {PAGE_COUNT} OCR rows from {BOAT_COUNT} submarines and all three publisher tables.",
        flush=True,
    )


def fingerprint():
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
    pages = {line: (page_id, r["ocr_text"].replace("\x00", "\ufffd")) for line, _, page_id, r in batch}
    passages, postings, embeddings = [], [], []
    # A binary pgvector value starts with the dimension and a reserved 16-bit word.
    if not np.isfinite(vectors).all() or not np.allclose(
        np.linalg.norm(vectors, axis=1), 1, atol=0.001
    ):
        raise ValueError("The encoder returned an invalid passage vector.")
    vector_bytes = vectors.astype(">f4")
    for line, position, start, end, count, vector_index in spans.tolist():
        page_id, text = pages[line]
        row, word_postings = passage_rows(page_id, "entries", position, start, end, count, text)
        passages.append(row)
        postings.extend(word_postings)
        embeddings.append((row[0], b"\x03\x00\x00\x00" + vector_bytes[vector_index].tobytes()))
    copy_rows(connection, "passages", passages)
    copy_rows(connection, "keyword_postings", postings)
    with connection.cursor().copy("COPY passage_embeddings FROM STDIN (FORMAT BINARY)") as writer:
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
    if counts["vectors"] != counts["passages"] or counts["pages"] != PAGE_COUNT:
        raise ValueError(f"Incomplete vector coverage: {counts}")
    connection.execute(Path(__file__).with_name("archive_keywords.sql").read_text())
    connection.execute("SET LOCAL maintenance_work_mem = '384MB'")
    connection.execute("SET LOCAL max_parallel_maintenance_workers = 0")
    started = perf_counter()
    connection.execute(
        sql.SQL("""CREATE INDEX passage_cosine_index ON passage_embeddings
        USING ivfflat (embedding vector_cosine_ops) WITH (lists={})""").format(sql.Literal(LIST_COUNT))
    )
    build_seconds = perf_counter() - started
    for name in ("report_pages", "passages", "passage_embeddings", "keyword_postings"):
        connection.execute(sql.SQL("ANALYZE {}").format(sql.Identifier(name)))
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
        flock(lock, LOCK_EX)
        connection, schema = connect("archive")
        with connection:
            connection.execute("SELECT pg_advisory_lock(hashtext(%s))", (schema,))
            connection.execute("CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public")
            exists = connection.execute("SELECT to_regnamespace(%s) AS schema", (schema,)).fetchone()[
                "schema"
            ]
            if exists:
                marker = connection.execute("SELECT to_regclass('archive_build') AS name").fetchone()
                if not marker["name"]:
                    raise ValueError("The archive schema already exists with a different source.")
                state = connection.execute("SELECT * FROM archive_build").fetchone()
                # A partial build can resume only with the same source files and encoding settings.
                if state["fingerprint"] != fingerprint():
                    raise ValueError("The stored archive uses different source or encoder settings.")
                if connection.execute("SELECT 1 FROM collection_settings").fetchone():
                    if not connection.execute(
                        "SELECT to_regclass('archive_term_stats') AS name"
                    ).fetchone()["name"]:
                        connection.execute(Path(__file__).with_name("archive_keywords.sql").read_text())
                    return
            fetch_sources(directory)
            if not exists:
                load_sources(connection, directory)
            state = connection.execute("SELECT * FROM archive_build").fetchone()
            encoder = None
            for batch in page_batches(directory / "pages.jsonl"):
                if batch[-1][0] <= state["indexed_through"]:
                    continue
                if encoder is None:
                    encoder = PassageEncoder()
                spans, vectors = encode_batch(batch, encoder)
                load_vectors(connection, batch, spans, vectors)
                print(f"Stored vectors through source row {batch[-1][0]}/{PAGE_COUNT}.", flush=True)
            finish_index(connection)


if __name__ == "__main__":
    if os.environ.get("PATROL_COLLECTION", "archive") == "archive":
        build_archive(Path(os.environ.get("PATROL_ARCHIVE_DIR", ".archive")))
