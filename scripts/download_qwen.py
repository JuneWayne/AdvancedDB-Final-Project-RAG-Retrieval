"""We download the two Qwen model files and check each one before the server starts."""

import hashlib
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import Request, urlopen

REVISION = "bb5d59e06d9551d752d08b292a50eb208b07ab1f"
BASE_URL = f"https://huggingface.co/Qwen/Qwen2.5-7B-Instruct-GGUF/resolve/{REVISION}"
# Record the expected byte length and SHA-256 digest for each model shard.
SHARDS = [
    (
        "qwen2.5-7b-instruct-q4_k_m-00001-of-00002.gguf",
        3993201344,
        "dfce12e3862a5283ccfb88221b48480e58745165de856439950d0f22590580db",
    ),
    (
        "qwen2.5-7b-instruct-q4_k_m-00002-of-00002.gguf",
        689872288,
        "539cf93f78e887edea1c04e2d7d8cdaca9d01dae9c9025bcb8accbe29df3d72a",
    ),
]
BLOCK_SIZE = 16 * 1024 * 1024


def file_digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def download_shard(directory, filename, size, expected_digest):
    destination = directory / filename
    # Check the file size before paying the cost of hashing a cached shard.
    if (
        destination.exists()
        and destination.stat().st_size == size
        and file_digest(destination) == expected_digest
    ):
        print(f"Verified cached {filename}", flush=True)
        return

    # Fetch independent byte ranges so a slow connection or a retry affects only one block.
    with TemporaryDirectory(dir=directory, prefix=".qwen-") as temporary:
        # Keep incomplete bytes outside the directory entries used by the model server.
        unfinished = Path(temporary) / filename
        unfinished.touch()

        def fetch_block(start):
            # The HTTP Range header expects the position of the last byte to download.
            end = min(start + BLOCK_SIZE, size) - 1
            request = Request(
                f"{BASE_URL}/{filename}?part={start}", headers={"Range": f"bytes={start}-{end}"}
            )
            for attempt in range(4):
                try:
                    with urlopen(request, timeout=120) as response, unfinished.open("r+b") as output:
                        # An upstream server can ignore a range request. Verify the range before writing at this offset.
                        if response.headers.get("Content-Range") != f"bytes {start}-{end}/{size}":
                            raise OSError("Unexpected byte range from the model repository")
                        # Write this block at its assigned offset even when another block finishes first.
                        output.seek(start)
                        shutil.copyfileobj(response, output, length=1024 * 1024)
                        # Compare the next write position with the exclusive end of the block.
                        if output.tell() != end + 1:
                            raise OSError("Incomplete model download")
                    return
                except OSError:
                    if attempt == 3:
                        raise
                    # Increase the retry delay after each failed attempt.
                    time.sleep(2**attempt)

        print(f"Downloading {filename} ({size / 1e9:.2f} GB)", flush=True)
        with ThreadPoolExecutor(max_workers=8) as workers:
            # Wait for all byte ranges before checking the complete shard.
            list(workers.map(fetch_block, range(0, size, BLOCK_SIZE)))
        # Verify the assembled file against the pinned model release.
        if file_digest(unfinished) != expected_digest:
            raise ValueError(f"Checksum failed for {filename}")
        # The server sees either the old file or the complete verified replacement.
        unfinished.replace(destination)
        print(f"Verified {filename}", flush=True)


if __name__ == "__main__":
    for shard in SHARDS:
        download_shard(Path("/models"), *shard)
