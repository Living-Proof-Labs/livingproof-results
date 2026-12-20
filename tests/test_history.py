# SPDX-License-Identifier: Apache-2.0
"""Do not mistake corrupt evidence for an intact, unsupported v3 run."""

import copy
import hashlib
import json

import pytest

from livingproof_results import (
    RunVerificationError,
    VerifiedLegacyRunError,
    copy_golden,
    golden_run,
    verify_history_run,
    verify_run,
)

RUN_ID = "019b0fc0-0000-7000-8000-000000000001"


@pytest.fixture
def legacy(tmp_path):
    folder = tmp_path / RUN_ID
    folder.mkdir()
    evidence = b"legacy v3 evidence\n"
    (folder / "evidence.txt").write_bytes(evidence)
    manifest = {
        "format": "livingproof-run-result/2.0.0",
        "id": RUN_ID,
        "trial": {"name": "legacy-mock"},
        "verdict": "PASS",
        "started_at": "2025-12-16T00:00:00Z",
        "provenance": {},
        "evaluators": [
            {"id": "mock", "version": "1.0", "verdict": "PASS", "artifacts": ["evidence"]}
        ],
        "artifacts": [
            {
                "id": "evidence",
                "role": "file",
                "path": "evidence.txt",
                "sha256": hashlib.sha256(evidence).hexdigest(),
                "media_type": "text/plain",
                "evaluator": "mock",
            }
        ],
    }
    (folder / "run.json").write_text(json.dumps(manifest), encoding="utf-8")
    return folder, manifest


def test_current_history_uses_current_reader(tmp_path):
    assert verify_history_run(golden_run(copy_golden(tmp_path / "golden"))).manifest


def test_history_rejects_conflicting_duplicate_keys_in_current_manifest(tmp_path):
    folder = golden_run(copy_golden(tmp_path / "golden"))
    target = folder / "run.json"
    duplicate = '{"id": "shadowed", ' + target.read_text(encoding="utf-8").lstrip()[1:]
    target.write_text(duplicate, encoding="utf-8")
    assert verify_run(folder).id == folder.name
    with pytest.raises(RunVerificationError, match="repeats JSON key 'id'"):
        verify_history_run(folder)


def test_verified_legacy_is_unsupported_without_changing_evidence(legacy):
    folder, _ = legacy
    before = {path.name: path.read_bytes() for path in folder.iterdir()}

    with pytest.raises(VerifiedLegacyRunError) as caught:
        verify_history_run(folder)
    assert (caught.value.run_id, caught.value.revision) == (RUN_ID, 1)
    with pytest.raises(RunVerificationError) as strict:
        verify_run(folder)
    assert type(strict.value) is RunVerificationError
    assert {path.name: path.read_bytes() for path in folder.iterdir()} == before


@pytest.mark.parametrize(
    "problem",
    [
        "bad-hash",
        "missing",
        "unlisted",
        "duplicate-id",
        "duplicate-path",
        "unknown-reference",
        "unknown-evaluator",
        "duplicate-evaluator",
        "unsafe-path",
        "symlink",
        "hybrid",
        "revision",
        "duplicate-json-key",
    ],
)
def test_invalid_legacy_is_not_an_unsupported_run(legacy, problem):
    folder, manifest = legacy
    artifact = manifest["artifacts"][0]
    evaluator = manifest["evaluators"][0]
    if problem == "bad-hash":
        artifact["sha256"] = "0" * 64
    elif problem == "missing":
        (folder / "evidence.txt").unlink()
    elif problem == "unlisted":
        (folder / "extra.txt").write_text("extra", encoding="utf-8")
    elif problem == "duplicate-id":
        manifest["artifacts"].append({**artifact, "path": "second.txt"})
        (folder / "second.txt").write_bytes((folder / "evidence.txt").read_bytes())
    elif problem == "duplicate-path":
        manifest["artifacts"].append({**artifact, "id": "another-evidence-id"})
    elif problem == "unknown-reference":
        evaluator["artifacts"] = ["missing-id"]
    elif problem == "unknown-evaluator":
        artifact["evaluator"] = "missing-evaluator"
    elif problem == "duplicate-evaluator":
        manifest["evaluators"].append(copy.deepcopy(evaluator))
    elif problem == "unsafe-path":
        artifact["path"] = "../evidence.txt"
    elif problem == "symlink":
        (folder / "evidence.txt").rename(folder.parent / "evidence.txt")
        (folder / "evidence.txt").symlink_to(folder.parent / "evidence.txt")
    elif problem == "hybrid":
        artifact["size_bytes"] = (folder / "evidence.txt").stat().st_size
    elif problem == "revision":
        manifest["revision"] = 2
    manifest_text = json.dumps(manifest)
    if problem == "duplicate-json-key":
        manifest_text = '{"id": "duplicate", ' + manifest_text[1:]
    (folder / "run.json").write_text(manifest_text, encoding="utf-8")

    with pytest.raises(RunVerificationError) as caught:
        verify_history_run(folder)
    assert type(caught.value) is RunVerificationError
