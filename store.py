"""In-memory result store and work queue.

Stands in for the Azure pieces so the pipeline demos end to end locally:
the queue list mirrors Azure Storage Queue (``process-document``) and the
result dict mirrors the ``processed`` blob container / result records.
In Azure, the queue trigger and blob writes replace this module; the
pipeline stages do not change.
"""

from __future__ import annotations

import threading

_lock = threading.Lock()
_results: dict[str, dict] = {}
_queue: list[dict] = []


def enqueue(message: dict) -> None:
    with _lock:
        _queue.append(message)


def dequeue_all() -> list[dict]:
    with _lock:
        messages, _queue[:] = list(_queue), []
        return messages


def queue_depth() -> int:
    with _lock:
        return len(_queue)


def save_result(result: dict) -> dict:
    with _lock:
        _results[result["id"]] = result
    return result


def get_result(document_id: str) -> dict | None:
    with _lock:
        return _results.get(document_id)


def list_results() -> list[dict]:
    with _lock:
        return list(_results.values())


def clear() -> None:
    """Reset state (tests)."""
    with _lock:
        _results.clear()
        _queue.clear()
