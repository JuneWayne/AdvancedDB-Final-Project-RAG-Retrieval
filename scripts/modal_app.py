"""Deploy the full patrol search site using the archive exported to .archive/patrol.dump."""

import os
import subprocess
import sys
from pathlib import Path

import modal

ROOT = Path(__file__).resolve().parents[1]
app = modal.App("submarine-patrol-search")
llama_image = "ghcr.io/ggml-org/llama.cpp:server-cuda@sha256:7f8c400f41fee1d7599f54a3a1a81d5b52043de14b4809ae6c10dac1e75ffd41"

# Use the same CUDA llama.cpp server as Docker. PostgreSQL shares only a private Unix socket.
image = (
    modal.Image.from_registry(llama_image, add_python="3.12")
    .entrypoint([])
    .env({
        "DATABASE_URL": "postgresql://postgres@/postgres?host=/run/patrol-postgres",
        "HF_HOME": "/models", "PYTHONPATH": "/patrol/src", "PATROL_COLLECTION": "archive",
        "PATROL_REQUIRE_CUDA": "1", "OMP_NUM_THREADS": "4", "PYTHONUNBUFFERED": "1",
    })
    .run_commands(
        "curl -fsSL https://www.postgresql.org/media/keys/ACCC4CF8.asc -o /usr/share/keyrings/patrol-pgdg.asc",
        "echo 'deb [signed-by=/usr/share/keyrings/patrol-pgdg.asc] https://apt.postgresql.org/pub/repos/apt noble-pgdg main' > /etc/apt/sources.list.d/patrol-pgdg.list",
        "mkdir -p /etc/postgresql-common && echo 'create_main_cluster = false' > /etc/postgresql-common/createcluster.conf",
        "apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends postgresql-17 postgresql-17-pgvector && rm -rf /var/lib/apt/lists/*",
    )
    .pip_install_from_requirements(str(ROOT / "requirements.txt"))
    .add_local_dir(ROOT / "src", "/patrol/src", copy=True, ignore=["**/__pycache__/**", "*.pyc"])
    .add_local_file(ROOT / "scripts/download_qwen.py", "/patrol/scripts/download_qwen.py", copy=True)
    .add_local_file(ROOT / "scripts/modal_runtime.py", "/patrol/scripts/modal_runtime.py", copy=True)
    .run_commands("mkdir -p /models && python /patrol/scripts/modal_runtime.py models")
    .add_local_file(ROOT / ".archive/patrol.dump", "/archive/patrol.dump", copy=True)
    .run_commands("python /patrol/scripts/modal_runtime.py restore")
    .env({"HF_HUB_OFFLINE": "1"})
    .add_local_dir(ROOT / "web", "/patrol/web")
)


# One worker owns each preview and its later answer request. It releases the GPU when idle.
@app.function(image=image, gpu="L4", cpu=4, memory=12288, min_containers=0, max_containers=1,
              scaledown_window=120, startup_timeout=600, timeout=720)
@modal.concurrent(max_inputs=32)
@modal.web_server(8000, startup_timeout=480, requires_proxy_auth=os.getenv("PATROL_MODAL_PUBLIC") != "1")
def search():
    subprocess.Popen([sys.executable, "/patrol/scripts/modal_runtime.py", "serve"])
