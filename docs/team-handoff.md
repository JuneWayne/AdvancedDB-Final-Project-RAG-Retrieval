# Final project handoff

Start with the sample in the README if you want to check your setup before building the full archive. For the presentation, the shared site already searches 52,886 OCR pages from 251 submarines. The host machine runs PostgreSQL, the search API and Qwen. [Setup](../README.md) · [Live demo](https://junewayne.github.io/AdvancedDB-Final-Project-RAG-Retrieval/)

## What we have

The repository includes the original proposal, schema, source download and index build scripts, Docker setup, sample pages and evaluation code. The archive builder checks the source files against their published revision and saves its progress in PostgreSQL. Docker keeps the generated index in a named volume. The current archive tables and indexes take about 4.8 GB in PostgreSQL. Allow additional space for models, source downloads and Docker images. [Database design](database-design.md) · [Search methods and measured results](methods.md) · [Pacific theater questions](pacific-theater.md)

The archive has 52,886 rows in `documents` and 410,219 rows in `chunks`. Each document is one OCR page transcription from one of 301 distinct PDF filenames. Each chunk has one row in `embeddings` keyed by chunk ID and model. Each row in `eval_questions` lists the documents that contain its labeled evidence. New imports record the ingestion time. Earlier imports have no recorded timestamp. [Schema and keys](../src/schema.sql)

## What the team still needs to submit

| Deliverable | What remains |
| --- | --- |
| Evaluation questions | Team members must read the reports and write at least 25 questions with known evidence. Record the author and copy an exact OCR quote from each supporting page. Use the included S-11 record as a format example. It is a test fixture. [Example JSONL](../data/patrol-date-question.jsonl) |
| Partner evaluation | Exchange 10 questions with the partner team along with the relevant page IDs and corpus access. Use separate question IDs and a separate question set for their questions. Report their results alongside ours. |
| Retrieval and answers | Compare at least two configurations on the same questions. Report Recall@5 and MRR@5 for each set. Grade the answers against the cited pages and include specific errors, such as a detail attributed to the wrong pilot. |
| Performance | Report the IVFFlat build time, queries per second and how recall changes with the number of lists searched. The full archive builder prints index creation time on a fresh build. An existing index skips this step. |
| Final report and presentation | The 6–8 page report and repo are due December 7 at 11:59 p.m. Include methods, results, failures and one contribution paragraph per teammate. The December 8 presentation is eight minutes and includes a live question with cited passages. |

Codex assisted with the implementation, tests and documentation. Each teammate should describe their own work and be ready to explain the code they present. [Course requirements and grading rubric](https://researcher111.github.io/AdvanceDatabase/project.html)

## How to run the comparisons

Run these on the computer that holds the full archive. Put the human-written questions in one JSONL file. Each record needs a unique question ID. Use `"question_set": "team"` for our questions and `"question_set": "partner"` for the partner team's, so the results come out side by side. If a page has more than one OCR copy, include its `source_occurrence` so the quote identifies one page. The API image carries the source code, so rebuild it after you check out this branch.

```bash
docker compose up -d --build --wait
mkdir -p results
```

First check the labels. This step loads no model and saves nothing. It lists every quote that does not match exactly one page. A quote must match the OCR character for character, including line breaks.

```bash
docker compose exec -T api python src/evaluate.py /dev/stdin --collection archive --check-labels < questions.jsonl
```

Then run the five configurations on the same questions. `exact` is the brute-force baseline. `hybrid_rerank` ranks passages as the archive demo does. IVFFlat, hybrid and hybrid_rerank run once for each probe count. Progress goes to the terminal and the results go to the JSON file. With a GPU this takes a few minutes. On a CPU, BGE makes it much slower.

```bash
docker compose exec -T api python src/evaluate.py /dev/stdin --collection archive \
  --probes 1 2 4 8 16 32 --note "$(git rev-parse --short HEAD)" < questions.jsonl > results/evaluation.json
```

For speed, the benchmark runs the eight timing questions at the same probe counts. It runs one warm-up round and two timed rounds and compares IVFFlat's ten results with exact search. These timings exclude embedding, BGE and Qwen. `--time-build` also builds a second IVFFlat index with the archive's settings, times it and rolls it back. It needs about 1.3 GB of free disk space while it runs, and the live index stays unchanged.

```bash
docker compose exec -T api python src/benchmark_search.py --probes 1 2 4 8 16 32 --time-build > results/benchmark.json
```

On any computer with uv, turn the two JSON files into tables and charts for the report. `configurations.png` compares document Recall@5 across the five configurations for each question set. `tradeoff.png` plots index recall against queries per second. `probe_recall.png` shows whether the evidence pages survive fewer probes.

```bash
uv run --no-project --with matplotlib python src/report_eval.py \
  --evaluation results/evaluation.json --benchmark results/benchmark.json --output results
```

| Output | Contents |
| --- | --- |
| `evaluation_summary.csv` | Document Recall@1/5/10, MRR@10, passage Recall@5 and MRR@5, index recall@10 and median ranking time for each question set, configuration and probe count |
| `evaluation_results.csv` | One row per question and configuration with its labeled pages and first five pages, for the failure analysis |
| `benchmark.csv` | Median time, queries per second and index recall@10 for each method and probe count |
