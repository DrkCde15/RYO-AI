"""Contratos de workers (JSON Schema + Pydantic) e ponte para workers Go."""

from core.workers.contracts import (
    SCHEMA_DIR,
    SCHEMA_NAMES,
    SCHEMA_VERSION,
    WorkerCancellation,
    WorkerHeartbeat,
    WorkerJob,
    WorkerResult,
    WorkerResultError,
    load_schema,
    validate_payload,
)

__all__ = [
    "SCHEMA_DIR",
    "SCHEMA_NAMES",
    "SCHEMA_VERSION",
    "WorkerCancellation",
    "WorkerHeartbeat",
    "WorkerJob",
    "WorkerResult",
    "WorkerResultError",
    "load_schema",
    "validate_payload",
]
