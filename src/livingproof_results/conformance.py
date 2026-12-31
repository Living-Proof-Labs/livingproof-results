# SPDX-License-Identifier: Apache-2.0
"""Golden results folder, bad fixtures and the conformance check shared by every consumer.

The verifier (writer) and the reporter (reader) run the same check from the installed
package, so all three agree on one ``run.json`` contract:

- :func:`copy_golden` copies the shipped golden results folder (``runs/<id>/`` plus the
  derived ``index.json``).
- :func:`make_bad_fixture` copies the golden folder with exactly one known defect.
  :data:`BAD_FIXTURES` maps each name to the error text the check must report.
- :func:`conformance_problems` returns every problem of a run folder or a results folder,
  :func:`check_conformance` raises :class:`ConformanceError`, and :func:`assert_conforms`
  is the pytest helper (it raises :class:`AssertionError`).
"""

import json
import os
import shutil
import stat
import warnings
from collections.abc import Callable
from importlib.resources import as_file, files
from pathlib import Path
from typing import Any

from livingproof_results.run import (
    ROLE_FILE,
    ROLE_OBSERVATION,
    RUN_FILE,
    read_manifest,
    verify_manifest,
)
from livingproof_results.store import (
    RUN_ID_PATTERN,
    CorruptRunWarning,
    _derived_runs,
    derived_index,
    index_schema_errors,
)

GOLDEN_RESOURCE = "golden"
GOLDEN_RUN_ID = "0193a8f0-0000-7000-8000-000000000018"
INDEX_FILE = "index.json"
RUNS_DIR = "runs"


class ConformanceError(ValueError):
    """Raised when a run folder or results folder does not meet the ``run.json`` contract."""

    def __init__(self, folder: Path, problems: list[str]) -> None:
        self.folder = folder
        self.problems = problems
        super().__init__(f"{folder} failed conformance: " + "; ".join(problems))


def copy_golden(dest: Path) -> Path:
    """Copy the shipped golden results folder to ``dest`` (which must not exist) and return it.

    The copy is the canonical layout: ``index.json`` plus one ``runs/<id>/`` folder whose
    ``run.json`` lists an evaluator result, an evidence manifest, a media file, an MCAP
    observation and one file with a role no consumer knows.
    """
    dest = Path(dest)
    if dest.exists():
        raise FileExistsError(f"Destination {dest} already exists.")
    with as_file(files("livingproof_results") / GOLDEN_RESOURCE) as source:
        shutil.copytree(source, dest)
    return dest


def golden_run(results_folder: Path) -> Path:
    """Return the golden run folder inside a results folder made by :func:`copy_golden`."""
    return Path(results_folder) / RUNS_DIR / GOLDEN_RUN_ID


def _edit_manifest(folder: Path, change: Callable[[dict[str, Any]], None]) -> None:
    target = folder / RUN_FILE
    manifest = json.loads(target.read_text(encoding="utf-8"))
    change(manifest)
    target.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


def _artifact_file(run: Path, role: str) -> Path:
    manifest = json.loads((run / RUN_FILE).read_text(encoding="utf-8"))
    (entry,) = [a for a in manifest["artifacts"] if a["role"] == role]
    return run.joinpath(*entry["path"].split("/"))


def _set_path(role: str, value: str) -> Callable[[dict[str, Any]], None]:
    def change(manifest: dict[str, Any]) -> None:
        (entry,) = [a for a in manifest["artifacts"] if a["role"] == role]
        entry["path"] = value

    return change


def _tampered_hash(root: Path) -> None:
    media = _artifact_file(golden_run(root), ROLE_FILE)
    media.write_bytes(media.read_bytes() + b"tampered")


def _missing_file(root: Path) -> None:
    _artifact_file(golden_run(root), ROLE_FILE).unlink()


def _dot_dot_path(root: Path) -> None:
    _edit_manifest(golden_run(root), _set_path(ROLE_FILE, "../evidence.json"))


def _absolute_path(root: Path) -> None:
    _edit_manifest(golden_run(root), _set_path(ROLE_FILE, "/etc/evidence.json"))


def _symlink(target: Path, link: Path) -> None:
    try:
        os.symlink(target, link)
    except (OSError, NotImplementedError) as exc:
        raise OSError(
            f"Cannot make the symlink fixture {link.name!r} here: this platform or account "
            f"cannot create symlinks ({exc})."
        ) from exc


def _symlink_escape(root: Path) -> None:
    media = _artifact_file(golden_run(root), ROLE_FILE)
    outside = root / "outside.png"
    outside.write_bytes(media.read_bytes())
    media.unlink()
    _symlink(outside, media)


def _symlinked_artifact(root: Path) -> None:
    # The link stays inside the run folder and points at byte-identical content, so the hash
    # still matches and the specific error can only come from the symlink rule.
    run = golden_run(root)
    media = _artifact_file(run, ROLE_FILE)
    real = media.with_name("frame-0001-real.png")
    media.rename(real)
    _symlink(Path(real.name), media)


