"""We store the original OCR pages and build their search index in PostgreSQL."""

import csv
import hashlib
import json
import os
import re
from pathlib import Path
from time import perf_counter

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from passages import (
    EMBEDDING_MODEL,
    EMBEDDING_REVISION,
    PassageEncoder,
    passage_prefix,
    passage_rows,
    source_page_key,
    split_page,
    stable_id,
)

SOURCE_REVISION = "2669c1d8ef4f01065b569985948587d2e9cb60c8"
DEFAULT_DATABASE = "postgresql://patrol:patrol_local@127.0.0.1:55432/patrol_reports"
SCHEMA_FILE = Path(__file__).with_name("schema.sql")


def connect(collection):
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,39}", collection):
        raise ValueError(
            "Use a collection name with up to 40 lowercase letters, digits or underscores."
        )
    connection = psycopg.connect(os.environ.get("DATABASE_URL", DEFAULT_DATABASE), row_factory=dict_row)
    # The prefix keeps project collections separate from existing application schemas.
    schema = "patrol_" + collection
    connection.execute(sql.SQL("SET search_path TO {}, public").format(sql.Identifier(schema)))
    return connection, schema


def vector_literal(vector):
    return str(vector.tolist())


def insert_page(connection, page, dataset_revision, method, encoder):
    page_key = source_page_key(page)
    page_id = stable_id(dataset_revision, *page_key)
    text = page["ocr_text"]
    connection.execute(
        """INSERT INTO report_pages (page_id, hull_number, pdf_filename, report_part,
               page_number, boat_name, original_ocr_text, ocr_model_name, ocr_character_count,
               source_description) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            page_id,
            *page_key,
            page["boat_name"],
            text,
            page["ocr_model"],
            page["ocr_chars"],
            page["source"],
        ),
    )
    # Keep the source page even when its OCR has no tokens to index.
    spans = list(split_page(text, encoder.tokenizer, method))
    if not spans:
        return

    # Embed the boat title for context but keep the original passage as the evidence.
    prefix = passage_prefix(page)
    inputs = [prefix + text[start:end] for start, end, _ in spans]
    vectors = encoder.encode(inputs)
    with connection.cursor() as cursor:
        for position, ((start, end, token_count), vector) in enumerate(
            zip(spans, vectors, strict=True)
        ):
            row, postings = passage_rows(page_id, method, position, start, end, token_count, text)
            cursor.execute("INSERT INTO passages VALUES (%s,%s,%s,%s,%s,%s,%s,%s)", row)
            cursor.execute(
                "INSERT INTO passage_embeddings VALUES (%s, %s::vector)",
                (row[0], vector_literal(vector)),
            )
            cursor.executemany("INSERT INTO keyword_postings VALUES (%s,%s,%s)", postings)


def import_metadata(connection, metadata_dir):
    """We link a publisher record to a page when its source fields identify one OCR copy."""
    for filename in ("page_signals.csv", "patrol_periods.csv", "event_candidates.csv"):
        with (metadata_dir / filename).open(newline="", encoding="utf-8") as stream:
            for row in csv.DictReader(stream):
                pages = connection.execute(
                    """SELECT page_id FROM report_pages WHERE hull_number=%s AND pdf_filename=%s
                       AND page_number=%s AND (%s::text IS NULL OR report_part=%s)""",
                    (
                        row["hull_number"],
                        row["source_pdf"],
                        row.get("page") or row["source_page"],
                        row.get("part"),
                        row.get("part"),
                    ),
                ).fetchall()
                if not pages:
                    continue
                if len(pages) > 1:
                    raise ValueError(f"Ambiguous source page in {filename}: {row['source_pdf']}")
                page_id = pages[0]["page_id"]
                if filename == "page_signals.csv":
                    connection.execute(
                        "INSERT INTO page_signals VALUES (%s,%s,%s)",
                        (page_id, row["structured_verdict"], Jsonb(row)),
                    )
                elif filename == "patrol_periods.csv":
                    connection.execute(
                        "INSERT INTO patrol_period_candidates VALUES (%s,%s,%s,%s,%s,%s,%s)",
                        (
                            stable_id(str(page_id), row["evidence"]),
                            page_id,
                            row["patrol_number"],
                            row["start_date_text"],
                            row["end_date_text"],
                            row["evidence"],
                            row["confidence"] or None,
                        ),
                    )
                else:
                    connection.execute(
                        "INSERT INTO event_candidates VALUES (%s,%s,%s,%s,%s)",
                        (
                            row["event_id"],
                            page_id,
                            row["event_tags"],
                            row["evidence_snippet"],
                            row["confidence"] or None,
                        ),
                    )


def build_collection(connection, schema, args):
    sources = [args.pages]
    if args.metadata_dir:
        sources.extend(
            args.metadata_dir / name
            for name in ("page_signals.csv", "patrol_periods.csv", "event_candidates.csv")
        )
    hashes = []
    for path in sources:
        with path.open("rb") as stream:
            hashes.append(hashlib.file_digest(stream, "sha256").hexdigest())
    fingerprint = ":".join(hashes)
    settings = (
        args.dataset_revision,
        args.chunking,
        EMBEDDING_MODEL,
        EMBEDDING_REVISION,
        args.lists,
        fingerprint,
    )

    # A transaction publishes the entire collection at once, even if two builds start together.
    # Serialize builds for this collection before checking whether its schema exists.
    connection.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (schema,))
    connection.execute("CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public")
    exists = connection.execute("SELECT to_regnamespace(%s) IS NOT NULL AS found", (schema,)).fetchone()
    if exists["found"]:
        previous = connection.execute("SELECT * FROM collection_settings").fetchone()
        if previous and tuple(previous.values()) == settings:
            return "This collection already contains the same pages and settings."
        raise ValueError(
            "That collection already exists. Choose a new --collection for different inputs."
        )

    connection.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
    connection.execute(SCHEMA_FILE.read_text())
    connection.execute("INSERT INTO collection_settings VALUES (%s,%s,%s,%s,%s,%s)", settings)
    encoder = PassageEncoder()
    with args.pages.open(encoding="utf-8") as stream:
        for line_number, line in enumerate(stream, start=1):
            if line.strip():
                try:
                    insert_page(
                        connection, json.loads(line), args.dataset_revision, args.chunking, encoder
                    )
                except (KeyError, ValueError) as error:
                    raise ValueError(f"{args.pages}, line {line_number}: {error}") from error
    if args.metadata_dir:
        import_metadata(connection, args.metadata_dir)

    # IVFFlat learns its cluster centers from the vectors already in the table.
    passage_count = connection.execute("SELECT count(*) AS total FROM passages").fetchone()["total"]
    if passage_count < args.lists:
        raise ValueError(f"Found {passage_count} passages. Choose between 1 and that many lists.")
    started = perf_counter()
    connection.execute(
        sql.SQL("""CREATE INDEX passage_cosine_index ON passage_embeddings
                               USING ivfflat (embedding vector_cosine_ops) WITH (lists={})""").format(
            sql.Literal(args.lists)
        )
    )
    build_seconds = perf_counter() - started
    connection.execute("ANALYZE passage_embeddings")
    return (
        f"Indexed {passage_count} passages in {schema}. IVFFlat built in {build_seconds:.3f} seconds."
    )
