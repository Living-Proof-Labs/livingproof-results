# SPDX-License-Identifier: Apache-2.0
"""The run.json results contract, run folder writer/reader and local store for Living Proof Labs."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("livingproof-results")
except PackageNotFoundError:
    __version__ = "0.1.dev0"

from livingproof_results.run import (
    RUN_FORMAT,
    Artifact,
    Run,
    RunVerificationError,
    RunWriter,
    load_schema,
    open_run,
    schema_text,
    verify_run,
)
from livingproof_results.store import (
    DEFAULT_PAGE_LIMIT,
    MAX_PAGE_LIMIT,
    CorruptRunWarning,
    Page,
    StoreUnavailableError,
    list_runs,
    load_run,
    open_stored_run,
    rebuild_index,
    save_run,
)

__all__ = [
    "DEFAULT_PAGE_LIMIT",
    "MAX_PAGE_LIMIT",
    "RUN_FORMAT",
    "Artifact",
    "CorruptRunWarning",
    "Page",
    "Run",
    "RunVerificationError",
    "RunWriter",
    "StoreUnavailableError",
    "__version__",
    "list_runs",
    "load_run",
    "load_schema",
    "open_run",
    "open_stored_run",
    "rebuild_index",
    "save_run",
    "schema_text",
    "verify_run",
]
