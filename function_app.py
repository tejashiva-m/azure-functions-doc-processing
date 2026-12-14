"""Azure Functions app (Python v2 programming model).

Three triggers around one shared pipeline:

1. HTTP trigger  ``POST /api/documents`` — accept a document, enqueue it
   on the ``process-document`` Storage Queue, return 202 + document ID.
2. Blob trigger  ``incoming/{name}`` — a new blob in the ``incoming``
   container is processed directly.
3. Queue trigger ``process-document`` — run the pipeline and write the
   result record (the ``processed`` container in Azure; the in-memory
   store locally).

The ``azure.functions`` import is guarded: without the SDK installed, a
small local shim provides the same decorator surface, so the core
handlers and the test suite run anywhere. In Azure, the real SDK and
Functions host provide the triggers, bindings, scaling, and Application
Insights integration.
"""

from __future__ import annotations

import json
import logging
import uuid

import store
import telemetry
from pipeline import process_document

logger = logging.getLogger("doc_processing.function_app")

try:
    import azure.functions as func

    _AZURE_FUNCTIONS_AVAILABLE = True
except ImportError:  # Local shim: same decorator surface, no host.
    _AZURE_FUNCTIONS_AVAILABLE = False

    class _ShimFunctionApp:
        """Records trigger registrations; handlers stay plain functions."""

        def __init__(self) -> None:
            self.triggers: list[dict] = []

        def route(self, route: str, methods: list[str] | None = None,
                  auth_level=None):
            def decorator(fn):
                self.triggers.append(
                    {"type": "http", "route": route, "methods": methods,
                     "handler": fn.__name__}
                )
                return fn
            return decorator

        def blob_trigger(self, arg_name: str, path: str, connection: str):
            def decorator(fn):
                self.triggers.append(
                    {"type": "blob", "path": path, "handler": fn.__name__}
                )
                return fn
            return decorator

        def queue_trigger(self, arg_name: str, queue_name: str,
                          connection: str):
            def decorator(fn):
                self.triggers.append(
                    {"type": "queue", "queue": queue_name,
                     "handler": fn.__name__}
                )
                return fn
            return decorator

    class _ShimHttpResponse:
        def __init__(self, body: str = "", status_code: int = 200,
                     mimetype: str = "application/json") -> None:
            self._body = body.encode()
            self.status_code = status_code
            self.mimetype = mimetype

        def get_body(self) -> bytes:
            return self._body

    class _ShimAuthLevel:
        FUNCTION = "function"
        ANONYMOUS = "anonymous"

    class func:  # type: ignore[no-redef]
        FunctionApp = _ShimFunctionApp
        HttpResponse = _ShimHttpResponse
        AuthLevel = _ShimAuthLevel
        HttpRequest = object
        InputStream = object
        QueueMessage = object


app = func.FunctionApp()


# ---------------------------------------------------------------------------
# Core handlers (trigger-agnostic, unit-testable)
# ---------------------------------------------------------------------------

def handle_submit(payload: dict) -> dict:
    """Validate a submission and enqueue it for processing."""
    title = (payload.get("title") or "").strip()
    text = payload.get("text") or ""
    if not title or not text.strip():
        raise ValueError("Both 'title' and non-empty 'text' are required.")
    document_id = payload.get("id") or str(uuid.uuid4())
    message = {
        "id": document_id,
        "title": title,
        "text": text,
        "source": payload.get("source", "http"),
        "correlationId": telemetry.get_correlation_id(),
    }
    store.enqueue(message)
    telemetry.log_event(
        "DocumentQueued",
        properties={"documentId": document_id, "source": message["source"]},
        metrics={"queueDepth": store.queue_depth()},
    )
    return {"id": document_id, "status": "queued"}


def handle_process_message(message: dict) -> dict:
    """Run the pipeline for one queue message and save the result."""
    if message.get("correlationId"):
        telemetry.set_correlation_id(message["correlationId"])
    result = process_document(
        title=message["title"],
        text=message["text"],
        document_id=message.get("id"),
        metadata={"source": message.get("source", "queue")},
    )
    store.save_result(result)
    telemetry.log_event(
        "DocumentProcessed",
        properties={
            "documentId": result["id"],
            "category": result["category"],
        },
        metrics={
            "confidence": result["confidence"],
            "wordCount": result["word_count"],
        },
    )
    return result


def handle_blob(name: str, content: bytes) -> dict:
    """Process a document arriving in the ``incoming`` container."""
    telemetry.new_correlation_id()
    text = content.decode("utf-8", errors="replace")
    return handle_process_message(
        {"title": name, "text": text, "source": "blob"}
    )


def drain_queue() -> list[dict]:
    """Process every queued message (local stand-in for the host)."""
    return [handle_process_message(m) for m in store.dequeue_all()]


# ---------------------------------------------------------------------------
# Azure Functions triggers (v2 programming model)
# ---------------------------------------------------------------------------

@app.route(route="documents", methods=["POST"],
           auth_level=func.AuthLevel.FUNCTION)
def submit_document(req) -> func.HttpResponse:
    """HTTP trigger: POST /api/documents -> enqueue, return 202."""
    telemetry.new_correlation_id()
    try:
        payload = req.get_json()
    except ValueError:
        return func.HttpResponse(
            json.dumps({"error": "Request body must be JSON."}),
            status_code=400, mimetype="application/json",
        )
    try:
        accepted = handle_submit(payload)
    except ValueError as exc:
        return func.HttpResponse(
            json.dumps({"error": str(exc)}),
            status_code=400, mimetype="application/json",
        )
    return func.HttpResponse(
        json.dumps(accepted), status_code=202,
        mimetype="application/json",
    )


@app.blob_trigger(arg_name="blob", path="incoming/{name}",
                  connection="AzureWebJobsStorage")
def process_incoming_blob(blob) -> None:
    """Blob trigger: new document in 'incoming' -> process it."""
    logger.info("Blob trigger fired for %s (%s bytes)",
                blob.name, blob.length)
    handle_blob(blob.name, blob.read())


@app.queue_trigger(arg_name="msg", queue_name="process-document",
                   connection="AzureWebJobsStorage")
def process_queued_document(msg) -> None:
    """Queue trigger: 'process-document' message -> pipeline -> result."""
    message = json.loads(msg.get_body().decode("utf-8"))
    handle_process_message(message)