def _run_id_mismatch(root: Path) -> None:
    golden_run(root).rename(root / RUNS_DIR / "0193a8f0-0000-7000-8000-0000000000aa")
    _write_derived_index(root)


def _unlisted_file(root: Path) -> None:
    (golden_run(root) / "trial" / "notes.txt").write_text("x\n", "utf-8")


def _unlisted_symlink(root: Path) -> None:
    run = golden_run(root)
    _symlink(Path("result.json"), run / "evaluators" / "scenario" / "latest.json")


def _write_derived_index(root: Path) -> None:
    (root / INDEX_FILE).write_text(
        json.dumps(derived_index(root), indent=2) + "\n", encoding="utf-8"
    )


def _duplicate_paths(root: Path) -> None:
    def change(manifest: dict[str, Any]) -> None:
        manifest["artifacts"][1]["path"] = manifest["artifacts"][0]["path"]

    _edit_manifest(golden_run(root), change)


def _duplicate_run_ids(root: Path) -> None:
    twin = root / RUNS_DIR / "0193a8f0-0000-7000-8000-0000000000ff"
    shutil.copytree(golden_run(root), twin)
    _write_derived_index(root)


def _schema_violation(root: Path) -> None:
    _edit_manifest(
        golden_run(root), lambda m: m.update(format="livingproof-run-result/0.0.0-unknown")
    )


def _stale_index(root: Path) -> None:
    index = json.loads((root / INDEX_FILE).read_text(encoding="utf-8"))
    index["runs"][0]["verdict"] = "FAIL"
    (root / INDEX_FILE).write_text(json.dumps(index, indent=2) + "\n", encoding="utf-8")


def _observation_without_trial(root: Path) -> None:
    def change(manifest: dict[str, Any]) -> None:
        (entry,) = [a for a in manifest["artifacts"] if a["role"] == ROLE_OBSERVATION]
        entry.pop("trial", None)

    _edit_manifest(golden_run(root), change)


def _observation_trial_mismatch(root: Path) -> None:
    def change(manifest: dict[str, Any]) -> None:
        (entry,) = [a for a in manifest["artifacts"] if a["role"] == ROLE_OBSERVATION]
        entry["trial"] = "other-trial"

    _edit_manifest(golden_run(root), change)


_MUTATIONS: dict[str, Callable[[Path], None]] = {
    "tampered-hash": _tampered_hash,
    "missing-file": _missing_file,
    "dot-dot-path": _dot_dot_path,
    "absolute-path": _absolute_path,
    "symlink-escape": _symlink_escape,
    "symlinked-artifact": _symlinked_artifact,
    "unlisted-file": _unlisted_file,
    "unlisted-symlink": _unlisted_symlink,
    "run-id-mismatch": _run_id_mismatch,
    "duplicate-paths": _duplicate_paths,
    "duplicate-run-ids": _duplicate_run_ids,
    "schema-violation": _schema_violation,
    "stale-index": _stale_index,
}

BAD_FIXTURES: dict[str, str] = {
    "tampered-hash": "sha256 mismatch",
    "missing-file": "missing file",
    "dot-dot-path": "must not contain '..'",
    "absolute-path": "must be relative",
    "symlink-escape": "escapes the run folder",
    "symlinked-artifact": "is a symlink at 'trial/frame-0001.png'",
    "unlisted-file": "unlisted file 'trial/notes.txt'",
    "unlisted-symlink": "unlisted file 'evaluators/scenario/latest.json'",
    "run-id-mismatch": "does not match its folder name",
    "duplicate-paths": "duplicate path",
    "duplicate-run-ids": "duplicate run id",
    "schema-violation": "schema: format",
    "stale-index": "index.json does not match",
}
"""Each bad fixture name and the text its conformance problem must contain."""


def make_bad_fixture(name: str, dest: Path) -> Path:
    """Copy the golden results folder to ``dest`` with the one defect ``name`` and return it.

    Fixtures are made at run time because a wheel cannot carry a symlink. The symlink
    fixtures raise :class:`OSError` with a clear message where symlinks cannot be created
    (for example Windows without the symlink privilege).
    """
    try:
        mutate = _MUTATIONS[name]
    except KeyError:
        raise KeyError(f"Unknown bad fixture {name!r}; known: {', '.join(BAD_FIXTURES)}") from None
    root = copy_golden(dest)
    mutate(root)
    return root


def _run_problems(folder: Path) -> list[str]:
    try:
        manifest = read_manifest(folder)
    except (OSError, ValueError) as exc:
        problems = getattr(exc, "problems", None)
        return list(problems) if problems else [str(exc)]
    return verify_manifest(folder, manifest)


