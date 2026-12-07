"""We build a sample collection and ask two patrol questions from separate terminal processes."""

import json
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

from psycopg import sql

from database import connect

ROOT = Path(__file__).resolve().parent.parent
CLI = [sys.executable, str(ROOT / "src/report_search.py")]


def ask(collection, question, *options):
    command = [*CLI, "--collection", collection, "ask", question, *options, "--json"]
    # Read the actual CLI response from a separate process.
    return json.loads(subprocess.check_output(command, text=True))


def check_answers(collection):
    question = json.loads((ROOT / "data/patrol-date-question.jsonl").read_text())["question_text"]
    # A later invocation must use the persisted index and return the supporting page.
    reply = ask(collection, question)
    # Ignore capitalization when checking the generated dates.
    answer = reply["answer"].casefold()
    if "july 18, 1942" not in answer or "august 6, 1942" not in answer:
        raise AssertionError(f"Unexpected answer: {reply['answer']}")
    # Check the cited page and its date line as well as the dates in the answer.
    supports_answer = any(
        row["pdf_filename"] == "SS-116_S-11.pdf"
        and row["page_number"] == 24
        and "PERIOD FROM JULY 18, 1942 to AUGUST 6, 1942." in row["passage_text"]
        for row in reply["citations"]
    )
    if not supports_answer:
        raise AssertionError("The answer did not cite the date line on S-11 page 24.")
    print(reply["answer"])
    # This report has adjacent first- and second-patrol records with different dates.
    follow_up = ask(
        collection,
        "What dates did S-13 report for its first war patrol?",
        "--method",
        "hybrid",
        "--hull",
        "SS-118",
    )
    # Require the first patrol's date line from the correct part of S-13's record.
    if not any(
        row["pdf_filename"] == "SS-118_S-13.pdf"
        and row["page_number"] == 5
        and "30 may, 1942 to 20 june, 1942" in row["supporting_quote"].casefold()
        for row in follow_up["citations"]
    ):
        raise AssertionError(f"Expected S-13's first patrol on page 5: {follow_up['answer']}")
    print(follow_up["answer"])
    print("Verified both answers against their original date lines.")


def main():
    # Give each run a fresh schema so a previous build cannot hide an ingestion failure.
    collection = "test_" + uuid4().hex
    # Build through the same entry point that a teammate would use.
    subprocess.run([*CLI, "--collection", collection, "build"], check=True)
    try:
        check_answers(collection)
    finally:
        # Remove this run's temporary collection even when the answer check fails.
        connection, schema = connect(collection)
        with connection:
            connection.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


if __name__ == "__main__":
    main()
