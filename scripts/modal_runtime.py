"""Prepare the read-only patrol archive and start its database and models on Modal."""

import os
import subprocess
import sys
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

PG_BIN = Path("/usr/lib/postgresql/17/bin")
PG_DATA = "/opt/patrol-db"
SOCKET = "/run/patrol-postgres"


def postgres(program, *args):
    subprocess.run(["runuser", "-u", "postgres", "--", PG_BIN / program, *args], check=True)


def start_database():
    # Restrict the database to a socket inside this container.
    subprocess.run(["install", "-d", "-m", "700", "-o", "postgres", SOCKET], check=True)
    postgres("pg_ctl", "-D", PG_DATA, "-o", f"-k {SOCKET} -c listen_addresses=''", "-l", "/tmp/patrol-db.log", "-w", "start")


def restore_archive():
    from database import connect
    from search_trace import prepare_trace

    subprocess.run(["install", "-d", "-m", "700", "-o", "postgres", PG_DATA], check=True)
    postgres("initdb", "-D", PG_DATA, "--encoding=UTF8", "--locale=C", "--auth-local=trust", "--auth-host=reject")
    start_database()
    try:
        url = os.environ["DATABASE_URL"]
        subprocess.run([PG_BIN / "psql", url, "-v", "ON_ERROR_STOP=1", "-c", "CREATE EXTENSION vector"], check=True)
        # Build the index once when building the image. Cold starts reuse its actual database files.
        subprocess.run(
            [PG_BIN / "pg_restore", "-d", url, "--single-transaction", "--no-owner", "/archive/patrol.dump"],
            env={**os.environ, "PGOPTIONS": "-c maintenance_work_mem=384MB -c max_parallel_maintenance_workers=0"},
            check=True,
        )
        connection, _ = connect("archive")
        with connection:
            prepare_trace(connection)
            counts = connection.execute(
                "SELECT (SELECT count(*) FROM report_pages) AS pages, count(*) AS passages FROM passage_embeddings"
            ).fetchone()
            if (counts["pages"], counts["passages"]) != (52886, 410219):
                raise ValueError(f"Incomplete archive: {counts}")
        subprocess.run([PG_BIN / "vacuumdb", "-d", url, "--analyze-only"], check=True)
    finally:
        # PostgreSQL must finish its checkpoint before Modal saves the image.
        postgres("pg_ctl", "-D", PG_DATA, "-m", "fast", "-w", "stop")


def cache_models():
    from download_qwen import SHARDS, download_shard
    from huggingface_hub import snapshot_download

    from passages import EMBEDDING_MODEL, EMBEDDING_REVISION
    from retrieval import RERANKER_MODEL, RERANKER_REVISION

    for model, revision in ((EMBEDDING_MODEL, EMBEDDING_REVISION), (RERANKER_MODEL, RERANKER_REVISION)):
        snapshot_download(model, revision=revision, allow_patterns=["*.json", "*.safetensors", "*.model", "*.jinja"])
    for shard in SHARDS:
        download_shard(Path("/models"), *shard)


def serve():
    from download_qwen import SHARDS

    start_database()
    qwen = subprocess.Popen([
        "/app/llama-server", "--model", str(Path("/models") / SHARDS[0][0]),
        "--alias", "Qwen2.5-7B-Instruct", "--host", "127.0.0.1", "--port", "18081",
        "--ctx-size", "4096", "--parallel", "1", "--n-gpu-layers", "999", "--device", "CUDA0",
    ])
    # The API reports ready only after both inference servers have loaded their models.
    deadline = time.monotonic() + 240
    while time.monotonic() < deadline and qwen.poll() is None:
        try:
            with urlopen("http://127.0.0.1:18081/health", timeout=2):
                break
        except (TimeoutError, URLError):
            time.sleep(1)
    else:
        raise RuntimeError(f"Qwen failed to become ready (exit code {qwen.poll()}).")
    os.execv(sys.executable, [sys.executable, "/patrol/src/web_server.py"])


if __name__ == "__main__":
    {"restore": restore_archive, "models": cache_models, "serve": serve}[sys.argv[1]]()
