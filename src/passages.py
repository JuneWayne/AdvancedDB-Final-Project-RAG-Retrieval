"""We split each OCR page into passages and keep the positions of the original words."""

import json
import os
import re
from bisect import bisect_left, bisect_right
from collections import Counter
from uuid import NAMESPACE_URL, uuid5

EMBEDDING_MODEL = "google/embeddinggemma-2"
EMBEDDING_REVISION = "f9972ac22e696a105c482202646979e33e4b5a1e"
WINDOW_TOKENS = 300
OVERLAP_TOKENS = 50

# Headings, blank lines and dated log entries are natural places to end a passage.
ENTRY_START = re.compile(
    r"\n[ \t]*\n+|\n(?=[A-Z][A-Z /-]{3,}:|\d{1,2}[ /.-](?:[A-Za-z]{3}|\d{1,2})|"
    r"(?:January|February|March|April|May|June|July|August|September|October|November|December) \d)"
)
WORD = re.compile(r"[^\W_]+(?:-[^\W_]+)*", re.UNICODE)


def stable_id(*parts):
    # The same source fields produce the same UUID on each build.
    return uuid5(NAMESPACE_URL, json.dumps(parts, ensure_ascii=False))


def words(text):
    return WORD.findall(text.casefold())


def source_page_key(page):
    return page["hull_number"], page["source_pdf"], str(page["part"]), int(page["page"])


def passage_prefix(page):
    return f"title: {page['boat_name']} ({page['hull_number']}) | text: "


def passage_rows(page_id, method, position, start, end, token_count, text):
    """Both indexes use these rows to store the passage ID, character positions and word counts."""
    # Include the window settings because changing the passage boundaries changes what a citation covers.
    passage_id = stable_id(str(page_id), method, WINDOW_TOKENS, OVERLAP_TOKENS, position)
    passage = text[start:end]
    counts = Counter(words(passage))
    row = (passage_id, page_id, position, start, end, passage, token_count, counts.total())
    postings = [(word, passage_id, count) for word, count in counts.items()]
    return row, postings


class PassageEncoder:
    """We average the token vectors and scale the result to unit length for cosine search."""

    def __init__(self):
        import torch
        from transformers import AutoConfig, AutoModel, AutoTokenizer

        self.device = "cuda" if torch.cuda.is_available() else "cpu"
        if self.device == "cpu" and os.environ.get("PATROL_REQUIRE_CUDA") == "1":
            raise RuntimeError("CUDA is unavailable. Check GPU access inside the search container.")
        self.tokenizer = AutoTokenizer.from_pretrained(EMBEDDING_MODEL, revision=EMBEDDING_REVISION)
        # The OCR corpus uses only the text weights of this multimodal checkpoint.
        config = AutoConfig.from_pretrained(
            EMBEDDING_MODEL, revision=EMBEDDING_REVISION, vision_config=None, audio_config=None
        )
        self.model = AutoModel.from_pretrained(
            EMBEDDING_MODEL, revision=EMBEDDING_REVISION, config=config
        )
        self.model.to(self.device).eval()

    def encode_question(self, question):
        return self.encode([f"task: question answering | query: {question}"])[0]

    def encode(self, texts):
        import torch

        vectors = []
        with torch.inference_mode():
            for first in range(0, len(texts), 8):
                batch = self.tokenizer(
                    texts[first : first + 8],
                    return_tensors="pt",
                    padding=True,
                    truncation=True,
                    max_length=8192,
                ).to(self.device)
                tokens = self.model(**batch).last_hidden_state.float()
                # Exclude padding so the same passage embeds identically in different batches.
                mask = batch.attention_mask.unsqueeze(-1)
                means = (tokens * mask).sum(dim=1) / mask.sum(dim=1)
                vectors.extend(torch.nn.functional.normalize(means).cpu().numpy())
        return vectors


def split_page(text, tokenizer, method):
    """For each passage we return its start position, exclusive end position and token count."""
    offsets = tokenizer(text, add_special_tokens=False, return_offsets_mapping=True)["offset_mapping"]
    offsets = [(start, end) for start, end in offsets if end > start]
    starts = [start for start, end in offsets]
    # Convert character boundaries into token positions once per page.
    boundaries = sorted({bisect_left(starts, match.end()) for match in ENTRY_START.finditer(text)})
    first = 0
    while first < len(offsets):
        stop = min(first + WINDOW_TOKENS, len(offsets))
        next_first = stop - OVERLAP_TOKENS
        if method == "entries" and stop < len(offsets):
            # Stop at the last entry that fits. A long entry falls back to overlapping token windows.
            boundary_index = bisect_right(boundaries, stop) - 1
            if boundary_index >= 0 and boundaries[boundary_index] > first:
                stop = boundaries[boundary_index]
                next_first = stop
        start_character, end_character = offsets[first][0], offsets[stop - 1][1]
        if text[start_character:end_character].strip():
            yield start_character, end_character, stop - first
        if stop == len(offsets):
            break
        first = next_first
