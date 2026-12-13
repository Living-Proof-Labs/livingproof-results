# SPDX-License-Identifier: Apache-2.0
"""Top-level scenario and world: what the run was graded against (verifier#89)."""

import json
import shutil

import pytest
from jsonschema import Draft202012Validator

from conftest import GOLDEN_RUN
from livingproof_results import RunVerificationError, RunWriter, load_schema, verify_run
from livingproof_results.run import schema_errors

SCENARIO = {"id": "walk-hallway", "version": "0.2.0", "sha256": "0123456789abcdef" * 4}
WORLD = {"id": "hallway-open", "version": "0.2.0", "sha256": "fedcba9876543210" * 4}


def _golden() -> dict:
    return json.loads((GOLDEN_RUN / "run.json").read_text(encoding="utf-8"))


def _with(**fields) -> dict:
    manifest = _golden()
    manifest.update(fields)
    return manifest


def _violations(manifest: dict) -> list[tuple[str, tuple]]:
    validator = Draft202012Validator(load_schema())
    return [
        (error.validator, tuple(error.absolute_path)) for error in validator.iter_errors(manifest)
    ]


def _write_run(tmp_path, manifest: dict):
    run_dir = tmp_path / GOLDEN_RUN.name
    shutil.copytree(GOLDEN_RUN, run_dir)
    (run_dir / "run.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return run_dir


def test_a_run_with_scenario_and_world_validates(tmp_path):
    manifest = _with(scenario=SCENARIO, world=WORLD)
    assert _violations(manifest) == []
    assert schema_errors(manifest) == []
    run = verify_run(_write_run(tmp_path, manifest))
    assert run.manifest["scenario"] == SCENARIO
    assert run.manifest["world"] == WORLD


def test_a_run_without_scenario_and_world_still_validates(tmp_path):
    manifest = _golden()
    assert "scenario" not in manifest and "world" not in manifest
    assert _violations(manifest) == []
    verify_run(_write_run(tmp_path, manifest))


@pytest.mark.parametrize("key", ["scenario", "world"])
def test_an_extra_key_inside_either_is_refused(tmp_path, key):
    value = {**(SCENARIO if key == "scenario" else WORLD), "path": "trials/x/world.json"}
    manifest = _with(**{"scenario": SCENARIO, "world": WORLD, key: value})
    assert _violations(manifest) == [("additionalProperties", (key,))]
    with pytest.raises(RunVerificationError):
        verify_run(_write_run(tmp_path, manifest))


@pytest.mark.parametrize("key", ["scenario", "world"])
@pytest.mark.parametrize(
    "sha256",
    ["0123456789ABCDEF" * 4, "0" * 63, "0" * 65, "sha256:" + "0" * 64, "0" * 64 + "\n", ""],
    ids=["uppercase", "short", "long", "prefixed", "trailing-newline", "empty"],
)
def test_a_bad_sha256_is_refused(key, sha256):
    value = {**(SCENARIO if key == "scenario" else WORLD), "sha256": sha256}
    manifest = _with(**{"scenario": SCENARIO, "world": WORLD, key: value})
    assert _violations(manifest) == [("pattern", (key, "sha256"))]


@pytest.mark.parametrize("key", ["scenario", "world"])
@pytest.mark.parametrize("missing", ["id", "version", "sha256"])
def test_each_of_id_version_and_sha256_is_required(key, missing):
    value = {k: v for k, v in (SCENARIO if key == "scenario" else WORLD).items() if k != missing}
    manifest = _with(**{"scenario": SCENARIO, "world": WORLD, key: value})
    assert _violations(manifest) == [("required", (key,))]


def test_the_writer_records_scenario_and_world_only_when_given(tmp_path):
    with_both = RunWriter(tmp_path / "both").finish(
        trial="walk-hallway",
        verdict="PASS",
        started_at="2026-12-07T06:00:00Z",
        scenario=SCENARIO,
        world=WORLD,
    )
    written = json.loads(with_both.read_text(encoding="utf-8"))
    assert (written["scenario"], written["world"]) == (SCENARIO, WORLD)
    without = RunWriter(tmp_path / "none").finish(
        trial="walk-hallway", verdict="PASS", started_at="2026-12-07T06:00:00Z"
    )
    assert {"scenario", "world"}.isdisjoint(json.loads(without.read_text(encoding="utf-8")))


def test_the_writer_refuses_a_world_with_an_extra_key(tmp_path):
    with pytest.raises(RunVerificationError):
        RunWriter(tmp_path / "bad").finish(
            trial="walk-hallway",
            verdict="PASS",
            started_at="2026-12-07T06:00:00Z",
            world={**WORLD, "path": "world.json"},
        )
