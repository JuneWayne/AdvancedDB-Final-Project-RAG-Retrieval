# Final project handoff

Start with the sample in the README if you want to check your setup before building the full archive. For the presentation, the shared site already searches 52,886 OCR pages from 251 submarines. The host machine runs PostgreSQL, the search API and Qwen. [Setup](../README.md) · [Live demo](https://junewayne.github.io/AdvancedDB-Final-Project-RAG-Retrieval/)

## What we have

The repository includes the original proposal, schema, source download and index build scripts, Docker setup, sample pages and evaluation code. The archive builder checks the source files against their published revision and saves its progress in PostgreSQL. Docker keeps the generated index in a named volume. The current archive tables and indexes take about 4.8 GB in PostgreSQL. Allow additional space for models, source downloads and Docker images. [Database design](database-design.md) · [Search methods and measured results](methods.md) · [Pacific theater questions](pacific-theater.md)

In our schema a document is one OCR page. Each passage links to its page and each 768-dimensional embedding links to its passage. The PDF filename identifies the report. We keep the embedding model and revision once per collection. Evaluation labels link a question to the exact characters on a source page so we can reuse the labels after changing passage boundaries. The schema has no ingestion timestamp or explicit document title and its embedding key supports one model per collection. Explain these differences from the course table design in the report. [Schema and keys](../src/schema.sql)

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

Once the full archive is ready, put the human-written questions in a local JSONL file. Each record needs a unique question ID. Use different `question_set` values for the team and partner records. If a page has more than one OCR copy, include its `source_occurrence` so the quote identifies one page. The commands below read the file from your computer and print separate results for each question set.

```bash
docker compose exec -T api python src/evaluate.py /dev/stdin --collection archive --method exact < questions.jsonl
docker compose exec -T api python src/evaluate.py /dev/stdin --collection archive --method ivfflat --probes 2 < questions.jsonl
```

For timing, use the same eight questions at both probe settings. The script runs a warm-up followed by two timed rounds, measures four retrieval methods and compares IVFFlat’s ten results with exact search. These timings exclude embedding, BGE and Qwen. To see the index creation time after a fresh full build, read the archive builder log.

```bash
docker compose exec api python src/benchmark_search.py --probes 2
docker compose exec api python src/benchmark_search.py --probes 8
docker compose logs archive-index
```
