"""We serve the search API and the local copy of the GitHub Pages site here."""

import json
import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from mimetypes import guess_type
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit
from uuid import uuid4

from answer import generate_answer
from database import SOURCE_REVISION, build_collection, connect, vector_literal
from passages import PassageEncoder
from retrieval import first_pages, load_reranker, rerank_passages
from search_trace import (
    COMPARISON_LIMIT,
    ClusterMap,
    hybrid_candidates,
    prepare_trace,
    score_passages,
    search_trace,
)

logger = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parent.parent
COLLECTION = os.getenv("PATROL_COLLECTION", "archive")
PAGES_ORIGIN = os.getenv("PAGES_ORIGIN", "https://junewayne.github.io")
WEB = ROOT / "web"
ASSETS = {"index.html", "app.js", "config.js", "sea.js", "style.css", "assets/submarine.jpg"}
jobs = {}
jobs_lock = threading.Lock()
worker = ThreadPoolExecutor(max_workers=1)
answer_worker = ThreadPoolExecutor(max_workers=1)
encoder = None
reranker = None
cluster_map = None


def initialize():
    global encoder, cluster_map, reranker
    connection, schema = connect(COLLECTION)
    with connection:
        exists = connection.execute("SELECT to_regnamespace(%s) AS name", (schema,)).fetchone()["name"]
        if not exists:
            if COLLECTION != "demo":
                raise ValueError(f"Build the {COLLECTION!r} collection before starting the web server.")
            settings = SimpleNamespace(
                pages=ROOT / "data/sample-pages.jsonl",
                dataset_revision=SOURCE_REVISION,
                metadata_dir=None,
                lists=4,
                chunking="entries",
            )
            build_collection(connection, schema, settings)
        prepare_trace(connection)
        cluster_map = ClusterMap(connection)
        coverage = connection.execute("""
            SELECT count(*) AS pages, count(DISTINCT hull_number) AS boats,
                   (SELECT count(*) FROM passage_embeddings) AS passages FROM report_pages
        """).fetchone()
        cluster_map.data["coverage"] = dict(collection=COLLECTION, **coverage)
    encoder = PassageEncoder()
    reranker = load_reranker()


def update(job_id, stage, **fields):
    with jobs_lock:
        jobs[job_id].update(stage=stage, **fields)


def exact_scan(vector):
    connection, _ = connect(COLLECTION)
    with connection:
        connection.execute("SET TRANSACTION READ ONLY")
        return score_passages(connection, vector_literal(vector), COMPARISON_LIMIT, exact=True)


def answer_search(job_id, question, documents):
    with jobs_lock:
        job = jobs.get(job_id)
        # An edit can cancel a queued answer before the model is free to generate it.
        if not job or job["stage"] != "waiting":
            return
        job["stage"] = "answering"
    try:
        answer, citations = generate_answer(question, documents)
        references = [
            {
                "number": row["source_number"],
                "pdf": row["pdf_filename"],
                "page": row["page_number"],
                "source_occurrence": row.get("source_occurrence", 1),
            }
            for row in citations
        ]
        update(job_id, "done", answer=answer, citations=references)
    except Exception:
        logger.exception("Answer %s failed", job_id)
        update(
            job_id,
            "error",
            error="Qwen could not finish the answer. The retrieved pages are available below.",
        )


def run_search(job_id, question, preview):
    try:
        update(job_id, "encoding")
        vector = encoder.encode_question(question)
        update(job_id, "searching", query_xy=cluster_map.project(vector))
        connection, _ = connect(COLLECTION)
        # Use separate database sessions so the exact scan and IVFFlat can run together.
        with connection, ThreadPoolExecutor(max_workers=1) as scans:
            comparisons = scans.submit(exact_scan, vector)
            connection.execute("SET TRANSACTION READ ONLY")
            trace = search_trace(connection, vector, comparison_future=comparisons)
            # The browser draws from the map sample. Avoid sending whole IVFFlat lists on each poll.
            trace["candidate_count"] = len(trace["candidates"])
            trace["candidates"] = trace["candidates"][:COMPARISON_LIMIT]
            update(job_id, "reranking", trace=trace)
            documents = trace["documents"]
            if COLLECTION == "archive":
                documents = hybrid_candidates(connection, question, vector, trace["candidates"])
        # Publish a new snapshot after each inference batch. Polling clients can skip snapshots.
        ranking = []
        for doc in documents:
            row = {
                key: doc[key] for key in (
                    "passage_id", "boat_name", "pdf_filename", "report_part", "page_number",
                    "position_on_page", "source_occurrence", "cosine_similarity",
                )
            }
            row.update(
                excerpt=" ".join(doc["passage_text"].split())[:180],
                bm25_score=doc.get("bm25_score"), fusion_score=doc.get("fusion_score"), rerank_score=None,
            )
            ranking.append(row)
        scores = {}
        trace = {**trace, "ranking": ranking, "scored_count": 0}
        update(job_id, "reranking", trace=trace)
        for start in range(0, len(documents), 4):
            batch = documents[start:start + 4]
            for score, doc in rerank_passages(reranker, question, batch):
                scores[doc["passage_id"]] = float(score)
            trace = {**trace, "ranking": [
                dict(row, rerank_score=scores.get(row["passage_id"])) for row in ranking
            ], "scored_count": len(scores)}
            update(job_id, "reranking", trace=trace)
        scored = [dict(doc, rerank_score=scores[doc["passage_id"]]) for doc in documents]
        documents = first_pages(sorted(scored, key=lambda doc: -doc["rerank_score"]), 5)
        for rank, doc in enumerate(sorted(documents, key=lambda row: -row["cosine_similarity"]), 1):
            doc["cosine_rank"] = rank
        # Replace the snapshot atomically while clients may still be reading the original cosine order.
        update(job_id, "ready" if preview else "waiting", trace={**trace, "documents": documents})
        if not preview:
            answer_worker.submit(answer_search, job_id, question, documents)
    except Exception:
        logger.exception("Search %s failed", job_id)
        update(job_id, "error", error="Search failed. Check the Docker API log.")


