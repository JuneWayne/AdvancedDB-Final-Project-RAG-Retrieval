"""Build a collection of patrol reports or ask it a question."""

import argparse
import json
import sys
from pathlib import Path

import psycopg

from answer import generate_answer
from database import SOURCE_REVISION, build_collection, connect
from passages import PassageEncoder
from retrieval import load_reranker, retrieve

ROOT = Path(__file__).resolve().parent.parent


def positive_integer(value):
    number = int(value)
    # Both list and probe counts need a value of at least one.
    if number < 1:
        raise argparse.ArgumentTypeError("Enter a positive number.")
    return number


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--collection", default="demo", help="Choose the PostgreSQL collection (default: demo)."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build", help="Build the index from a JSONL file of OCR pages.")
    build.add_argument("--pages", type=Path, default=ROOT / "data/sample-pages.jsonl")
    # Include the source revision in every page ID built by this command.
    build.add_argument("--dataset-revision", default=SOURCE_REVISION)
    build.add_argument("--chunking", choices=["windows", "entries"], default="entries")
    # Set the number of lists at build time.
    build.add_argument("--lists", type=positive_integer, default=4)
    build.add_argument(
        "--metadata-dir", type=Path, help="Read the three publisher CSV files from this directory."
    )

    ask = commands.add_parser("ask", help="Ask a question about an indexed collection.")
    ask.add_argument("question")
    # The CLI defaults to a vector search. The archive website also runs BM25.
    ask.add_argument("--method", choices=["exact", "ivfflat", "bm25", "hybrid"], default="ivfflat")
    ask.add_argument("--hull", help="Search one submarine by hull number, such as SS-116.")
    # Set how many lists the search visits for this question.
    ask.add_argument("--probes", type=positive_integer, default=2)
    ask.add_argument(
        "--rerank", action="store_true", help="Use BAAI/bge-reranker-base to score the shortlisted passages."
    )
    ask.add_argument(
        "--search-only", action="store_true", help="Show the passages and skip the Qwen answer."
    )
    ask.add_argument("--json", action="store_true", help="Return the results as one JSON object.")
    return parser.parse_args()


def main():
    args = arguments()
    connection, schema = connect(args.collection)
    with connection:
        # Both commands use the selected collection so a sample build can coexist with the full archive.
        if args.command == "build":
            print(build_collection(connection, schema, args))
            return
        if not args.question.strip():
            raise ValueError("Enter a nonempty question.")
        # Check for the requested schema before loading model weights.
        if not connection.execute(
            "SELECT to_regnamespace(%s) IS NOT NULL AS found", (schema,)
        ).fetchone()["found"]:
            raise ValueError(f"Build collection {args.collection!r} before sending a question.")
        # Keyword search needs only the database. Load neural models for the selected method.
        encoder = None if args.method == "bm25" else PassageEncoder()
        # Load BGE only when the command requests a second ranking.
        reranker = load_reranker() if args.rerank else None
        passages = retrieve(
            connection, encoder, args.question, args.method, args.hull, args.probes, reranker=reranker
        )

    # The generator can reuse the GPU memory that retrieval occupied.
    del encoder, reranker
    result = {"question": args.question, "passages": passages}
    # Search-only callers can inspect the retrieved evidence without starting Qwen.
    if not args.search_only:
        result["answer"], result["citations"] = generate_answer(args.question, passages)
    if args.json:
        print(json.dumps(result, default=str, ensure_ascii=False))
        return

    if args.search_only:
        for row in passages:
            print(
                f"{row['pdf_filename']}, part {row['report_part']}, page {row['page_number']}\n"
                f"{row['passage_text']}\n"
            )
        if not passages:
            print("No passages matched.")
    else:
        print(result["answer"])
        for row in result["citations"]:
            print(
                f"[{row['source_number']}] {row['pdf_filename']}, part {row['report_part']}, "
                f"page {row['page_number']}"
            )


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, psycopg.Error) as error:
        sys.exit(str(error))
