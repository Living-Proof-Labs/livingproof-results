# SPDX-License-Identifier: Apache-2.0
"""Canonical local results folder layout (`runs/<id>.json` and derived `index.json`)."""

import json
import re
from pathlib import Path

RUN_ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")


def validate_run_id(run_id: str) -> str:
    """Validate that a run ID is a single safe filename stem."""
    if not RUN_ID_PATTERN.fullmatch(run_id) or ".." in run_id:
        raise ValueError(f"Invalid run ID {run_id!r}.")
    return run_id


def _runs_dir(store_dir: Path) -> Path:
    if not store_dir.is_dir():
        raise FileNotFoundError(f"Results store directory does not exist: {store_dir}")
    return store_dir / "runs"


def list_runs(store_dir: Path) -> list[str]:
    """Return sorted run IDs present in ``<store_dir>/runs/*.json``."""
    runs_dir = _runs_dir(store_dir)
    if not runs_dir.is_dir():
        return []
    return sorted(
        path.stem for path in runs_dir.iterdir() if path.is_file() and path.suffix == ".json"
    )


def load_run(store_dir: Path, run_id: str) -> dict:
    """Load and parse one stored run JSON by ID from ``<store_dir>/runs/<id>.json``."""
    safe_id = validate_run_id(run_id)
    run_path = _runs_dir(store_dir) / f"{safe_id}.json"
    if not run_path.is_file():
        raise FileNotFoundError(f"Run {safe_id!r} was not found in {store_dir / 'runs'}.")
    return json.loads(run_path.read_text(encoding="utf-8"))


def rebuild_index(store_dir: Path) -> Path:
    """Rebuild derived ``<store_dir>/index.json`` from ``<store_dir>/runs/*.json``."""
    runs_dir = _runs_dir(store_dir)
    entries: list[dict] = []
    if runs_dir.is_dir():
        for run_id in list_runs(store_dir):
            payload = json.loads((runs_dir / f"{run_id}.json").read_text(encoding="utf-8"))
            entry = {"id": payload.get("id", run_id)}
            for key in ("timestamp", "scenario", "outcome", "robot"):
                if key in payload:
                    entry[key] = payload[key]
            entries.append(entry)
    index_path = store_dir / "index.json"
    index_path.write_text(json.dumps({"runs": entries}, indent=2) + "\n", encoding="utf-8")
    return index_path


def save_run(store_dir: Path, run_id: str, payload: dict) -> Path:
    """Write ``<store_dir>/runs/<id>.json`` and rebuild ``<store_dir>/index.json``."""
    safe_id = validate_run_id(run_id)
    runs_dir = store_dir / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)
    run_path = runs_dir / f"{safe_id}.json"
    run_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    rebuild_index(store_dir)
    return run_path