def request_answer(job_id, *, cancel=False):
    with jobs_lock:
        job = jobs.get(job_id)
        if not job:
            return 404, {"error": "Search expired."}
        if cancel:
            if job["stage"] == "waiting":
                job["stage"] = "cancelled"
        # Reuse the passages from the finished preview when the reader asks for an answer.
        elif job["stage"] == "ready":
            if sum(j["stage"] in {"waiting", "answering"} for j in jobs.values()) >= 4:
                return 429, {"error": "The answer queue is full. Press Search to retry."}
            job["stage"] = "waiting"
            answer_worker.submit(answer_search, job_id, job["question"], job["trace"]["documents"])
        elif job["stage"] not in {"waiting", "answering", "done"}:
            return 409, {"error": "The ranked passages are unavailable."}
    return 200, {"id": job_id}


def submit_search(question, preview):
    terminal = {"done", "ready", "error", "cancelled"}
    # Bound the queue and discard old results. Models process one question at a time.
    with jobs_lock:
        now = time.monotonic()
        finished = [key for key, job in jobs.items() if job["stage"] in terminal]
        for key in finished:
            if now - jobs[key]["created"] > 600 or len(jobs) >= 24:
                del jobs[key]
        active = sum(
            job["stage"] not in terminal and job["preview"] == preview for job in jobs.values()
        )
        if active >= 4:
            return 429, {"error": "The search queue is full. Try again shortly."}
        job_id = uuid4().hex
        jobs[job_id] = {
            "created": now,
            "stage": "queued",
            "preview": preview,
            "question": question,
        }
    worker.submit(run_search, job_id, question, preview)
    return 202, {"id": job_id}


class SearchHandler(BaseHTTPRequestHandler):
    def respond(self, status, body=b"", content_type="application/json"):
        if isinstance(body, dict):
            body = json.dumps(body, default=str, ensure_ascii=False).encode()
        self.send_response(status)
        if self.headers.get("Origin") == PAGES_ORIGIN:
            self.send_header("Access-Control-Allow-Origin", PAGES_ORIGIN)
            self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Vary", "Origin")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.respond(204)

    def do_DELETE(self):
        if self.path.startswith("/api/answer/"):
            return self.respond(*request_answer(self.path.removeprefix("/api/answer/"), cancel=True))
        self.respond(404, {"error": "Unknown endpoint."})

    def do_POST(self):
        if self.path.startswith("/api/answer/"):
            return self.respond(*request_answer(self.path.removeprefix("/api/answer/")))
        if self.path not in {"/api/search", "/api/preview"}:
            return self.respond(404, {"error": "Unknown endpoint."})
        try:
            length = int(self.headers.get("Content-Length", 0))
            if not 0 < length <= 8192:
                raise ValueError
            body = json.loads(self.rfile.read(length))
            question = body.get("question") if isinstance(body, dict) else None
            if not isinstance(question, str) or not 1 <= len(question.strip()) <= 1000:
                raise ValueError
        except (ValueError, UnicodeError):
            return self.respond(400, {"error": "Enter a question between 1 and 1000 characters."})

        preview = self.path == "/api/preview"
        self.respond(*submit_search(question.strip(), preview))

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/api/index-map":
            return self.respond(200, cluster_map.data)
        if path == "/health":
            return self.respond(200, {
                "status": "ready", **cluster_map.data["coverage"],
                "encoder_device": str(encoder.model.device), "reranker_device": str(reranker.device),
            })
        if path.startswith("/api/search/"):
            with jobs_lock:
                job = jobs.get(path.removeprefix("/api/search/"))
                data = (
                    {k: v for k, v in job.items() if k not in {"created", "question"}} if job else None
                )
            return self.respond(200, data) if data else self.respond(404, {"error": "Search expired."})
        filename = path.lstrip("/") or "index.html"
        if filename in ASSETS:
            return self.respond(
                200, (WEB / filename).read_bytes(), guess_type(filename)[0] or "text/plain"
            )
        self.respond(404, {"error": "Page not found."})


if __name__ == "__main__":
    initialize()
    ThreadingHTTPServer(("0.0.0.0", 8000), SearchHandler).serve_forever()
