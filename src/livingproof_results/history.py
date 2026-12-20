# SPDX-License-Identifier: Apache-2.0
"""Read-only recognition of the released Results v3 contract for History discovery."""

import json
from functools import cache
from importlib.resources import files
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from livingproof_results.run import (
    FORMAT_CHECKER,
    Run,
    RunVerificationError,
    _listed_files,
    _read_manifest,
    resolve_in_folder,
    sha256_file,
    verify_run,
)


class VerifiedLegacyRunError(RunVerificationError):
    """The archived run passes the Results v3 contract but is not indexable today."""

    def __init__(self, folder: Path, run_id: str) -> None:
        self.run_id = run_id
        # The v3 contract has no revision field; every snapshot is its original revision.
        self.revision = 1
        super().__init__(
            folder, [f"Verified Results v3 run {run_id} is unsupported in current History."]
        )


@cache
def _legacy_validator() -> Draft202012Validator:
    # This closed schema is the unmodified v3.0.0 release schema, not the shared format label.
    schema = files("livingproof_results").joinpath("_legacy", "run-v3.schema.json")
    return Draft202012Validator(
        json.loads(schema.read_text("utf-8")), format_checker=FORMAT_CHECKER
    )


def _verify_legacy_inventory(folder: Path, manifest: dict[str, Any]) -> None:
    # Only called after the closed legacy schema has accepted every field.
    paths: set[str] = set()
    artifact_ids: set[str] = set()
    evaluator_ids = [evaluator["id"] for evaluator in manifest["evaluators"]]
    problems: list[str] = []

    if len(evaluator_ids) != len(set(evaluator_ids)):
        problems.append("duplicate evaluator id")
    for artifact in manifest["artifacts"]:
        artifact_id, relative = artifact["id"], artifact["path"]
        if artifact_id in artifact_ids:
            problems.append(f"duplicate artifact id {artifact_id!r}")
        artifact_ids.add(artifact_id)
        if relative in paths:
            problems.append(f"duplicate artifact path {relative!r}")
        paths.add(relative)
        if "evaluator" in artifact and artifact["evaluator"] not in evaluator_ids:
            problems.append(f"unknown evaluator {artifact['evaluator']!r} for {relative!r}")
        try:
            target = resolve_in_folder(folder, relative)
            if not target.is_file():
                problems.append(f"missing file {relative!r}")
                continue
            if sha256_file(target, follow_symlinks=False) != artifact["sha256"]:
                problems.append(f"sha256 mismatch for {relative!r}")
        except (OSError, ValueError) as exc:
            problems.append(f"invalid file {relative!r}: {exc}")
    for evaluator in manifest["evaluators"]:
        refs = evaluator["artifacts"]
        if len(refs) != len(set(refs)):
            problems.append(f"duplicate artifact reference from evaluator {evaluator['id']!r}")
        for unknown in set(refs) - artifact_ids:
            problems.append(f"unknown artifact id {unknown!r} from evaluator {evaluator['id']!r}")
    for extra in sorted(_listed_files(folder) - paths):
        problems.append(f"unlisted file {extra!r} is not in run.json")
    if problems:
        raise RunVerificationError(folder, problems)


def verify_history_run(folder: Path) -> Run:
    """Return a current verified run, or identify a fully verified but unsupported v3 run.

    Only ``VerifiedLegacyRunError`` can be handled as unsupported. All other failures
    must remain errors. This does not convert, rewrite or store any file.
    """
    folder = Path(folder)
    try:
        return verify_run(folder)
    except RunVerificationError as current_error:
        try:
            manifest = _read_manifest(folder, reject_duplicate_keys=True)
        except (OSError, ValueError):
            raise current_error from None
        if not _legacy_validator().is_valid(manifest):
            raise
        _verify_legacy_inventory(folder, manifest)
        raise VerifiedLegacyRunError(folder, manifest["id"]) from None
