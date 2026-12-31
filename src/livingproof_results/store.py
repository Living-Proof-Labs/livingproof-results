# SPDX-License-Identifier: Apache-2.0
"""Default local results store: whole run folders under ``runs/<id>/`` plus a derived ``index.json``."""

import json
import os
import re
import shutil
import tempfile
import warnings
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import cache
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as distribution_version
from importlib.resources import files
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from livingproof_results.run import (
    FORMAT_CHECKER,
    RUN_FILE,
    Run,
    open_run,
    read_manifest,
    verify_run,
)

RUN_ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
DEFAULT_PAGE_LIMIT = 20
MAX_PAGE_LIMIT = 100
INDEX_SUMMARY_KEYS = ("verdict", "trial", "started_at")
INDEX_SCHEMA_RESOURCE = ("schema", "index.schema.json")
PRODUCER_NAME = "livingproof-results"


class CorruptRunWarning(UserWarning):
    """Warned when a stored run's ``run.json`` cannot be read and the run is left out of the index."""


class StoreUnavailableError(RuntimeError):
    """Raised when the results store or backing storage is temporarily unavailable."""


class IndexDescriptorError(ValueError):
    """Raised before writing when the ``index.json`` descriptor breaks the index schema.

    ``problems`` lists each violation, for example a ``source`` without a ``kind``.
    """

    def __init__(self, problems: list[str]) -> None:
        self.problems = problems
        super().__init__("Invalid index.json descriptor: " + "; ".join(problems))


@dataclass(frozen=True)
class Page[T]:
    """A paginated slice of results."""

    items: list[T]
    total: int
    limit: int
    offset: int

    @property
    def has_more(self) -> bool:
        return self.offset + len(self.items) < self.total

    @property
    def next_offset(self) -> int | None:
        return self.offset + len(self.items) if self.has_more else None

    def to_dict(self) -> dict[str, Any]:
        return {
            "items": self.items,
            "total": self.total,
            "limit": self.limit,
            "offset": self.offset,
            "has_more": self.has_more,
            "next_offset": self.next_offset,
        }


def validate_run_id(run_id: str) -> str:
    """Validate that a run ID is a single safe filename stem."""
    if not RUN_ID_PATTERN.fullmatch(run_id) or ".." in run_id:
        raise ValueError(f"Invalid run ID {run_id!r}.")
    return run_id


def validate_pagination(
    limit: int = DEFAULT_PAGE_LIMIT,
    offset: int = 0,
) -> tuple[int, int]:
    """Validate pagination bounds (`1 <= limit <= MAX_PAGE_LIMIT`, `offset >= 0`)."""
    if isinstance(limit, bool) or not isinstance(limit, int):
        raise TypeError(f"limit must be an integer, got {limit!r}.")
    if limit < 1 or limit > MAX_PAGE_LIMIT:
        raise ValueError(f"limit must be between 1 and {MAX_PAGE_LIMIT}, got {limit}.")
    if isinstance(offset, bool) or not isinstance(offset, int):
        raise TypeError(f"offset must be an integer, got {offset!r}.")
    if offset < 0:
        raise ValueError(f"offset must be >= 0, got {offset}.")
    return limit, offset


def _require_store_dir(store_dir: Path) -> Path:
    if not store_dir.is_dir():
        raise FileNotFoundError(f"Results store directory does not exist: {store_dir}")
    return store_dir


def _runs_dir(store_dir: Path) -> Path:
    return _require_store_dir(store_dir) / "runs"


