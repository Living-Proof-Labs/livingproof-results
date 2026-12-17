# SPDX-License-Identifier: Apache-2.0
"""provenance.packages and the robot version and entry point (verifier#143)."""

import json
import shutil

import pytest
from jsonschema import Draft202012Validator

from conftest import GOLDEN_RUN
from livingproof_results import assert_conforms, load_schema, verify_run
from livingproof_results.run import schema_errors

PACKAGES = [
    {"distribution": "livingproof-robot", "version": "4.0.15", "source": "image"},
    {"distribution": "livingproof-unitree-go1", "version": "4.0.18", "source": "installed"},
]
ROBOT = {
    "name": "go1",
    "distribution": "livingproof-unitree-go1",
    "version": "4.0.18",
    "entry_point": "livingproof_unitree_go1:Go1",
}


def _golden() -> dict:
    return json.loads((GOLDEN_RUN / "run.json").read_text(encoding="utf-8"))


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


def test_run_without_the_new_keys_still_validates(tmp_path):
    manifest = _golden()
    manifest["provenance"]["robot"] = {"name": "go1", "distribution": "livingproof-unitree-go1"}
    assert "packages" not in manifest["provenance"]
    assert _violations(manifest) == []
    assert schema_errors(manifest) == []
    assert_conforms(_write_run(tmp_path, manifest))


def test_golden_run_stays_valid_without_the_new_keys():
    manifest = _golden()
    assert "packages" not in manifest["provenance"]
    assert _violations(manifest) == []


def test_new_keys_validate_on_every_path(tmp_path):
    manifest = _golden()
    manifest["provenance"]["robot"] = ROBOT
    manifest["provenance"]["packages"] = PACKAGES
    assert _violations(manifest) == []
    assert schema_errors(manifest) == []
    run_dir = _write_run(tmp_path, manifest)
    read = verify_run(run_dir).manifest["provenance"]
    assert read["robot"] == ROBOT
    assert read["packages"] == PACKAGES
    assert_conforms(run_dir)


@pytest.mark.parametrize("source", ["image", "installed"])
def test_both_sources_are_accepted(source):
    manifest = _golden()
    manifest["provenance"]["packages"] = [{**PACKAGES[0], "source": source}]
    assert _violations(manifest) == []


# (provenance key, bad value, schema keyword, path of the offending value)
INVALID = {
    "bad-source": (
        "packages",
        [{**PACKAGES[0], "source": "pip"}],
        "enum",
        ("provenance", "packages", 0, "source"),
    ),
    "null-source": (
        "packages",
        [{**PACKAGES[0], "source": None}],
        "enum",
        ("provenance", "packages", 0, "source"),
    ),
    "missing-source": (
        "packages",
        [{"distribution": "livingproof-robot", "version": "4.0.15"}],
        "required",
        ("provenance", "packages", 0),
    ),
    "missing-version": (
        "packages",
        [{"distribution": "livingproof-robot", "source": "image"}],
        "required",
        ("provenance", "packages", 0),
    ),
    "empty-distribution": (
        "packages",
        [{**PACKAGES[0], "distribution": ""}],
        "minLength",
        ("provenance", "packages", 0, "distribution"),
    ),
    "unknown-key": (
        "packages",
        [{**PACKAGES[0], "wheel": "x.whl"}],
        "additionalProperties",
        ("provenance", "packages", 0),
    ),
    "empty-list": ("packages", [], "minItems", ("provenance", "packages")),
    "not-a-list": ("packages", {}, "type", ("provenance", "packages")),
}


@pytest.mark.parametrize("case", INVALID)
def test_invalid_packages_are_rejected_with_the_keyword_and_path(case, tmp_path):
    key, value, keyword, path = INVALID[case]
    manifest = _golden()
    manifest["provenance"][key] = value
    assert _violations(manifest) == [(keyword, path)]
    assert schema_errors(manifest) != []


@pytest.mark.parametrize("field", ["version", "entry_point"])
@pytest.mark.parametrize("value", ["", None, 4])
def test_invalid_robot_version_and_entry_point_are_rejected(field, value):
    manifest = _golden()
    manifest["provenance"]["robot"] = {"name": "go1", field: value}
    assert _violations(manifest) != []
    assert schema_errors(manifest) != []
