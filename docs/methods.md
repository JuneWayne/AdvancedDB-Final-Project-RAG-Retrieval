# How we search the patrol reports

If we ask when S-11’s fifth patrol began and ended, page 24 gives us July 18 through August 6, 1942. The heading identifies the patrol and the line below it gives the dates. We want the search to return both so we can check the answer against the original page. [Hugging Face dataset](https://huggingface.co/datasets/wfzimmerman/us-submarine-war-patrol-reports) · [Database diagram](database-design.md)

## How a question reaches the reports

GitHub Pages serves the search form. It sends the question through a Cloudflare tunnel to the Python API in Docker. PostgreSQL stores the OCR pages, passage vectors and keyword index. The GPU runs the question encoder, BGE reranker and Qwen.

For the S-11 question, IVFFlat can find passages about patrol dates while BM25 can find the exact hull name. Reciprocal rank fusion combines the two lists. BGE reads each candidate alongside the question and ranks the passages. Qwen receives one excerpt per selected page and uses those excerpts to write the cited answer. A separate exact cosine scan shows how the approximate search compares with a search across every vector. [API](../src/web_server.py) · [Archive search](../src/search_trace.py)

## How we split a report into passages

We can split a page into windows of 300 tokens and repeat the last 50 tokens in the next window. We can also split at dates, headings and paragraph breaks. This usually keeps a dated entry together. When an entry exceeds 300 tokens, we use overlapping windows.

We use the tokenizer from `google/embeddinggemma-2` to count tokens. We save the character positions so we can find the passage in the original OCR. For each passage, we add the boat name and hull number before the model produces a 768-dimensional vector of unit length. For a question, we use the same model revision with its question-answering prompt. [EmbeddingGemma model card](https://huggingface.co/google/embeddinggemma-2)

## How we find five pages

**Exact cosine search** compares the question vector with every eligible passage vector. A smaller angle gives a higher score. For example, we can filter by S-11 and save the ten closest passages for comparison.

**IVFFlat** uses k-means to group similar passage vectors into 512 lists when we build the archive. Each question starts with the two nearest lists. The search ranks their passages by cosine similarity and visits another list if it still needs five distinct pages. A closer passage in an unsearched list can go missing. [Course lab](https://researcher111.github.io/AdvanceDatabase/labs/lab-09/microvector.html) · [pgvector](https://github.com/pgvector/pgvector#ivfflat)

**BM25** looks for words from the question. If we ask when S-11 reached Balboa, a passage that mentions Balboa gets credit for the port name. A rare word counts more than a common one. BM25 accounts for passage length and gives each repetition a little less weight.

**Reciprocal rank fusion** combines the BM25 and IVFFlat results by passage ID. If a passage ranks second in one list and fifth in the other, its score is `1/62 + 1/65`. Each list contributes `1 / (60 + rank)` when it contains that passage.

**BAAI/bge-reranker-base** reads the question alongside up to 32 candidate passages in the full demo. We show the five highest-ranked distinct pages. **Qwen2.5-7B-Instruct** reads the selected passages and cites them by number. If Qwen cites [2], we can open the second result and read what the crew actually wrote. [Reranker model card](https://huggingface.co/BAAI/bge-reranker-base)

## How we check the search

| Measure | What it tells us |
|---|---|
| Evidence Recall@5 | If we mark three pieces of evidence and the first five passages cover two in full, recall is 2/3. We count each piece once and average the scores across questions. |
| Mean reciprocal rank (MRR@5) | If the first supporting passage ranks first, fourth and outside the top five on three questions, the scores are 1, 1/4 and 0. Their mean is about 0.42. |
| Index recall@10 | If IVFFlat finds eight of the ten passage IDs from exact search, index recall is 0.8. We use this measure when exact search returns ten passages. |

On the labeled S-11 patrol-date question, hybrid search returned the marked passage first in the sample collection. Evidence Recall@5 and MRR@5 both came to 1.00. We need more labeled questions before we can tell how often that happens across the archive.

We also timed searches on all 410,219 passages using the seven timeline questions and the S-11 question. After one warm-up round we ran each question twice per method in shuffled method order. We reused the question vectors and requested ten passage IDs each time.

| Search method | Median time across 16 searches |
| --- | ---: |
| Exact cosine search | 181.69 ms |
| IVFFlat with two probes | 6.29 ms |
| BM25 with stored word counts | 298.12 ms |
| IVFFlat and BM25 with reciprocal rank fusion | 320.60 ms |

IVFFlat found 38 of the 80 neighbors returned by exact search across the eight questions, giving an average index recall@10 of 47.5%. Hybrid search retrieved up to 32 candidates from each method before combining the ranks. The timings cover passage lookup and ranking by these four methods. BGE reranking, question encoding and Qwen generation each take additional time.

For the course evaluation, we plan to compare both ways of splitting pages on at least 25 human-written questions. We’ll keep the settings fixed for the partner team’s 10 questions and report the two sets separately. We’ll check the citations against the reports and compare index build time, queries per second and index recall at each probe setting. [Project requirements](https://researcher111.github.io/AdvanceDatabase/project.html)
