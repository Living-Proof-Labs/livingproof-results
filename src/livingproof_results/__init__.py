# SPDX-License-Identifier: Apache-2.0
"""The run.json results contract, run folder writer/reader and local store for Living Proof Labs."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("livingproof-results")
except PackageNotFoundError:
    __version__ = "0.1.dev0"

from livingproof_results.conformance import (
    BAD_FIXTURES,
    GOLDEN_RUN_ID,
    ConformanceError,
    assert_conforms,
    check_conformance,
    conformance_problems,
    copy_golden,
    golden_run,
    is_results_folder,
    make_bad_fixture,
    run_ids,
)
from livingproof_results.run import (
    ROLE_EVALUATOR_OUTPUT,
    ROLE_EVALUATOR_RESULT,
    ROLE_EVIDENCE_MANIFEST,
    ROLE_FILE,
    ROLE_OBSERVATION,
    ROLE_STOP_RECORD,
    ROLE_THRESHOLDS,
    ROLE_VIDEO,
    ROLES,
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
from livingproof_results.snapshot import (
    RunSnapshot,
    SnapshotConflictError,
    select_latest_snapshot,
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
    "BAD_FIXTURES",
    "DEFAULT_PAGE_LIMIT",
    "GOLDEN_RUN_ID",
    "MAX_PAGE_LIMIT",
    "ROLES",
    "ROLE_EVALUATOR_OUTPUT",
    "ROLE_EVALUATOR_RESULT",
    "ROLE_EVIDENCE_MANIFEST",
    "ROLE_FILE",
    "ROLE_OBSERVATION",
    "ROLE_STOP_RECORD",
    "ROLE_THRESHOLDS",
    "ROLE_VIDEO",
    "RUN_FORMAT",
    "Artifact",
    "ConformanceError",
    "CorruptRunWarning",
    "Page",
    "Run",
    "RunSnapshot",
    "RunVerificationError",
    "RunWriter",
    "SnapshotConflictError",
    "StoreUnavailableError",
    "__version__",
    "assert_conforms",
    "check_conformance",
    "conformance_problems",
    "copy_golden",
    "golden_run",
    "is_results_folder",
    "list_runs",
    "load_run",
    "load_schema",
    "make_bad_fixture",
    "open_run",
    "open_stored_run",
    "rebuild_index",
    "run_ids",
    "save_run",
    "schema_text",
    "select_latest_snapshot",
    "verify_run",
]
