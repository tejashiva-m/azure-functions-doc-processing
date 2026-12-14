"""Local HTTP harness — run the same pipeline without Azure.

Azure Functions Core Tools and an Azure subscription are NOT required:
this FastAPI app exposes the document workflow over HTTP and drives the
exact handlers the Functions triggers call (submit -> queue -> process
-> result). The queue is drained synchronously here so a demo returns
the processed result immediately; in Azure the queue trigger does that
asynchronously and scales independently.

Run:  uvicorn local_harness:app --reload --port 8000
Then: POST /documents, GET /documents/{id}, GET /health
"""

from __future__ import annotations

import logging

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

import store
import telemetry
from function_app import drain_queue, handle_submit

logging.basicConfig(level=logging.INFO, format="%(message)s")

app = FastAPI(
    title="Azure Functions Document Processing (local harness)",
    description=(
        "Local demo of an Azure Functions document-processing workflow. "
        "No Azure resources are contacted."
    ),
    version="1.0.0",
)


class DocumentSubmission(BaseModel):
    title: str = Field(..., examples=["Vendor invoice — December"])
    text: str = Field(
        ...,
        examples=[
            "Invoice INV-1042. Bill to Accounts Payable. Amount due "
            "$4,250.00 by 2026-12-31. Payment terms Net 30. Questions: "
            "billing@example.com."
        ],
    )
    source: str = "http"


@app.get("/health")
def health() -> dict:
    return {
        "status": "healthy",
        "queue_depth": store.queue_depth(),
        "processed_count": len(store.list_results()),
    }


@app.post("/documents", status_code=201)
def submit_document(submission: DocumentSubmission) -> dict:
    """Submit a document; returns the processed result.

    Mirrors POST /api/documents (HTTP trigger) + queue trigger, drained
    synchronously for the local demo.
    """
    telemetry.new_correlation_id()
    try:
        accepted = handle_submit(submission.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    results = drain_queue()
    for result in results:
        if result["id"] == accepted["id"]:
            return result
    raise HTTPException(status_code=500, detail="Processing did not complete.")


@app.get("/documents/{document_id}")
def get_document(document_id: str) -> dict:
    result = store.get_result(document_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    return result


@app.get("/documents")
def list_documents() -> list[dict]:
    return store.list_results()
