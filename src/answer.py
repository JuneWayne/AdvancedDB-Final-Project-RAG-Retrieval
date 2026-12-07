"""We send numbered passages to Qwen and match its citations to the original reports."""

import json
import os
import re
from urllib.request import Request, urlopen

GENERATOR_MODEL = "Qwen2.5-7B-Instruct"


def generate_answer(question, passages):
    # Number the passages in retrieval order so a citation such as [2] points back to the second result.
    pages = [
        f"[{number}] {row['pdf_filename']}, page {row['page_number']}\n{row['passage_text']}"
        for number, row in enumerate(passages, 1)
    ]
    # The system message sets the evidence rules for all question types.
    messages = [
        {
            "role": "system",
            "content": "You are reading numbered excerpts from WWII submarine patrol reports. "
            "Use only these excerpts. Keep each sighting, decision and outcome with the crew that recorded it. "
            "Use a person's name or a date only if it appears in the relevant excerpt. "
            "Keep the crew's observations separate from their guesses. Treat unclear OCR as uncertain.",
        },
        {
            "role": "user",
            # Put the numbered excerpts and the question in one request so Qwen can cite them.
            "content": "\n\n".join(pages) + f"\n\nQuestion: {question}\n"
            "Answer directly in plain English. For a story, write two short paragraphs, about 100 to 160 words "
            "in total if the evidence supports it. Tell what happened and what the crew did next. "
            "For an overview, use concrete examples from the relevant reports. For a single fact, be brief. "
            "End each paragraph with the numbers of the excerpts you used in square brackets, like [1] or [2][3].",
        },
    ]
    # Docker and the local CLI can reach the same model through different addresses.
    endpoint = os.getenv("QWEN_BASE_URL", "http://127.0.0.1:18081").rstrip("/")
    # Use a fixed temperature and cap the length of the generated answer.
    payload = {"model": GENERATOR_MODEL, "messages": messages, "temperature": 0, "max_tokens": 512}
    request = Request(
        endpoint + "/v1/chat/completions",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    # The CLI and the web server share a single local inference slot.
    with urlopen(request, timeout=600) as response:
        # Read the assistant's text from the first completion.
        answer = json.load(response)["choices"][0]["message"]["content"].strip()
    # An empty completion gives the caller no answer to display.
    if not answer:
        raise ValueError("Qwen returned an empty response.")

    # Return the prose as written. Resolve the citations against this request's ranked passages.
    citations = []
    # Accept separate bracketed references and groups such as [1, 3].
    groups = re.findall(r"\[(\d{1,3}(?:\s*,\s*\d{1,3})*)\]", answer)
    # Keep each excerpt number once in the order Qwen first mentions it.
    numbers = dict.fromkeys(int(n) for group in groups for n in group.split(","))
    for number, row in enumerate(passages, 1):
        # Qwen can also cite a PDF filename and page in prose. Match both fields to the source.
        page_ref = rf"{re.escape(row['pdf_filename'])},?\s+page\s+{row['page_number']}\b"
        if re.search(page_ref, answer, re.IGNORECASE):
            # A filename and page reference counts as a citation to this excerpt.
            numbers[number] = None
    for number in numbers:
        # Ignore citation numbers outside the supplied list.
        if 1 <= number <= len(passages):
            # Excerpt numbers start at one and Python positions start at zero.
            row = passages[number - 1]
            # Attach the retrieved OCR text so the reader can check the citation.
            citations.append(dict(source_number=number, supporting_quote=row["passage_text"], **row))
    return answer, citations
