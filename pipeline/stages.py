"""Document-processing pipeline stages.

Each stage is a pure function so it can be unit-tested without Azure,
a Functions host, or any network access. The same stages are called by
the Azure Functions triggers in ``function_app.py`` and by the local
FastAPI harness in ``local_harness.py``.

Stages: extract (normalize) -> classify -> summarize -> extract
entities -> build an index record shaped for Azure AI Search.
"""

from __future__ import annotations

import re
import unicodedata
import uuid
from collections import Counter
from datetime import datetime, timezone

# ---------------------------------------------------------------------------
# Stage 1: extract / normalize
# ---------------------------------------------------------------------------

_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def normalize_text(text: str) -> str:
    """Normalize raw document text.

    In production this stage sits behind a format-specific extractor
    (PDF/DOCX/OCR). Here the input is already text, so extraction is
    Unicode normalization plus whitespace/control-character cleanup.
    """
    if not text:
        return ""
    text = unicodedata.normalize("NFKC", text)
    text = _CONTROL_CHARS.sub(" ", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    # Collapse runs of spaces/tabs, keep paragraph breaks.
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" ?\n ?", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


# ---------------------------------------------------------------------------
# Stage 2: classify (keyword / rule based)
# ---------------------------------------------------------------------------

CATEGORY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "invoice": (
        "invoice", "amount due", "bill to", "payment terms", "net 30",
        "purchase order", "subtotal", "tax due", "remittance",
    ),
    "contract": (
        "agreement", "whereas", "the parties", "effective date",
        "termination", "liability", "governing law", "signatures",
        "terms and conditions", "indemnify",
    ),
    "policy": (
        "policy", "procedure", "compliance", "must not", "employees must",
        "guideline", "code of conduct", "retention", "approval required",
    ),
    "support": (
        "ticket", "support request", "issue reported", "troubleshooting",
        "error message", "cannot access", "help desk", "incident",
        "resolution steps",
    ),
}


def classify(text: str) -> dict:
    """Classify a document into a category with a confidence score.

    Rule-based keyword scoring: transparent and testable. In a
    production Azure AI deployment this stage is where a model call
    (Azure OpenAI / AI Foundry) would slot in behind the same interface.
    """
    lowered = text.lower()
    scores: dict[str, int] = {}
    matched: dict[str, list[str]] = {}
    for category, keywords in CATEGORY_KEYWORDS.items():
        hits = [kw for kw in keywords if kw in lowered]
        # Count occurrences, not just presence, so repeated signals win.
        scores[category] = sum(lowered.count(kw) for kw in hits)
        matched[category] = hits

    total = sum(scores.values())
    if total == 0:
        return {"category": "other", "confidence": 0.5, "matched_keywords": []}

    best = max(scores, key=lambda c: scores[c])
    confidence = round(scores[best] / total, 3)
    return {
        "category": best,
        "confidence": confidence,
        "matched_keywords": matched[best],
    }


# ---------------------------------------------------------------------------
# Stage 3: summarize (extractive)
# ---------------------------------------------------------------------------

_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")
_STOPWORDS = frozenset(
    "the a an and or of to in for on with is are was were be been this that "
    "it as at by from will shall may must not".split()
)


def summarize(text: str, max_sentences: int = 2) -> str:
    """Extractive summary: highest-scoring sentences, original order."""
    sentences = [s.strip() for s in _SENTENCE_SPLIT.split(text) if s.strip()]
    if len(sentences) <= max_sentences:
        return " ".join(sentences)

    words = [
        w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in _STOPWORDS
    ]
    freq = Counter(words)

    def score(sentence: str) -> float:
        tokens = [
            w for w in re.findall(r"[a-z0-9]+", sentence.lower())
            if w not in _STOPWORDS
        ]
        if not tokens:
            return 0.0
        return sum(freq[w] for w in tokens) / len(tokens)

    ranked = sorted(range(len(sentences)), key=lambda i: score(sentences[i]),
                    reverse=True)
    chosen = sorted(ranked[:max_sentences])
    return " ".join(sentences[i] for i in chosen)


# ---------------------------------------------------------------------------
# Stage 4: extract entities (regex)
# ---------------------------------------------------------------------------

_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_AMOUNT = re.compile(
    r"(?:\$|USD\s?)\s?\d{1,3}(?:,\d{3})*(?:\.\d{2})?|\d+(?:\.\d{2})?\s?(?:USD|dollars)",
    re.IGNORECASE,
)
_DATE_PATTERNS = (
    re.compile(r"\b\d{4}-\d{2}-\d{2}\b"),                       # 2026-12-13
    re.compile(r"\b\d{1,2}/\d{1,2}/\d{4}\b"),                  # 12/13/2026
    re.compile(                                                  # Dec 13, 2026
        r"\b(?:January|February|March|April|May|June|July|August|"
        r"September|October|November|December)\s+\d{1,2},\s+\d{4}\b"
    ),
)


def extract_entities(text: str) -> dict:
    """Extract dates, monetary amounts, and email addresses."""
    dates: list[str] = []
    for pattern in _DATE_PATTERNS:
        dates.extend(pattern.findall(text))
    return {
        "dates": sorted(set(dates)),
        "amounts": sorted(set(m.strip() for m in _AMOUNT.findall(text))),
        "emails": sorted(set(_EMAIL.findall(text))),
    }


# ---------------------------------------------------------------------------
# Stage 5: index record (Azure AI Search shape)
# ---------------------------------------------------------------------------

def build_index_record(
    document_id: str,
    title: str,
    classification: dict,
    summary: str,
    entities: dict,
    content: str,
    metadata: dict | None = None,
) -> dict:
    """Build a document shaped for an Azure AI Search index.

    The ``@search.action`` field and flat field layout match what the
    Azure AI Search indexing API expects; locally the record is just
    returned/stored so the shape can be inspected and tested.
    """
    return {
        "@search.action": "mergeOrUpload",
        "id": document_id,
        "title": title,
        "category": classification["category"],
        "categoryConfidence": classification["confidence"],
        "summary": summary,
        "content": content,
        "dates": entities["dates"],
        "amounts": entities["amounts"],
        "emails": entities["emails"],
        "source": (metadata or {}).get("source", "unknown"),
    }


# ---------------------------------------------------------------------------
# Orchestration: run all stages
# ---------------------------------------------------------------------------

def process_document(
    title: str,
    text: str,
    document_id: str | None = None,
    metadata: dict | None = None,
) -> dict:
    """Run the full pipeline and return the processed result record."""
    document_id = document_id or str(uuid.uuid4())
    normalized = normalize_text(text)
    classification = classify(normalized)
    summary = summarize(normalized)
    entities = extract_entities(normalized)
    index_record = build_index_record(
        document_id, title, classification, summary, entities,
        normalized, metadata,
    )
    return {
        "id": document_id,
        "title": title,
        "status": "processed",
        "category": classification["category"],
        "confidence": classification["confidence"],
        "matched_keywords": classification["matched_keywords"],
        "summary": summary,
        "entities": entities,
        "word_count": len(normalized.split()),
        "index_record": index_record,
        "processed_at": datetime.now(timezone.utc).isoformat(),
    }
