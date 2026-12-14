"""Structured telemetry with correlation IDs.

Locally, events are emitted as single-line JSON to the console (via the
standard ``logging`` module). The event/metric shapes mirror Application
Insights custom events and custom metrics, so in Azure the same payloads
map onto ``trackEvent`` / ``trackMetric``-style telemetry collected by
the Functions host's Application Insights integration. No telemetry is
sent anywhere by this module itself.
"""

from __future__ import annotations

import json
import logging
import uuid
from contextvars import ContextVar

logger = logging.getLogger("doc_processing.telemetry")

_correlation_id: ContextVar[str | None] = ContextVar(
    "correlation_id", default=None
)


def new_correlation_id() -> str:
    """Start a new correlation scope and return its ID."""
    cid = str(uuid.uuid4())
    _correlation_id.set(cid)
    return cid


def get_correlation_id() -> str:
    """Return the current correlation ID, creating one if needed."""
    cid = _correlation_id.get()
    if cid is None:
        cid = new_correlation_id()
    return cid


def set_correlation_id(correlation_id: str) -> str:
    _correlation_id.set(correlation_id)
    return correlation_id


def log_event(
    name: str,
    properties: dict | None = None,
    metrics: dict | None = None,
) -> dict:
    """Emit an Application Insights-style custom event as JSON.

    Returns the payload dict (useful for tests and for callers that want
    to forward it). ``properties`` are string dimensions; ``metrics``
    are numeric measurements — the same split App Insights uses.
    """
    payload = {
        "event": name,
        "correlationId": get_correlation_id(),
        "properties": {str(k): str(v) for k, v in (properties or {}).items()},
        "metrics": {str(k): float(v) for k, v in (metrics or {}).items()},
    }
    logger.info(json.dumps(payload))
    return payload


def log_metric(name: str, value: float, properties: dict | None = None) -> dict:
    """Emit a single custom metric."""
    return log_event(name, properties=properties, metrics={name: value})
