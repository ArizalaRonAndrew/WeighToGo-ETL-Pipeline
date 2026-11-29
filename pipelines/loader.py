"""Compatibility imports for the Stage 3 target loader."""

from pipelines.loading.loader import (
    LoadResult,
    LoadValidationError,
    TargetLoader,
    create_psycopg_connection,
    load_batch,
    load_handoff,
    load_result,
    load_transformation_result,
    write_load_log,
)

__all__ = [
    "LoadResult",
    "LoadValidationError",
    "TargetLoader",
    "create_psycopg_connection",
    "load_batch",
    "load_handoff",
    "load_result",
    "load_transformation_result",
    "write_load_log",
]
