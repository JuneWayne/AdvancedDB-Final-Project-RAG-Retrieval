"""Time a ranked preview and its cited answer through the same API as the search form."""

import argparse
import json
from time import monotonic, sleep
from urllib.request import Request, urlopen


def request(url, *, body=None, timeout=20):
    data = json.dumps(body).encode() if body is not None else None
    with urlopen(Request(url, data=data, headers={"Content-Type": "application/json"}), timeout=timeout) as response:
        return json.load(response)


def wait_for(url, stage, deadline):
    # A failed job can never reach the requested stage.
    while monotonic() < deadline:
        job = request(url)
        if job["stage"] == stage:
            return job
        if job["stage"] in {"error", "cancelled"}:
            raise RuntimeError(job.get("error", job["stage"]))
        sleep(0.25)
    raise TimeoutError(f"The job did not reach {stage!r} before the deadline.")


def measure(api, question):
    # Include the preview queue and polling delay that a reader would experience.
    start = monotonic()
    job_id = request(api + "/api/preview", body={"question": question})["id"]
    status_url = f"{api}/api/search/{job_id}"
    preview = wait_for(status_url, "ready", start + 600)
    ranked = monotonic()
    # Promote the same five pages so retrieval is counted only once.
    request(f"{api}/api/answer/{job_id}", body={})
    result = wait_for(status_url, "done", ranked + 650)
    end = monotonic()
    if not result["answer"].strip():
        raise ValueError("The model returned an empty answer.")
    return {
        "question": question,
        "ranked_pages": len(preview["trace"]["documents"]),
        "citations": len(result["citations"]),
        "ranking_seconds": round(ranked - start, 2),
        "answer_seconds_after_ranking": round(end - ranked, 2),
        "total_seconds": round(end - start, 2),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("questions", nargs="+")
    parser.add_argument("--api", default="http://127.0.0.1:8000")
    args = parser.parse_args()
    api = args.api.rstrip("/")
    # The first request can start a Modal worker and load all three models.
    print(json.dumps(request(api + "/health", timeout=480)), flush=True)
    for question in args.questions:
        print(json.dumps(measure(api, question)), flush=True)