def _results_problems(root: Path) -> list[str]:
    problems: list[str] = []
    runs = root / RUNS_DIR
    if runs.is_symlink() or not runs.is_dir():
        problems.append(f"{RUNS_DIR}/ must be a directory")
    index_file = root / INDEX_FILE
    try:
        index_mode = index_file.lstat().st_mode
    except FileNotFoundError:
        index_mode = None
    if index_mode is None or not stat.S_ISREG(index_mode):
        problems.append(f"{INDEX_FILE} must be a regular file")
    if problems:
        return problems

    owners: dict[str, list[str]] = {}
    for entry in sorted(runs.iterdir()):
        label = f"{RUNS_DIR}/{entry.name}"
        if entry.is_symlink() or not entry.is_dir():
            problems.append(f"{label}: must be a run folder, not a file or symlink")
            continue
        if not RUN_ID_PATTERN.fullmatch(entry.name) or ".." in entry.name:
            problems.append(f"{label}: folder name is not a valid run id")
            continue
        run_problems = _run_problems(entry)
        problems.extend(f"{label}: {problem}" for problem in run_problems)
        try:
            run_id = read_manifest(entry).get("id")
        except (OSError, ValueError):
            continue
        if isinstance(run_id, str):
            owners.setdefault(run_id, []).append(label)
            if run_id != entry.name:
                problems.append(f"{label}: run.json id {run_id!r} does not match its folder name")
    for run_id, labels in sorted(owners.items()):
        if len(labels) > 1:
            problems.append(f"duplicate run id {run_id!r} in {', '.join(labels)}")

    try:
        stored = json.loads(index_file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        problems.append(f"{INDEX_FILE} is not valid JSON: {exc}")
        return problems
    schema_problems = index_schema_errors(stored)
    if schema_problems:
        problems.extend(f"{INDEX_FILE}: {problem}" for problem in schema_problems)
        return problems
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", CorruptRunWarning)
        # The schema's integer type also admits 3.0; slice with an int.
        limit = None if stored.get("limit") is None else int(stored["limit"])
        runs, more_available = _derived_runs(root, limit, stacklevel=2)
    stored_more = stored.get("more_available", more_available)
    more_matches = stored_more == more_available or (
        limit is not None and stored_more is True and len(runs) == limit
    )
    if stored["runs"] != runs or stored.get("count", len(runs)) != len(runs) or not more_matches:
        problems.append(
            f"{INDEX_FILE} does not match the index derived from {RUNS_DIR}/; rebuild it"
        )
    return problems


def is_results_folder(folder: Path) -> bool:
    """Return ``True`` for a results folder: no ``run.json``, but ``runs/`` or ``index.json``."""
    folder = Path(folder)
    run_file = folder / RUN_FILE
    if run_file.exists() or run_file.is_symlink():
        return False
    return any(
        (folder / name).exists() or (folder / name).is_symlink() for name in (RUNS_DIR, INDEX_FILE)
    )


def run_ids(results_folder: Path) -> list[str]:
    """Return the run ids of a conforming results folder, in folder order."""
    return sorted(entry.name for entry in (Path(results_folder) / RUNS_DIR).iterdir())


def conformance_problems(folder: Path) -> list[str]:
    """Return every contract problem of ``folder`` (empty when it conforms).

    ``folder`` is either one run folder (it holds ``run.json``) or a results folder (it
    holds ``runs/`` and ``index.json``). A run folder is checked against the shipped schema,
    every SHA-256 and safe relative paths. A results folder checks every run that way, and
    also that each run id matches its folder, no run id repeats, ``index.json`` passes the
    index schema and its runs and count match the index derived from ``runs/``.
    ``more_available`` must match the derived flag, except that a capped index with an
    integer ``limit`` and ``limit`` readable runs may record ``more_available: true``
    without storing an extra unlisted run folder. Every entry under ``runs/`` must be a
    run folder, but other entries at the results folder root are allowed and not checked,
    so tools such as assemble can keep their own files beside ``runs/``.
    """
    folder = Path(folder)
    if not folder.is_dir():
        return [f"{folder} is not a directory"]
    if is_results_folder(folder):
        return _results_problems(folder)
    if (folder / RUN_FILE).exists() or (folder / RUN_FILE).is_symlink():
        return _run_problems(folder)
    return [f"{folder} is neither a run folder ({RUN_FILE}) nor a results folder ({RUNS_DIR}/)"]


def check_conformance(folder: Path) -> Path:
    """Raise :class:`ConformanceError` unless ``folder`` conforms; return ``folder``."""
    problems = conformance_problems(folder)
    if problems:
        raise ConformanceError(Path(folder), problems)
    return Path(folder)


def assert_conforms(folder: Path) -> None:
    """Pytest helper: fail with every problem listed unless ``folder`` conforms."""
    problems = conformance_problems(folder)
    if problems:
        raise AssertionError(
            "\n".join([f"{folder} does not conform to the run.json contract:", *problems])
        )