def _atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=path.parent,
        prefix=f".{path.name}.",
        suffix=".tmp",
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _load_json_object(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise TypeError(f"Expected a JSON object in {path}.")
    return payload


def _all_run_ids(store_dir: Path) -> list[str]:
    runs_dir = _runs_dir(store_dir)
    if not runs_dir.is_dir():
        return []
    return sorted(
        entry.name
        for entry in runs_dir.iterdir()
        if RUN_ID_PATTERN.fullmatch(entry.name) and entry.is_dir() and (entry / RUN_FILE).is_file()
    )


def init_store(store_dir: Path) -> Path:
    """Initialize a results store directory with ``runs/`` and ``index.json``."""
    store_dir.mkdir(parents=True, exist_ok=True)
    (store_dir / "runs").mkdir(parents=True, exist_ok=True)
    ensure_index(store_dir)
    return store_dir


def run_dir(store_dir: Path, run_id: str, *, must_exist: bool = False) -> Path:
    """Return ``<store_dir>/runs/<id>`` for a validated ``run_id``."""
    safe_id = validate_run_id(run_id)
    folder = _runs_dir(store_dir) / safe_id
    if must_exist and not (folder.is_dir() and (folder / RUN_FILE).is_file()):
        raise FileNotFoundError(f"Run {safe_id!r} was not found in {store_dir / 'runs'}.")
    return folder


def run_path(store_dir: Path, run_id: str, *, must_exist: bool = False) -> Path:
    """Return ``<store_dir>/runs/<id>/run.json`` for a validated ``run_id``."""
    return run_dir(store_dir, run_id, must_exist=must_exist) / RUN_FILE


def run_exists(store_dir: Path, run_id: str) -> bool:
    """Return ``True`` if ``<store_dir>/runs/<id>/run.json`` exists."""
    return run_path(store_dir, run_id).is_file()


def open_stored_run(store_dir: Path, run_id: str) -> Run:
    """Open a stored run for reading by id."""
    return open_run(run_dir(store_dir, run_id, must_exist=True))


def _copy_run_tree(source: Path, target: Path) -> None:
    """Copy ``run.json`` and every listed artifact from ``source`` into new folder ``target``."""
    run = open_run(source)
    target.mkdir(parents=False, exist_ok=True)
    for root, dirnames, _ in os.walk(source):
        for name in dirnames:
            directory = Path(root) / name
            if not directory.is_symlink():
                (target / directory.relative_to(source)).mkdir(parents=True, exist_ok=True)
    for artifact in run.artifacts:
        destination = target.joinpath(*artifact.path.split("/"))
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(run.path(artifact), destination)
    shutil.copyfile(source / RUN_FILE, target / RUN_FILE)


def save_run(store_dir: Path, folder: Path) -> Path:
    """Verify a run folder, then store it atomically under ``<store_dir>/runs/<id>/``.

    A folder that fails verification is refused before the store is touched. Saving the
    same run again is a no-op; a different run with an existing id is refused.
    Returns the stored run folder.
    """
    source = Path(folder)
    run = verify_run(source)
    safe_id = validate_run_id(run.id)
    runs_dir = store_dir / "runs"
    final = runs_dir / safe_id
    if final.exists():
        if (final / RUN_FILE).read_bytes() != (source / RUN_FILE).read_bytes():
            raise FileExistsError(f"A different run {safe_id!r} is already stored at {final}.")
        verify_run(final)
        rebuild_index(store_dir)
        return final
    created = [d for d in (store_dir, runs_dir) if not d.exists()]
    runs_dir.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(dir=runs_dir, prefix=".incoming-"))
    try:
        _copy_run_tree(source, staging)
        verify_run(staging)
        os.rename(staging, final)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        for directory in reversed(created):
            try:
                directory.rmdir()
            except OSError:
                pass
        raise
    rebuild_index(store_dir)
    return final


def load_run(store_dir: Path, run_id: str, dest: Path) -> Path:
    """Copy the whole stored run folder ``runs/<id>/`` to ``dest`` and return ``dest``.

    ``dest`` must not exist or must be an empty directory. The copy is verified before it
    appears at ``dest``.
    """
    source = run_dir(store_dir, run_id, must_exist=True)
    verify_run(source)
    dest = Path(dest)
    if dest.exists() and (not dest.is_dir() or any(dest.iterdir())):
        raise FileExistsError(f"Destination {dest} exists and is not an empty directory.")
    dest.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(dir=dest.parent, prefix=f".{dest.name}.incoming-"))
    try:
        _copy_run_tree(source, staging)
        verify_run(staging)
        if dest.exists():
            dest.rmdir()
        os.rename(staging, dest)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return dest


def index_path(store_dir: Path) -> Path:
    """Return ``<store_dir>/index.json`` for an existing results store directory."""
    return _require_store_dir(store_dir) / "index.json"


def index_entry(store_dir: Path, run_id: str) -> dict[str, Any]:
    """Return the derived index entry for one stored run, read from its ``run.json`` alone."""
    manifest = read_manifest(run_dir(store_dir, run_id, must_exist=True))
    entry: dict[str, Any] = {"id": manifest.get("id", run_id)}
    for key in INDEX_SUMMARY_KEYS:
        if key in manifest:
            entry[key] = manifest[key]
    entry["manifest"] = f"runs/{run_id}/{RUN_FILE}"
    return entry


