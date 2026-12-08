# ww2 submarine patrol OCRed reports

This is a dataset of 52,886 page transcriptions from typed and handwritten patrol reports by 251 United States Navy submarines during their missions from 1941 to 1945. The reports include field observations and accounts of battles. Seven of the 251 submarines in these reports are listed below.

1. USS Tambor
2. USS Cavalla
3. USS Finback
4. USS Narwhal
5. USS Darter
6. USS Dace
7. USS Torsk ...

These are digitally scanned copies of microfilm from the U.S. National Archives hosted on maritime.org. The dataset publisher processed those reports via OCR (optical character recognition). According to its provenance descriptions on Hugging Face, the publisher used the open-source DeepSeek-OCR model for 26,116 transcriptions and Gemini 2.5 Flash, Gemini 2.0 Flash Experimental and GPT-4o mini for the rest.

It has been demonstrated that the OCR results include gibberish, misread names and dates as well as text in foreign languages. Though the OCR wasn’t perfect, it managed to record enough useful and interesting reports for us to do document Q&A.

In this UI, we demonstrate how via Q&A we can uncover some of the interesting facts about the Pacific theater conflict. These primary historical sources give us a more firsthand picture of how the Pacific war was fought and how it led to the demise of the Imperial Japanese Navy.

[Hugging Face dataset](https://huggingface.co/datasets/wfzimmerman/us-submarine-war-patrol-reports) · [An example report](https://drive.google.com/file/d/1r953O_2WRmK8roVQkVpg89Fq9xD6a_EL/view#page=6)

We can follow seven events in the patrol reports from the warning at Manila Bay to the ceasefire off Japan. [Pacific war map and search questions](docs/pacific-theater.md)

## Start here for the team handoff

To try the pipeline on a new computer, install Docker with Compose v2 and run these commands in a shell. This first run uses the OCR pages in the repo and downloads the models. Open the local site after the API is healthy.

```bash
git clone https://github.com/JuneWayne/AdvancedDB-Final-Project-RAG-Retrieval.git
cd AdvancedDB-Final-Project-RAG-Retrieval
PATROL_COLLECTION=demo docker compose up -d --build --wait
docker compose exec api python src/report_search.py ask "When did S-11's fifth war patrol begin and end?"
docker compose exec api python src/evaluate.py data/patrol-date-question.jsonl --collection demo
```

The sample answer can be checked against S-11 page 24. For the full 410,219-passage archive, run the command in the next section. The same database volume keeps the sample and the archive in separate schemas. [Local site](http://localhost:8000) · [Remaining course work and evaluation commands](docs/team-handoff.md) · [Original proposal](<Advanced Database Proposal (1).pdf>)

## Run the search server

You can search the reports on GitHub Pages. To run the same site on your computer, use `docker compose up -d --build --wait` from the project folder. On the first run, Docker downloads the source files and builds the archive before the search server starts. This can take hours. PostgreSQL saves each batch as it finishes so the next run can pick up where it stopped. Docker keeps the index and the model files in named volumes. Qwen2.5-7B-Instruct needs 4.68 GB of model files. [Live search page](https://junewayne.github.io/AdvancedDB-Final-Project-RAG-Retrieval/) · [Local search page](http://localhost:8000)

The server searches the IVFFlat lists and calculates exact cosine scores at the same time. BM25 finds passages that use words from the question and reciprocal rank fusion combines the keyword and vector rankings. BAAI/bge-reranker-base scores up to 32 passages and selects the five best distinct pages.

Qwen2.5-7B-Instruct reads the ranked passages and answers through llama.cpp. The course asks us to include this answer step. [Final project requirements](https://researcher111.github.io/AdvanceDatabase/project.html)

## Run the models on an NVIDIA GPU

On a Linux host with the NVIDIA Container Toolkit, set `COMPOSE_FILE=compose.yaml:compose.gpu.yaml:compose.nvidia.yaml` in a project-local `.env` file. On our WSL host, Docker Engine reaches the Windows driver through `/dev/dxg`, so our `.env` uses `COMPOSE_FILE=compose.yaml:compose.gpu.yaml:compose.wsl-gpu.yaml`. Docker Compose reads this setting on each start.

```bash
docker compose up -d --build --wait
curl http://localhost:8000/health
docker compose exec qwen /app/llama-server --list-devices
```

EmbeddingGemma encodes questions on the GPU, BGE reranks the passages there and llama.cpp runs Qwen’s model layers there. PostgreSQL runs IVFFlat, cosine and BM25 queries on the CPU. Switching between the CPU and CUDA images reuses the stored archive.

## Host the full site on Modal

Modal serves the HTML, search API, PostgreSQL archive and all three models from one worker. The build restores the archive and creates the IVFFlat index once. Each worker opens its own copy of that database. The deployment image preserves the archive when the idle worker releases its GPU. Changes to the searchable archive require a new export and deployment.

Export the archive from the computer that holds the index. Run these commands from the repository root.

```bash
mkdir -p .archive
docker compose exec -T database pg_dump -U patrol -d patrol_reports -Fc -Z 1 \
  -n patrol_archive -T 'patrol_archive.ivf_trace_*' > .archive/patrol.dump.part && \
  mv .archive/patrol.dump.part .archive/patrol.dump
```

Sign in to the intended Modal workspace. Run `uvx --from modal==1.7.0 modal deploy scripts/modal_app.py` to deploy with proxy authentication. In Usage & Billing, the workspace **spend limit** caps what you pay after credits. Then deploy with public access enabled. [Modal billing limits](https://modal.com/docs/guide/budgets)

```bash
PATROL_MODAL_PUBLIC=1 uvx --from modal==1.7.0 modal deploy scripts/modal_app.py
```

GitHub Pages sends searches to Modal. You can also open the Modal URL directly or use it to time a search. The first request after an idle period also starts the database and loads the models.

```bash
PATROL_MODAL_URL=https://junewayne--submarine-patrol-search-search.us-east.modal.run
python3 scripts/time_answer.py --api "$PATROL_MODAL_URL" "When did S-11's fifth war patrol begin and end?"
```

## Try the full archive on Oracle Always Free

Choose an Ubuntu `VM.Standard.A1.Flex` instance labeled **Always Free** in your home region. Allocate 2 OCPUs, 12 GB RAM and an 80 GB boot volume within your account's free allowance. Install Docker Engine and Compose v2 on the VM. For the trial, the API listens on localhost and you can connect over SSH. [Oracle limits](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm)

On the machine with the indexed archive, export its PostgreSQL schema. The dump contains the OCR, word counts and passage vectors. PostgreSQL rebuilds IVFFlat during restore so the API must read the new list memberships on startup. Replace `oracle-patrol` with your VM's SSH alias.

```bash
mkdir -p .archive
docker compose exec -T database pg_dump -U patrol -d patrol_reports -Fc -Z 1 \
  -n patrol_archive -T 'patrol_archive.ivf_trace_*' > .archive/patrol.dump.part && \
  mv .archive/patrol.dump.part .archive/patrol.dump
scp .archive/patrol.dump oracle-patrol:~/
```

On the VM, use a fresh checkout and database volume. Restore the archive before starting the API. The CPU settings assign two inference threads to each model. The transaction rolls back the restore if an error occurs.

```bash
git clone https://github.com/JuneWayne/AdvancedDB-Final-Project-RAG-Retrieval.git
cd AdvancedDB-Final-Project-RAG-Retrieval
printf '%s\n' 'COMPOSE_FILE=compose.yaml' 'PATROL_CPU_THREADS=2' 'QWEN_THREADS=2' > .env
docker compose up -d --wait database
docker compose exec -T database psql -v ON_ERROR_STOP=1 -U patrol -d patrol_reports \
  -c 'CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public'
docker compose exec -T -e 'PGOPTIONS=-c maintenance_work_mem=384MB -c max_parallel_maintenance_workers=0' \
  database pg_restore -U patrol -d patrol_reports --single-transaction --no-owner < ~/patrol.dump
docker compose exec -T database vacuumdb -U patrol -d patrol_reports --analyze-only
docker compose up -d --build --wait
python3 scripts/time_answer.py "When did S-11's fifth war patrol begin and end?" \
  "Why did Tambor hold fire near Midway?"
```

The timer reports seconds until five ranked pages appear and seconds until Qwen finishes. Run it again to measure repeat searches. From your own computer, use `ssh -L 18000:127.0.0.1:8000 oracle-patrol` and open `http://localhost:18000` to try typing a question. Keep GitHub Pages on the existing host until you accept the VM's response time.

We tried these questions once on the laptop GPU and once with the encoder, BGE and Qwen sharing two x86 CPU threads. Both runs searched the full archive on the existing PostgreSQL server. Each returned five pages and a cited answer. Oracle Arm timings still need a separate test.

| Question | CPU time to five pages | CPU time to answer from submission | GPU time to answer from submission |
| --- | ---: | ---: | ---: |
| When did S-11's fifth war patrol begin and end? | 24.1 s | 135.9 s | 9.5 s |
| Why did Tambor hold fire near Midway? | 19.7 s | 186.8 s | 5.1 s |

## Run a question from the terminal

We can ask the same question from the terminal. Start Docker first so the terminal can reach PostgreSQL and Qwen2.5-7B-Instruct. The encoder uses CUDA if it is available and uses the CPU otherwise.

```bash
docker compose up -d --build --wait
uv venv --allow-existing --python 3.14
uv pip install -r requirements.txt
.venv/bin/python src/report_search.py --collection archive ask "When did S-11's fifth war patrol begin and end?"
```

Page 24 of `SS-116_S-11.pdf` gives the patrol dates as July 18 through August 6, 1942. To ask another question, run `ask` again. Docker keeps the index when the database stops. Run `docker compose up -d --wait` to start it again. To use another PostgreSQL database, set `DATABASE_URL` and install pgvector 0.8 or later.

## Test retrieval

```bash
.venv/bin/python src/verify_patrol_dates.py
.venv/bin/python src/report_search.py build
.venv/bin/python src/report_search.py ask "When did S-11 reach Balboa?" --hull SS-116 --method hybrid --search-only
.venv/bin/python src/evaluate.py data/patrol-date-question.jsonl --configurations exact ivfflat --probes 2
```

The patrol date check builds its own collection and asks two questions in separate processes. It checks the dates of S-11’s fifth patrol against page 24 and S-13’s first patrol against page 5. The evaluation file contains one example question. For the course evaluation, we use our own human-written questions in the same JSONL format.

The terminal uses IVFFlat by default. Use `--method exact` to compare all eligible vectors, `--method bm25` to search for words or `--method hybrid` to combine both rankings. Add `--rerank` to score the passages with BGE. Add `--json` to get the passages, answer and citations in one JSON object.

## Index another collection

```bash
.venv/bin/python src/report_search.py --collection sample_windows build --chunking windows
.venv/bin/python src/report_search.py --collection sample_windows ask "When did S-13's first patrol end?"
```

To build the full archive on your GPU, start PostgreSQL with `docker compose up -d database` and run `.venv/bin/python src/archive.py`. Docker uses that index when you open the site. To import a different export, use `build --pages /path/to/pages.jsonl` and give its commit hash in `--dataset-revision`. Use `--lists` for the number of IVFFlat lists and `--metadata-dir` for the directory containing the three publisher CSV files. The same inputs reuse the same index. Give the collection a new name if you change the source, model or passage settings. [Search methods](docs/methods.md) · [Database design](docs/database-design.md) · [UML signatures](docs/UML.txt) · [Class and script index](docs/class-index.txt)

## Switch GitHub Pages back to Docker

GitHub Pages hosts the files in `web/` and Modal serves the public search. If you choose to switch back to Docker, the public search then depends on the Docker server and its tunnel. [GitHub Pages documentation](https://docs.github.com/en/pages/getting-started-with-github-pages/what-is-github-pages)

To switch the public demo to your WSL machine, run `python3 scripts/start_public.py` from the project folder. The script starts the services and updates GitHub Pages if the tunnel address has changed. It uses your GitHub CLI login, Git credential helper or `GH_TOKEN` to set the Actions variable and run the workflow. It prints the site address when the change is live.

For a new deployment with a fixed hostname, set up the connection once.

1. Set `TUNNEL_TOKEN` for a named Cloudflare tunnel and run `docker compose --profile stable up -d --build`. Set its public-hostname service to `http://api:8000`.
2. In the repository settings, select **Pages → Source → GitHub Actions**. Under **Secrets and variables → Actions → Variables**, set `PATROL_API_URL` to the public HTTPS origin of the tunnel.
3. Push the web files and `.github/workflows/pages.yml` to `main` or run **Actions → Publish patrol search → Run workflow**. Run the workflow again after changing the variable. The default allowed origin is `https://junewayne.github.io`. Set `PAGES_ORIGIN` in Compose if your Pages domain differs.

A quick tunnel gets a new address when it restarts. To try a temporary address, add `?api=https://YOUR-TUNNEL.trycloudflare.com` to the Pages URL. A named tunnel keeps the same hostname. [Cloudflare tunnel documentation](https://developers.cloudflare.com/tunnel/get-started/quick-tunnels/)
