"""Document-processing pipeline stages (pure, unit-testable functions)."""

from pipeline.stages import (
    build_index_record,
    classify,
    extract_entities,
    normalize_text,
    process_document,
    summarize,
)

__all__ = [
    "build_index_record",
    "classify",
    "extract_entities",
    "normalize_text",
    "process_document",
    "summarize",
]
