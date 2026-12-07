# SPDX-License-Identifier: Apache-2.0
"""Canonical local results folder layout (`runs/<id>/run.json` and derived `index.json`)."""

import json
import os
import re
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

RUN_ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
DEFAULT_PAGE_LIMIT = 20
MAX_PAGE_LIMIT = 100
INDEX_SUMMARY_KEYS = ("timestamp", "scenario", "outcome", "robot")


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
        if entry.is_dir() and (entry / "run.json").is_file()
    )


def init_store(store_dir: Path) -> Path:
    """Initialize a canonical results store directory with ``runs/`` and ``index.json``."""
    store_dir.mkdir(parents=True, exist_ok=True)
    (store_dir / "runs").mkdir(parents=True, exist_ok=True)
    ensure_index(store_dir)
    return store_dir


def run_dir(store_dir: Path, run_id: str, *, must_exist: bool = False) -> Path:
    """Return ``<store_dir>/runs/<id>`` for a validated ``run_id``."""
    safe_id = validate_run_id(run_id)
    folder = _runs_dir(store_dir) / safe_id
    if must_exist and not (folder.is_dir() and (folder / "run.json").is_file()):
        raise FileNotFoundError(f"Run {safe_id!r} was not found in {store_dir / 'runs'}.")
    return folder


def run_path(store_dir: Path, run_id: str, *, must_exist: bool = False) -> Path:
    """Return ``<store_dir>/runs/<id>/run.json`` for a validated ``run_id``."""
    folder = run_dir(store_dir, run_id, must_exist=must_exist)
    return folder / "run.json"


def run_exists(store_dir: Path, run_id: str) -> bool:
    """Return ``True`` if ``<store_dir>/runs/<id>/run.json`` exists."""
    return run_path(store_dir, run_id).is_file()


def list_runs_page(
    store_dir: Path,
    *,
    limit: int = DEFAULT_PAGE_LIMIT,
    offset: int = 0,
) -> Page[str]:
    """Return a paginated slice of sorted run IDs from ``<store_dir>/runs/<id>/run.json``."""
    valid_limit, valid_offset = validate_pagination(limit, offset)
    all_ids = _all_run_ids(store_dir)
    items = all_ids[valid_offset : valid_offset + valid_limit]
    return Page(
        items=items,
        total=len(all_ids),
        limit=valid_limit,
        offset=valid_offset,
    )


def list_runs(
    store_dir: Path,
    *,
    limit: int = DEFAULT_PAGE_LIMIT,
    offset: int = 0,
) -> list[str]:
    """Return sorted run IDs present in ``<store_dir>/runs/<id>/run.json`` (paginated)."""
    return list_runs_page(store_dir, limit=limit, offset=offset).items


def load_run(store_dir: Path, run_id: str) -> dict[str, Any]:
    """Load and parse one stored run JSON by ID from ``<store_dir>/runs/<id>/run.json``."""
    path = run_path(store_dir, run_id, must_exist=True)
    return _load_json_object(path)


def index_path(store_dir: Path) -> Path:
    """Return ``<store_dir>/index.json`` for an existing results store directory."""
    return _require_store_dir(store_dir) / "index.json"


def rebuild_index(store_dir: Path) -> Path:
    """Rebuild derived ``<store_dir>/index.json`` from all ``<store_dir>/runs/<id>/run.json``."""
    runs_dir = _runs_dir(store_dir)
    entries: list[dict[str, Any]] = []
    if runs_dir.is_dir():
        for run_id in _all_run_ids(store_dir):
            payload = _load_json_object(runs_dir / run_id / "run.json")
            entry: dict[str, Any] = {"id": payload.get("id", run_id)}
            for key in INDEX_SUMMARY_KEYS:
                if key in payload:
                    entry[key] = payload[key]
            entries.append(entry)
    target = index_path(store_dir)
    _atomic_write_text(target, json.dumps({"runs": entries}, indent=2) + "\n")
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
    runs = data.get("runs")
    if not isinstance(runs, list):
        raise TypeError(f"Expected 'runs' list in {target}.")
    return data


def list_index_page(
    store_dir: Path,
    *,
    limit: int = DEFAULT_PAGE_LIMIT,
    offset: int = 0,
    rebuild_if_missing: bool = True,
) -> Page[dict[str, Any]]:
    """Return a paginated slice of entries from ``<store_dir>/index.json``."""
    valid_limit, valid_offset = validate_pagination(limit, offset)
    data = load_index(store_dir, rebuild_if_missing=rebuild_if_missing)
    entries = data["runs"]
    items = entries[valid_offset : valid_offset + valid_limit]
    return Page(
        items=items,
        total=len(entries),
        limit=valid_limit,
        offset=valid_offset,
    )


def save_run(store_dir: Path, run_id: str, payload: dict[str, Any]) -> Path:
    """Write ``<store_dir>/runs/<id>/run.json`` and rebuild ``<store_dir>/index.json``."""
    if not isinstance(payload, dict):
        raise TypeError("Run payload must be a JSON object.")
    safe_id = validate_run_id(run_id)
    folder = store_dir / "runs" / safe_id
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / "run.json"
    _atomic_write_text(target, json.dumps(payload, indent=2) + "\n")
    rebuild_index(store_dir)
    return target


def delete_run(store_dir: Path, run_id: str) -> None:
    """Delete ``<store_dir>/runs/<id>/`` and rebuild ``<store_dir>/index.json``."""
    folder = run_dir(store_dir, run_id, must_exist=True)
    shutil.rmtree(folder)
    rebuild_index(store_dir)
