from fastapi.testclient import TestClient

import function_app
import store
from local_harness import app

client = TestClient(app)

INVOICE_PAYLOAD = {
    "title": "Vendor invoice — December",
    "text": (
        "Invoice INV-1042. Bill to Accounts Payable. Amount due "
        "$4,250.00 by 2026-12-31. Payment terms Net 30. "
        "Questions: billing@example.com."
    ),
}


def test_health():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "healthy"


def test_submit_document_processes_end_to_end():
    response = client.post("/documents", json=INVOICE_PAYLOAD)
    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "processed"
    assert body["category"] == "invoice"
    assert body["entities"]["emails"] == ["billing@example.com"]

    fetched = client.get(f"/documents/{body['id']}")
    assert fetched.status_code == 200
    assert fetched.json()["id"] == body["id"]


def test_get_unknown_document_404():
    assert client.get("/documents/does-not-exist").status_code == 404


def test_submit_rejects_empty_text():
    response = client.post("/documents", json={"title": "x", "text": "  "})
    assert response.status_code == 400


def test_list_documents():
    client.post("/documents", json=INVOICE_PAYLOAD)
    response = client.get("/documents")
    assert response.status_code == 200
    assert len(response.json()) == 1


def test_queue_flow_submit_then_drain():
    accepted = function_app.handle_submit(INVOICE_PAYLOAD)
    assert accepted["status"] == "queued"
    assert store.queue_depth() == 1
    results = function_app.drain_queue()
    assert len(results) == 1
    assert store.get_result(accepted["id"])["category"] == "invoice"


def test_blob_handler_processes_content():
    result = function_app.handle_blob(
        "incoming/contract.txt",
        b"This agreement between the parties: whereas the effective "
        b"date is January 15, 2027, termination and liability follow "
        b"the governing law clause.",
    )
    assert result["category"] == "contract"
    assert result["index_record"]["source"] == "blob"