def index_schema_text() -> str:
    """Return the shipped ``index.schema.json`` text exactly as packaged."""
    resource = files("livingproof_results")
    for part in INDEX_SCHEMA_RESOURCE:
        resource = resource / part
    return resource.read_text(encoding="utf-8")


@cache
def _index_schema() -> dict[str, Any]:
    return json.loads(index_schema_text())


def load_index_schema() -> dict[str, Any]:
    """Return a copy of the shipped ``index.json`` JSON Schema."""
    return json.loads(index_schema_text())


def index_schema_errors(index: Any) -> list[str]:
    """Return violations of ``index`` against the shipped index schema (empty if valid)."""
    validator = Draft202012Validator(_index_schema(), format_checker=FORMAT_CHECKER)
    errors = sorted(validator.iter_errors(index), key=lambda e: [str(p) for p in e.absolute_path])
    return [
        f"{'/'.join(str(part) for part in error.absolute_path) or '<root>'}: {error.message}"
        for error in errors
    ]


def _validate_index_limit(limit: int | None) -> int | None:
    if limit is None:
        return None
    if isinstance(limit, bool) or not isinstance(limit, int):
        raise TypeError(f"limit must be an integer or None, got {limit!r}.")
    if limit < 1:
        raise ValueError(f"limit must be at least 1, got {limit}.")
    return limit


def _producer() -> dict[str, str]:
    try:
        package_version = distribution_version(PRODUCER_NAME)
    except PackageNotFoundError:
        package_version = "0.1.dev0"
    return {"name": PRODUCER_NAME, "version": package_version}


def _utc_now() -> datetime:
    return datetime.now(UTC)


def derived_index(store_dir: Path, *, limit: int | None = None) -> dict[str, Any]:
    """Return the ``index.json`` run list derived from the ``runs/<id>/run.json`` files alone.

    Nothing is written. Runs whose ``run.json`` cannot be read are left out with a
    :class:`CorruptRunWarning`. With ``limit``, only the newest ``limit`` readable runs
    (the highest run ids; UUIDv7 ids sort oldest to newest) are listed, oldest first.
    """
    runs, _ = _derived_runs(store_dir, _validate_index_limit(limit), stacklevel=3)
    return {"runs": runs}


def _derived_runs(
    store_dir: Path, limit: int | None, *, stacklevel: int
) -> tuple[list[dict[str, Any]], bool]:
    """Return ``(runs, more_available)``.

    With a limit, read the newest runs until ``limit + 1`` are readable, then trim to
    ``limit``: ``more_available`` is true only when that extra run exists.
    """
    run_ids = _all_run_ids(store_dir)
    if limit is not None:
        run_ids.reverse()
    entries: list[dict[str, Any]] = []
    for run_id in run_ids:
        if limit is not None and len(entries) > limit:
            break
        try:
            entries.append(index_entry(store_dir, run_id))
        except (OSError, ValueError) as exc:
            warnings.warn(
                f"Skipping run {run_id!r} in the index: unreadable run.json ({exc}).",
                CorruptRunWarning,
                stacklevel=stacklevel,
            )
    if limit is None:
        return entries, False
    more_available = len(entries) > limit
    kept = entries[:limit]
    kept.reverse()
    return kept, more_available


def _validate_more_available(more_available: bool | None) -> bool | None:
    if more_available is None or isinstance(more_available, bool):
        return more_available
    raise TypeError(f"more_available must be a boolean or None, got {more_available!r}.")


