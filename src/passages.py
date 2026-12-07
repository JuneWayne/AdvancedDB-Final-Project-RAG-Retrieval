"""We split each OCR page into passages and keep the positions of the original words."""

import json
import os
import re
from bisect import bisect_left, bisect_right
from collections import Counter
from uuid import NAMESPACE_URL, uuid5

EMBEDDING_MODEL = "google/embeddinggemma-2"
# Pin the weights and tokenizer so stored vectors and later questions use the same model.
EMBEDDING_REVISION = "f9972ac22e696a105c482202646979e33e4b5a1e"
WINDOW_TOKENS = 300
OVERLAP_TOKENS = 50

# Headings, blank lines and dated log entries are natural places to end a passage.
ENTRY_START = re.compile(
    r"\n[ \t]*\n+|\n(?=[A-Z][A-Z /-]{3,}:|\d{1,2}[ /.-](?:[A-Za-z]{3}|\d{1,2})|"
    r"(?:January|February|March|April|May|June|July|August|September|October|November|December) \d)"
)
# Keep hyphenated hull numbers such as SS-116 together during keyword search.
WORD = re.compile(r"[^\W_]+(?:-[^\W_]+)*", re.UNICODE)


def stable_id(*parts):
    # The same source fields produce the same UUID on each build.
    return uuid5(NAMESPACE_URL, json.dumps(parts, ensure_ascii=False))


def words(text):
    # Fold case on both sides so uppercase OCR also matches lowercase questions.
    return WORD.findall(text.casefold())


def source_page_key(page):
    # Include the report part because one PDF can contain several copies of a page number.
    return page["hull_number"], page["source_pdf"], str(page["part"]), int(page["page"])


def passage_prefix(page):
    # Include the boat name and hull number in the text that the encoder sees.
    return f"title: {page['boat_name']} ({page['hull_number']}) | text: "


def passage_rows(page_id, method, position, start, end, token_count, text):
    """Both indexes use these rows to store the passage ID, character positions and word counts."""
    # Include the window settings because changing the passage boundaries changes what a citation covers.
    passage_id = stable_id(str(page_id), method, WINDOW_TOKENS, OVERLAP_TOKENS, position)
    # The exclusive end offset lets a citation recover this exact slice from the OCR.
    passage = text[start:end]
    # Count each distinct word once and record how often it appears.
    counts = Counter(words(passage))
    # Store token length for the encoder and word length for BM25.
    row = (passage_id, page_id, position, start, end, passage, token_count, counts.total())
    # Give each distinct word a posting that points back to this passage.
    postings = [(word, passage_id, count) for word, count in counts.items()]
    return row, postings


class PassageEncoder:
    """We average the token vectors and scale the result to unit length for cosine search."""

    def __init__(self):
        import torch
        from transformers import AutoConfig, AutoModel, AutoTokenizer

        self.device = "cuda" if torch.cuda.is_available() else "cpu"
        # Stop before loading weights when the deployment requires a GPU.
        if self.device == "cpu" and os.environ.get("PATROL_REQUIRE_CUDA") == "1":
            raise RuntimeError("CUDA is unavailable. Check GPU access inside the search container.")
        # The tokenizer also supplies the character offsets used to split each OCR page.
        self.tokenizer = AutoTokenizer.from_pretrained(EMBEDDING_MODEL, revision=EMBEDDING_REVISION)
        # The OCR corpus uses only the text weights of this multimodal checkpoint.
        config = AutoConfig.from_pretrained(
            EMBEDDING_MODEL, revision=EMBEDDING_REVISION, vision_config=None, audio_config=None
        )
        self.model = AutoModel.from_pretrained(
            EMBEDDING_MODEL, revision=EMBEDDING_REVISION, config=config
        )
        # Switch to inference settings before encoding any passages.
        self.model.to(self.device).eval()

    def encode_question(self, question):
        # Give questions the query prefix that distinguishes them from report text.
        return self.encode([f"task: question answering | query: {question}"])[0]

    def encode(self, texts):
        import torch

        vectors = []
        # Disable gradient tracking because indexing uses fixed weights.
        with torch.inference_mode():
            # Limit each model call to eight texts to bound memory use.
            for first in range(0, len(texts), 8):
                batch = self.tokenizer(
                    texts[first : first + 8],
                    return_tensors="pt",
                    padding=True,
                    truncation=True,
                    max_length=8192,
                ).to(self.device)
                # Keep one vector per token until the padding mask is applied.
                tokens = self.model(**batch).last_hidden_state.float()
                # Exclude padding so the same passage embeds identically in different batches.
                mask = batch.attention_mask.unsqueeze(-1)
                # Divide by the number of real tokens in each text.
                means = (tokens * mask).sum(dim=1) / mask.sum(dim=1)
                # Scale each mean vector to unit length before sending it to the database.
                vectors.extend(torch.nn.functional.normalize(means).cpu().numpy())
        return vectors


def split_page(text, tokenizer, method):
    """For each passage we return its start position, exclusive end position and token count."""
    # Ask for offsets in the source string so citations preserve OCR spelling.
    offsets = tokenizer(text, add_special_tokens=False, return_offsets_mapping=True)["offset_mapping"]
    # Ignore tokens with no corresponding source characters.
    offsets = [(start, end) for start, end in offsets if end > start]
    # The boundary lookup uses the first character of each token.
    starts = [start for start, end in offsets]
    # Convert character boundaries into token positions once per page.
    boundaries = sorted({bisect_left(starts, match.end()) for match in ENTRY_START.finditer(text)})
    first = 0
    while first < len(offsets):
        # Cap the final window at the last token on the page.
        stop = min(first + WINDOW_TOKENS, len(offsets))
        # Repeat the last 50 tokens when the window cuts through an entry.
        next_first = stop - OVERLAP_TOKENS
        if method == "entries" and stop < len(offsets):
            # Stop at the last entry that fits. A long entry falls back to overlapping token windows.
            boundary_index = bisect_right(boundaries, stop) - 1
            # Only accept a boundary that advances past the current start.
            if boundary_index >= 0 and boundaries[boundary_index] > first:
                stop = boundaries[boundary_index]
                # Start the next passage at the new entry without repeating the previous entry.
                next_first = stop
        # Translate the token interval back to a slice of the original string.
        start_character, end_character = offsets[first][0], offsets[stop - 1][1]
        # Skip spans that contain only whitespace.
        if text[start_character:end_character].strip():
            yield start_character, end_character, stop - first
        # Stop here so the overlap cannot create a duplicate final passage.
        if stop == len(offsets):
            break
        first = next_first
