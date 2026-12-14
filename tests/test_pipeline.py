from pipeline import (
    build_index_record,
    classify,
    extract_entities,
    normalize_text,
    process_document,
    summarize,
)

INVOICE = (
    "Invoice INV-1042. Bill to Accounts Payable. Amount due $4,250.00 "
    "by 2026-12-31. Payment terms Net 30. Subtotal $4,000.00, tax due "
    "$250.00. Questions: billing@example.com."
)
CONTRACT = (
    "This agreement is made between the parties. Whereas the parties "
    "agree to the terms and conditions herein, the effective date is "
    "January 15, 2027. Termination and liability are governed by the "
    "governing law clause. Signatures follow."
)
POLICY = (
    "Company policy: employees must complete compliance training. This "
    "procedure and guideline state that approval required for exceptions. "
    "The code of conduct and retention policy apply to all staff."
)
SUPPORT = (
    "Support request ticket 8812. Issue reported: user cannot access the "
    "portal. Error message shown at login. Troubleshooting and resolution "
    "steps attached. Help desk incident opened."
)


def test_normalize_text_collapses_whitespace_and_controls():
    raw = "Hello\r\n\r\n\r\n  world\t\x01  again"
    assert normalize_text(raw) == "Hello\n\nworld again"
    assert normalize_text("") == ""


def test_classify_invoice():
    result = classify(INVOICE)
    assert result["category"] == "invoice"
    assert result["confidence"] > 0.5
    assert "invoice" in result["matched_keywords"]


def test_classify_contract():
    assert classify(CONTRACT)["category"] == "contract"


def test_classify_policy():
    assert classify(POLICY)["category"] == "policy"


def test_classify_support():
    assert classify(SUPPORT)["category"] == "support"


def test_classify_other_when_no_keywords():
    result = classify("The quarterly picnic moved to the lakeside pavilion.")
    assert result["category"] == "other"
    assert result["confidence"] == 0.5


def test_extract_entities_dates_amounts_emails():
    entities = extract_entities(INVOICE + " Signed December 13, 2026, ref 12/01/2026.")
    assert "2026-12-31" in entities["dates"]
    assert "December 13, 2026" in entities["dates"]
    assert "12/01/2026" in entities["dates"]
    assert "$4,250.00" in entities["amounts"]
    assert entities["emails"] == ["billing@example.com"]


def test_summarize_picks_representative_sentences():
    text = (
        "Cats sleep all day. Dogs bark at night. Cats and dogs both need "
        "food. Cats sleep in sunny spots. Quantum computers use qubits."
    )
    summary = summarize(text, max_sentences=2)
    assert summary.count(".") == 2
    assert "Cats" in summary


def test_summarize_short_text_returned_whole():
    assert summarize("One sentence only.") == "One sentence only."


def test_build_index_record_shape_for_ai_search():
    record = build_index_record(
        "doc-1", "Invoice", classify(INVOICE), "summary",
        extract_entities(INVOICE), INVOICE, {"source": "blob"},
    )
    assert record["@search.action"] == "mergeOrUpload"
    assert record["id"] == "doc-1"
    assert record["category"] == "invoice"
    assert record["source"] == "blob"
    assert "$4,250.00" in record["amounts"]


def test_process_document_end_to_end():
    result = process_document("Vendor invoice", INVOICE,
                              metadata={"source": "http"})
    assert result["status"] == "processed"
    assert result["category"] == "invoice"
    assert result["word_count"] > 10
    assert result["index_record"]["id"] == result["id"]
    assert result["entities"]["emails"] == ["billing@example.com"]