def rebuild_index(
    store_dir: Path,
    *,
    limit: int | None = None,
    source: Mapping[str, str] | None = None,
    more_available: bool | None = None,
) -> Path:
    """Rebuild derived ``<store_dir>/index.json`` from the ``runs/<id>/run.json`` files alone.

    The index always carries its descriptor: ``producer`` (this package and version),
    ``source`` (the given ``{"kind", "location", "ref"?}`` mapping, or null when not
    given), ``generated_at`` (UTC), ``limit`` (or null), ``count`` (runs listed) and
    ``more_available``. With ``limit`` only the newest ``limit`` runs are listed, and
    the writer reads ``limit + 1`` runs and trims to ``limit``. When ``more_available``
    is ``None`` (the default), it is derived from whether an extra older run is stored
    past ``limit``. Pass ``more_available=True`` to record that older runs exist beyond
    ``limit`` without keeping an unlisted older run in ``runs/`` (requires an integer
    ``limit`` and at least ``limit`` readable runs). Pass ``more_available=False`` only
    when no extra older run is stored past ``limit``. Raises :class:`IndexDescriptorError`
    before writing when ``source`` or ``more_available`` breaks the index contract, and
    ``TypeError`` or ``ValueError`` for an invalid ``limit`` or non-boolean
    ``more_available``.
    """
    valid_limit = _validate_index_limit(limit)
    valid_more = _validate_more_available(more_available)
    if valid_more is True and valid_limit is None:
        raise IndexDescriptorError(
            ["more_available cannot be true without an integer limit; pass limit=<int> >= 1"]
        )
    descriptor: dict[str, Any] = {
        "producer": _producer(),
        "source": None if source is None else dict(source),
        "generated_at": _utc_now().astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "limit": valid_limit,
    }
    probe = {**descriptor, "runs": []}
    if valid_more is not None:
        probe["more_available"] = valid_more
    problems = index_schema_errors(probe)
    if problems:
        raise IndexDescriptorError(problems)
    runs, derived_more = _derived_runs(store_dir, valid_limit, stacklevel=3)
    if valid_more is None:
        effective_more = derived_more
    elif valid_more:
        assert valid_limit is not None
        if len(runs) < valid_limit:
            noun = "run" if len(runs) == 1 else "runs"
            hint = (
                "omit more_available"
                if not runs
                else f"omit more_available or lower limit to {len(runs)}"
            )
            raise IndexDescriptorError(
                [
                    (
                        f"more_available cannot be true when only {len(runs)} readable {noun} "
                        f"exist for limit {valid_limit}; {hint}"
                    )
                ]
            )
        effective_more = True
    else:
        if derived_more:
            raise IndexDescriptorError(
                [
                    (
                        f"more_available cannot be false when runs beyond limit {valid_limit} "
                        "are stored in runs/"
                    )
                ]
            )
        effective_more = False
    index = {**descriptor, "count": len(runs), "more_available": effective_more, "runs": runs}
    target = index_path(store_dir)
    _atomic_write_text(target, json.dumps(index, indent=2) + "\n")
    return target


def ensure_index(store_dir: Path) -> Path:
    """Return ``<store_dir>/index.json``, building it from ``runs/`` if missing."""
    target = index_path(store_dir)
    if not target.is_file():
        return rebuild_index(store_dir)
    return target


def load_index(store_dir: Path, *, rebuild_if_missing: bool = True) -> dict[str, Any]:
    """Load and parse ``<store_dir>/index.json``, optionally rebuilding if missing."""
    target = ensure_index(store_dir) if rebuild_if_missing else index_path(store_dir)
    if not target.is_file():
        raise FileNotFoundError(f"Index file does not exist: {target}")
    data = _load_json_object(target)
    if not isinstance(data.get("runs"), list):
        raise TypeError(f"Expected 'runs' list in {target}.")
    return data


def list_runs_page(
    store_dir: Path,
    *,
    limit: int = DEFAULT_PAGE_LIMIT,
    offset: int = 0,
    rebuild_if_missing: bool = True,
) -> Page[dict[str, Any]]:
    """Return a paginated slice of run entries from the top-level ``index.json``."""
    valid_limit, valid_offset = validate_pagination(limit, offset)
    entries = load_index(store_dir, rebuild_if_missing=rebuild_if_missing)["runs"]
    return Page(
        items=entries[valid_offset : valid_offset + valid_limit],
        total=len(entries),
        limit=valid_limit,
        offset=valid_offset,
    )


def list_runs(
    store_dir: Path,
    *,
    limit: int = DEFAULT_PAGE_LIMIT,
    offset: int = 0,
) -> list[dict[str, Any]]:
    """Return run entries (``id``, ``verdict``, ``trial``, ``started_at``, ``manifest``)."""
    return list_runs_page(store_dir, limit=limit, offset=offset).items


def delete_run(store_dir: Path, run_id: str) -> None:
    """Delete ``<store_dir>/runs/<id>/`` and rebuild ``<store_dir>/index.json``."""
    folder = run_dir(store_dir, run_id, must_exist=True)
    shutil.rmtree(folder)
    rebuild_index(store_dir)
