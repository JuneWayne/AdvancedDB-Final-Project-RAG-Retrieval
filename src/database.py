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
    # Restrict collection names before using them in a schema identifier.
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,39}", collection):
        raise ValueError(
            "Use a collection name with up to 40 lowercase letters, digits or underscores."
        )
    # Return named columns so the search and citation code can read the same rows.
    connection = psycopg.connect(os.environ.get("DATABASE_URL", DEFAULT_DATABASE), row_factory=dict_row)
    # The prefix keeps project collections separate from existing application schemas.
    schema = "patrol_" + collection
    # Resolve collection tables first and pgvector operators in the shared public schema.
    connection.execute(sql.SQL("SET search_path TO {}, public").format(sql.Identifier(schema)))
    # Earlier exports store the OCR pages in a table. New collections use that name for a view.
    legacy = """SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = %s AND c.relname = 'report_pages' AND c.relkind = 'r'"""
    if connection.execute(legacy, (schema,)).fetchone():
        try:
            connection.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (schema,))
            # A concurrent startup can finish the migration while this connection waits.
            if connection.execute(legacy, (schema,)).fetchone():
                connection.execute(SCHEMA_FILE.with_name("migrate_tables.sql").read_text())
                connection.execute(SCHEMA_FILE.with_name("search_views.sql").read_text())
            connection.commit()
        except Exception:
            connection.close()
            raise
    return connection, schema


def create_collection_tables(connection):
    connection.execute(SCHEMA_FILE.read_text())
    connection.execute(SCHEMA_FILE.with_name("search_views.sql").read_text())


def vector_literal(vector):
    # Convert the numeric array to the bracketed syntax that pgvector accepts.
    return str(vector.tolist())


def insert_page(connection, page, dataset_revision, method, encoder):
    page_key = source_page_key(page)
    # Tie the page ID to both the source coordinates and the dataset revision.
    page_id = stable_id(dataset_revision, *page_key)
    text = page["ocr_text"]
    # Store the whole OCR page before splitting it into passages.
    connection.execute(
        """INSERT INTO documents (doc_id, hull_number, pdf_filename, report_part,
               page_number, boat_name, original_ocr_text, ocr_model_name, ocr_character_count,
               source) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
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
    # Add boat context to the model input for each span on the page.
    inputs = [prefix + text[start:end] for start, end, _ in spans]
    # Encode the spans in order so their vectors match their character offsets.
    vectors = encoder.encode(inputs)
    with connection.cursor() as cursor:
        # Pair every span with exactly one vector and assign its position on the page.
        for position, ((start, end, token_count), vector) in enumerate(
            zip(spans, vectors, strict=True)
        ):
            row, postings = passage_rows(page_id, method, position, start, end, token_count, text)
            # Insert the passage before writing rows that reference its ID.
            cursor.execute("INSERT INTO chunks VALUES (%s,%s,%s,%s,%s,%s,%s,%s)", row)
            cursor.execute(
                "INSERT INTO embeddings (chunk_id, vector) VALUES (%s, %s::vector)",
                (row[0], vector_literal(vector)),
            )
            # Write one posting per distinct word for BM25.
            cursor.executemany("INSERT INTO keyword_postings VALUES (%s,%s,%s)", postings)


def import_metadata(connection, metadata_dir):
    """We link a publisher record to a page when its source fields identify one OCR copy."""
    # These three publisher files describe pages, patrol dates and possible events.
    for filename in ("page_signals.csv", "patrol_periods.csv", "event_candidates.csv"):
        with (metadata_dir / filename).open(newline="", encoding="utf-8") as stream:
            for row in csv.DictReader(stream):
                # Match the PDF and hull as well as the page number across report parts.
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
                # A sample collection can omit a page named in the publisher metadata.
                if not pages:
                    continue
                # Refuse an ambiguous citation when the source fields match several pages.
                if len(pages) > 1:
                    raise ValueError(f"Ambiguous source page in {filename}: {row['source_pdf']}")
                page_id = pages[0]["page_id"]
                # Preserve the publisher's full signal record alongside its verdict.
                if filename == "page_signals.csv":
                    connection.execute(
                        "INSERT INTO page_signals VALUES (%s,%s,%s)",
                        (page_id, row["structured_verdict"], Jsonb(row)),
                    )
                elif filename == "patrol_periods.csv":
                    connection.execute(
                        "INSERT INTO patrol_period_candidates VALUES (%s,%s,%s,%s,%s,%s,%s)",
                        (
                            # Use the evidence text to distinguish date candidates on the same page.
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
                    # Keep the event ID and its supporting OCR excerpt together.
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
    # The input fingerprint covers the page file and any supplied metadata.
    sources = [args.pages]
    if args.metadata_dir:
        sources.extend(
            args.metadata_dir / name
            for name in ("page_signals.csv", "patrol_periods.csv", "event_candidates.csv")
        )
    hashes = []
    for path in sources:
        with path.open("rb") as stream:
            # Hash the file bytes so a changed source invalidates a previous build.
            hashes.append(hashlib.file_digest(stream, "sha256").hexdigest())
    fingerprint = ":".join(hashes)
    # Record the inputs and index settings used to identify a repeat build.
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
    # Check for a previous build while holding the collection lock.
    exists = connection.execute("SELECT to_regnamespace(%s) IS NOT NULL AS found", (schema,)).fetchone()
    if exists["found"]:
        previous = connection.execute("SELECT * FROM collection_settings").fetchone()
        # Reuse the collection only when all stored settings match.
        if previous and tuple(previous.values()) == settings:
            return "This collection already contains the same pages and settings."
        raise ValueError(
            "That collection already exists. Choose a new --collection for different inputs."
        )

    connection.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
    # Create the tables before importing any pages.
    create_collection_tables(connection)
    connection.execute("INSERT INTO collection_settings VALUES (%s,%s,%s,%s,%s,%s)", settings)
    # Reuse one encoder across the collection.
    encoder = PassageEncoder()
    with args.pages.open(encoding="utf-8") as stream:
        # Keep the source line number so a malformed page can be found again.
        for line_number, line in enumerate(stream, start=1):
            if line.strip():
                try:
                    insert_page(
                        connection, json.loads(line), args.dataset_revision, args.chunking, encoder
                    )
                except (KeyError, ValueError) as error:
                    raise ValueError(f"{args.pages}, line {line_number}: {error}") from error
    if args.metadata_dir:
        # Resolve the metadata after all source page IDs exist.
        import_metadata(connection, args.metadata_dir)

    # IVFFlat learns its cluster centers from the vectors already in the table.
    passage_count = connection.execute("SELECT count(*) AS total FROM passages").fetchone()["total"]
    # Each requested list needs at least one passage in the training set.
    if passage_count < args.lists:
        raise ValueError(f"Found {passage_count} passages. Choose between 1 and that many lists.")
    # Measure index construction separately from OCR import and encoding.
    started = perf_counter()
    connection.execute(
        sql.SQL("""CREATE INDEX passage_cosine_index ON embeddings
                               USING ivfflat (vector vector_cosine_ops) WITH (lists={})""").format(
            sql.Literal(args.lists)
        )
    )
    build_seconds = perf_counter() - started
    # Refresh planner statistics after the bulk insert and index build.
    connection.execute("ANALYZE embeddings")
    return (
        f"Indexed {passage_count} passages in {schema}. IVFFlat built in {build_seconds:.3f} seconds."
    )
