# SPDX-License-Identifier: Apache-2.0
"""run.json is closed: unknown keys and unknown roles are refused (results#56)."""

import copy
import json

import pytest
from jsonschema import Draft202012Validator

from conftest import GOLDEN_RUN
from livingproof_results import (
    ROLES,
    RunVerificationError,
    RunWriter,
    load_schema,
)
from livingproof_results.run import schema_errors


def _golden() -> dict:
    return json.loads((GOLDEN_RUN / "run.json").read_text(encoding="utf-8"))


def _violations(manifest: dict) -> list[tuple[str, tuple]]:
    """Return (schema keyword, path to the offending object) for every violation."""
    validator = Draft202012Validator(load_schema())
    return [
        (error.validator, tuple(error.absolute_path)) for error in validator.iter_errors(manifest)
    ]


def _add_key(path: tuple):
    def change(manifest: dict) -> None:
        node = manifest
        for part in path:
            node = node[part]
        node["bogus"] = 1

    return change


def _object_robot(manifest: dict) -> None:
    manifest["provenance"]["robot"] = {"name": "fixture-bot"}


def _with_simulator(manifest: dict) -> None:
    manifest["provenance"]["simulator"] = {"name": "mock"}


def _with_installed_packages(manifest: dict) -> None:
    manifest["provenance"]["installed_packages"] = [
        {
            "name": "livingproof-verifier",
            "version": "20.8.1",
            "wheel": "livingproof_verifier-20.8.1-py3-none-any.whl",
            "sha256": "0" * 64,
        }
    ]


def _with_packages(manifest: dict) -> None:
    manifest["provenance"]["packages"] = [
        {"distribution": "livingproof-robot", "version": "4.0.15", "source": "image"}
    ]


# (prepare, path of the object that gets the unknown key, keyword and path expected)
CLOSED_OBJECTS = {
    "root": (None, (), ("additionalProperties", ())),
    "trial": (None, ("trial",), ("additionalProperties", ("trial",))),
    "provenance": (None, ("provenance",), ("additionalProperties", ("provenance",))),
    "robot": (_object_robot, ("provenance", "robot"), ("oneOf", ("provenance", "robot"))),
    "simulator": (
        _with_simulator,
        ("provenance", "simulator"),
        ("additionalProperties", ("provenance", "simulator")),
    ),
    "installed_package": (
        _with_installed_packages,
        ("provenance", "installed_packages", 0),
        ("additionalProperties", ("provenance", "installed_packages", 0)),
    ),
    "package": (
        _with_packages,
        ("provenance", "packages", 0),
        ("additionalProperties", ("provenance", "packages", 0)),
    ),
    "evaluator": (None, ("evaluators", 0), ("additionalProperties", ("evaluators", 0))),
    "artifact": (None, ("artifacts", 0), ("additionalProperties", ("artifacts", 0))),
}


@pytest.mark.parametrize("level", CLOSED_OBJECTS)
def test_schema_rejects_an_unknown_key_at_every_level(level):
    prepare, path, expected = CLOSED_OBJECTS[level]
    manifest = _golden()
    if prepare is not None:
        prepare(manifest)
    assert _violations(manifest) == []
    _add_key(path)(manifest)
    assert _violations(manifest) == [expected]


def test_schema_accepts_the_extensions_slot_with_any_object():
    manifest = _golden()
    manifest["extensions"] = {"experiment": {"seed": 7, "tags": ["a"]}}
    assert schema_errors(manifest) == []
    manifest["extensions"] = "not-an-object"
    assert _violations(manifest) == [("type", ("extensions",))]


def test_schema_rejects_an_unknown_unprefixed_role_and_names_the_artifact():
    manifest = _golden()
    manifest["artifacts"][1]["role"] = "screencast"
    assert _violations(manifest) == [("anyOf", ("artifacts", 1, "role"))]


@pytest.mark.parametrize("role", ["image", "log", "trial"])
def test_schema_rejects_roles_that_are_not_named(role):
    manifest = _golden()
    manifest["artifacts"][1]["role"] = role
    assert _violations(manifest) == [("anyOf", ("artifacts", 1, "role"))]


@pytest.mark.parametrize("role", ["x-", "X-vendor", "x_vendor", "xvendor", "x-Vendor", ""])
def test_schema_rejects_malformed_extension_roles(role):
    manifest = _golden()
    manifest["artifacts"][1]["role"] = role
    assert _violations(manifest) == [("anyOf", ("artifacts", 1, "role"))]


@pytest.mark.parametrize("role", [*ROLES, "x-vendor-thermal", "x-screencast"])
def test_schema_accepts_every_named_role_and_x_prefixed_roles(role):
    manifest = _golden()
    manifest["artifacts"][1]["role"] = role
    assert schema_errors(manifest) == []


def test_schema_role_enum_is_the_role_constants():
    (named, _prefixed) = load_schema()["$defs"]["role"]["anyOf"]
    assert named["enum"] == list(ROLES)


def test_writer_refuses_an_unknown_role_before_copying(tmp_path):
    source = tmp_path / "clip.webm"
    source.write_bytes(b"video")
    folder = tmp_path / "run"
    writer = RunWriter(folder)
    with pytest.raises(ValueError):
        writer.add_file(source, "screencast", title="Screencast", description="Video.")
    with pytest.raises(ValueError):
        writer.target_path("clip.webm", "screencast")
    assert list(folder.iterdir()) == []
    assert writer.artifacts == []
    assert (
        writer.add_file(source, "x-screencast", title="Screencast", description="Video.").role
        == "x-screencast"
    )


def test_writer_refuses_a_manifest_with_an_unknown_key(tmp_path):
    folder = tmp_path / "run"
    writer = RunWriter(folder)
    with pytest.raises(RunVerificationError) as raised:
        writer.finish(
            trial={"name": "t", "seed": 7},
            verdict="PASS",
            started_at="2026-12-07T06:00:00Z",
        )
    assert [p.startswith("schema: trial:") for p in raised.value.problems] == [True]
    assert not (folder / "run.json").exists()


def test_writer_accepts_the_provenance_the_verifier_records(tmp_path):
    """The keys livingproof-verifier writes today, with null commit and ci_run_url."""
    provenance = {
        "verifier_version": "5.0.0",
        "config_ref": "config.yaml",
        "config_sha256": "0" * 64,
        "commit": None,
        "completed_at": "2026-12-07T06:00:01Z",
        "ci_run_url": None,
        "robot": {"name": "fixture-bot"},
        "simulator": {
            "name": "mock",
            "distribution": "livingproof-sim",
            "version": "4.0.0",
            "entry_point": "livingproof_sim.contract:FakeSimulator",
        },
    }
    folder = tmp_path / "run"
    RunWriter(folder).finish(
        trial="t",
        verdict="PASS",
        started_at="2026-12-07T06:00:00Z",
        provenance=copy.deepcopy(provenance),
    )
    assert json.loads((folder / "run.json").read_text(encoding="utf-8"))["provenance"] == provenance
