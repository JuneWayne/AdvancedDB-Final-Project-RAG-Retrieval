"""We score ranked passages against the evidence a reader labeled. This module needs no database or model."""

from statistics import mean, median

# Two OCR copies of the same printed page count as the same document.
PAGE_FIELDS = ("hull_number", "pdf_filename", "report_part", "page_number")
# Document cutoffs follow the five pages the demo shows, plus one deeper and one stricter cutoff.
DOCUMENT_KS = (1, 5, 10)
# Passage-level scores keep the original five-passage cutoff.
SPAN_K = 5
# Index recall compares the first ten IVFFlat and exact passages.
NEIGHBOR_K = 10


def page_key(row):
    return tuple(row[field] for field in PAGE_FIELDS)


def ranked_pages(passages):
    """We keep each printed page once, at the rank of its best passage."""
    return list(dict.fromkeys(page_key(passage) for passage in passages))


def document_scores(relevant_pages, passages, ks=DOCUMENT_KS):
    """Recall@k and reciprocal rank over distinct printed pages, as the course labels relevant_doc_ids."""
    relevant = set(relevant_pages)
    if not relevant:
        raise ValueError("A question needs at least one relevant page.")
    pages = ranked_pages(passages)
    scores = {f"doc_recall_at_{k}": len(relevant & set(pages[:k])) / len(relevant) for k in ks}
    depth = max(ks)
    # The first relevant page within the deepest cutoff sets the reciprocal rank.
    first = next((rank for rank, key in enumerate(pages[:depth], start=1) if key in relevant), None)
    scores[f"doc_mrr_at_{depth}"] = 1 / first if first else 0.0
    scores["first_relevant_page_rank"] = first
    scores["distinct_pages_returned"] = len(pages)
    return scores


def span_scores(spans, passages, k=SPAN_K):
    """A passage covers a labeled quote only when it contains the entire quote."""
    covered = set()
    reciprocal_rank = 0.0
    for rank, passage in enumerate(passages[:k], start=1):
        for page_id, start, end in spans:
            if (
                page_id == passage["page_id"]
                and passage["start_character"] <= start
                and passage["end_character_exclusive"] >= end
            ):
                # Overlapping passages can contain the same quote. It counts once toward recall.
                covered.add((page_id, start, end))
                if not reciprocal_rank:
                    reciprocal_rank = 1 / rank
    return {f"span_recall_at_{k}": len(covered) / len(spans), f"span_mrr_at_{k}": reciprocal_rank}


def neighbor_recall(approximate, reference, k=NEIGHBOR_K):
    """The share of exact search's first k passages that the approximate search also returned."""
    # A collection with fewer than k passages has no complete reference list.
    if len(reference) < k:
        return None
    return len(set(approximate[:k]) & set(reference[:k])) / k


def summarize(rows, metrics):
    """We average each metric per question set, configuration and probe count so every question counts once."""
    groups = {}
    for row in rows:
        key = (row["question_set"], row["configuration"], row["probes"])
        groups.setdefault(key, []).append(row)
    summary = []
    for (question_set, configuration, probes), group in groups.items():
        entry = {
            "question_set": question_set,
            "configuration": configuration,
            "probes": probes,
            "question_count": len(group),
        }
        for metric in metrics:
            # Skip a metric that does not apply to this configuration.
            values = [row[metric] for row in group if row.get(metric) is not None]
            entry[metric] = mean(values) if values else None
        entry["median_ranking_ms"] = median(row["ranking_ms"] for row in group)
        summary.append(entry)
    return summary
