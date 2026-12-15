# SPDX-License-Identifier: Apache-2.0
import hashlib
import json
from itertools import permutations

import pytest

from conftest import GOLDEN_RUN
from livingproof_results import (
    RunSnapshot,
    SnapshotConflictError,
    select_latest_snapshot,
    verify_run,
)

RUN_ID = "01a26a00-0000-7000-8000-000000000007"
OTHER_RUN_ID = "01a26a00-0000-7000-8000-000000000008"
DIGEST_A = "a" * 64
DIGEST_B = "b" * 64


def test_open_verified_legacy_manifest_as_revision_one_without_rewriting():
    path = GOLDEN_RUN / "run.json"
    original = path.read_bytes()
    verify_run(GOLDEN_RUN)
    manifest = json.loads(original)
    assert "revision" not in manifest

    snapshot = RunSnapshot.from_manifest(
        manifest, manifest_sha256=hashlib.sha256(original).hexdigest()
    )

    assert snapshot == RunSnapshot(run_id=manifest["id"], manifest_sha256=snapshot.manifest_sha256)
    assert snapshot.revision == 1
    assert "revision" not in manifest
    assert path.read_bytes() == original


def test_select_highest_revision_regardless_of_input_order_or_other_run():
    first = RunSnapshot(RUN_ID, DIGEST_A)
    second = RunSnapshot.from_manifest({"id": RUN_ID, "revision": 2}, manifest_sha256=DIGEST_B)
    unrelated = RunSnapshot(OTHER_RUN_ID, DIGEST_B, revision=99)

    for candidates in permutations((first, second, unrelated)):
        assert select_latest_snapshot(RUN_ID, iter(candidates)) == second


def test_identical_manifests_at_the_same_revision_collapse():
    original = RunSnapshot(RUN_ID, DIGEST_A)
    duplicate = RunSnapshot(RUN_ID, DIGEST_A)
    assert select_latest_snapshot(RUN_ID, (original, duplicate)) == original


@pytest.mark.parametrize("revision", [1, 2])
def test_conflicts_fail_even_when_they_are_not_at_the_latest_revision(revision):
    first = RunSnapshot(RUN_ID, DIGEST_A, revision=revision)
    conflict = RunSnapshot(RUN_ID, DIGEST_B, revision=revision)
    newest = RunSnapshot(RUN_ID, DIGEST_B, revision=2)
    for candidates in permutations((first, conflict, newest)):
        with pytest.raises(SnapshotConflictError, match=f"revision {revision}"):
            select_latest_snapshot(RUN_ID, iter(candidates))


@pytest.mark.parametrize("candidates", [(), (RunSnapshot(OTHER_RUN_ID, DIGEST_A),)])
def test_no_candidate_for_run_is_an_explicit_lookup_failure(candidates):
    with pytest.raises(LookupError, match=RUN_ID):
        select_latest_snapshot(RUN_ID, candidates)


def test_source_failure_cannot_fall_back_to_an_already_seen_revision():
    def incomplete():
        yield RunSnapshot(RUN_ID, DIGEST_A)
        raise OSError("next page unavailable")

    with pytest.raises(OSError, match="next page unavailable"):
        select_latest_snapshot(RUN_ID, incomplete())


@pytest.mark.parametrize("revision", [0, -1, False, True, 1.0, "2", None])
def test_rejects_invalid_explicit_revision_instead_of_treating_it_as_legacy(revision):
    with pytest.raises(ValueError, match="positive integer revision"):
        RunSnapshot.from_manifest({"id": RUN_ID, "revision": revision}, manifest_sha256=DIGEST_A)


@pytest.mark.parametrize(
    "run_id", ["", "../run", RUN_ID.upper(), "01a26a00-0000-4000-8000-000000000007"]
)
def test_rejects_invalid_run_identity(run_id):
    with pytest.raises(ValueError, match="UUIDv7"):
        RunSnapshot(run_id, DIGEST_A)


@pytest.mark.parametrize("digest", ["", "A" * 64, "g" * 64, "a" * 63])
def test_rejects_an_invalid_manifest_digest(digest):
    with pytest.raises(ValueError, match="SHA-256"):
        RunSnapshot(RUN_ID, digest)


def test_verify_explicit_snapshot_revision(tmp_path):
    from shutil import copytree

    folder = tmp_path / "run"
    copytree(GOLDEN_RUN, folder)
    path = folder / "run.json"
    manifest = json.loads(path.read_bytes())
    manifest["revision"] = 2
    path.write_text(json.dumps(manifest), encoding="utf-8")

    verified = verify_run(folder)
    assert verified.manifest["revision"] == 2
    snapshot = RunSnapshot.from_manifest(
        verified.manifest, manifest_sha256=hashlib.sha256(path.read_bytes()).hexdigest()
    )
    assert snapshot.revision == 2


@pytest.mark.parametrize("revision", [0, -1, False, True, 1.0, 1.5, "2", None])
def test_schema_rejects_invalid_explicit_snapshot_revision(revision):
    from livingproof_results.run import schema_errors

    manifest = json.loads((GOLDEN_RUN / "run.json").read_bytes())
    manifest["revision"] = revision
    assert any(problem.startswith("schema: revision:") for problem in schema_errors(manifest))
