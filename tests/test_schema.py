# SPDX-License-Identifier: Apache-2.0
import json
from importlib.resources import files

import pytest
from click.testing import CliRunner
from jsonschema import Draft202012Validator

from conftest import FULL_SIMULATOR, GOLDEN_RUN, LEGACY_GOLDEN_RUN, ROOT
from livingproof_results import (
    RUN_FORMAT,
    copy_golden,
    golden_run,
    load_schema,
    schema_text,
    verify_run,
)
from livingproof_results.cli import results
from livingproof_results.run import schema_errors, verify_manifest


def test_schema_is_a_plain_json_package_resource():
    resource = files("livingproof_results") / "schema" / "run.schema.json"
    assert resource.is_file()
    text = resource.read_text(encoding="utf-8")
    assert text == schema_text()
    schema = json.loads(text)
    Draft202012Validator.check_schema(schema)
    assert schema == load_schema()
    assert schema["properties"]["format"] == {"const": RUN_FORMAT}


def test_golden_fixture_validates_against_shipped_schema():
    manifest = json.loads((GOLDEN_RUN / "run.json").read_text(encoding="utf-8"))
    assert list(Draft202012Validator(load_schema()).iter_errors(manifest)) == []
    assert verify_run(GOLDEN_RUN).id == manifest["id"]


def test_schema_source_lives_inside_the_package():
    assert (ROOT / "src" / "livingproof_results" / "schema" / "run.schema.json").is_file()


def test_schema_rejects_wrong_format_and_verdict():
    manifest = json.loads((GOLDEN_RUN / "run.json").read_text(encoding="utf-8"))
    manifest["format"] = "livingproof-run-result/1.0.0"
    manifest["verdict"] = "MAYBE"
    problems = schema_errors(manifest)
    assert any(p.startswith("schema: format:") for p in problems)
    assert any(p.startswith("schema: verdict:") for p in problems)


def test_schema_allows_extra_trial_fields_and_optional_artifact_scope():
    manifest = json.loads((GOLDEN_RUN / "run.json").read_text(encoding="utf-8"))
    manifest["trial"]["seed"] = 7
    for artifact in manifest["artifacts"]:
        artifact.pop("evaluator", None)
        artifact.pop("trial", None)
    assert schema_errors(manifest) == []


def _observation_index(manifest: dict) -> int:
    indexes = [
        index
        for index, artifact in enumerate(manifest["artifacts"])
        if artifact["role"] == "observation"
    ]
    assert len(indexes) == 1
    return indexes[0]


def test_schema_requires_sha256_on_the_mcap_observation():
    manifest = json.loads((GOLDEN_RUN / "run.json").read_text(encoding="utf-8"))
    index = _observation_index(manifest)
    del manifest["artifacts"][index]["sha256"]
    problems = schema_errors(manifest)
    assert any(f"artifacts/{index}" in problem and "sha256" in problem for problem in problems), (
        problems
    )


@pytest.mark.parametrize("escaped", ["../outside.mcap", "/abs/outside.mcap"])
def test_schema_rejects_observation_path_that_escapes(tmp_path, escaped):
    root = copy_golden(tmp_path / "golden")
    run_dir = golden_run(root)
    manifest = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    index = _observation_index(manifest)
    manifest["artifacts"][index]["path"] = escaped
    problems = schema_errors(manifest)
    assert any(problem.startswith(f"schema: artifacts/{index}/path:") for problem in problems), (
        problems
    )
    reported = verify_manifest(run_dir, manifest)
    assert any(f"artifacts/{index}: unsafe path" in problem for problem in reported), reported


def test_schema_accepts_run_without_provenance_robot(tmp_path):
    from livingproof_results import assert_conforms

    root = copy_golden(tmp_path / "golden")
    run_dir = golden_run(root)
    manifest = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    manifest["provenance"].pop("robot", None)
    (run_dir / "run.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    assert schema_errors(manifest) == []
    assert verify_run(run_dir).id == manifest["id"]
    assert_conforms(root)


@pytest.mark.parametrize(
    "robot",
    [
        {"name": "mock"},
        {"name": "unitree-g1", "distribution": "livingproof-unitree-g1"},
    ],
    ids=["name-only", "with-distribution"],
)
def test_schema_accepts_valid_provenance_robot_through_verify_and_conformance(tmp_path, robot):
    from livingproof_results import assert_conforms

    root = copy_golden(tmp_path / "golden")
    run_dir = golden_run(root)
    manifest = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    manifest["provenance"]["robot"] = robot
    (run_dir / "run.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    assert schema_errors(manifest) == []
    assert verify_run(run_dir).id == manifest["id"]
    assert_conforms(root)


@pytest.mark.parametrize(
    "bad_robot",
    [
        123,
        [],
        {},
        {"name": ""},
        {"name": "   "},
        {"name": "Mock"},
        {"name": "mock", "distribution": ""},
        {"name": "mock\n"},
        {"name": 1},
        {"name": "mock", "distribution": 1},
        {"name": "mock_bot"},
        {"name": "1mock"},
        None,
        True,
    ],
    ids=[
        "int",
        "list",
        "missing-name",
        "empty-name",
        "blank-name",
        "uppercase-name",
        "empty-distribution",
        "trailing-newline",
        "non-string-name",
        "non-string-distribution",
        "underscore",
        "leading-digit",
        "null",
        "boolean",
    ],
)
def test_schema_rejects_invalid_provenance_robot(bad_robot):
    manifest = json.loads((GOLDEN_RUN / "run.json").read_text(encoding="utf-8"))
    manifest["provenance"]["robot"] = bad_robot
    problems = schema_errors(manifest)
    assert any(p.startswith("schema: provenance/robot") for p in problems), problems


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("id", "0193a8f0-0000-7000-8000-000000000018"),
        ("started_at", "2026-12-07T06:00:00Z"),
        ("started_at", "2026-12-07T06:00:00.5+00:00"),
    ],
    ids=["id", "started-at-zulu", "started-at-offset"],
)
def test_schema_accepts_id_and_started_at(field, value):
    manifest = json.loads((GOLDEN_RUN / "run.json").read_text(encoding="utf-8"))
    manifest[field] = value
    assert schema_errors(manifest) == []


@pytest.mark.parametrize("field", ["id", "started_at"])
def test_schema_rejects_trailing_newline_on_id_and_started_at(field):
    manifest = json.loads((GOLDEN_RUN / "run.json").read_text(encoding="utf-8"))
    manifest[field] = manifest[field] + "\n"
    problems = schema_errors(manifest)
    assert any(
        problem.startswith(f"schema: {field}:") and "does not match" in problem
        for problem in problems
    ), problems


def test_schema_rejects_sha256_with_trailing_newline():
    manifest = json.loads((GOLDEN_RUN / "run.json").read_text(encoding="utf-8"))
    digest = manifest["artifacts"][0]["sha256"]
    manifest["artifacts"][0]["sha256"] = digest + "\n"
    problems = schema_errors(manifest)
    assert any(
        problem.startswith("schema: artifacts/0/sha256:") and "does not match" in problem
        for problem in problems
    ), problems


@pytest.mark.parametrize(
    "robot",
    [
        {"name": "mock", "distribution": "  "},
        {"name": "mock", "vendor": "acme"},
    ],
    ids=["spaces-only-distribution", "unknown-key"],
)
def test_schema_accepts_spaces_only_distribution_and_unknown_robot_keys(tmp_path, robot):
    from livingproof_results import assert_conforms

    root = copy_golden(tmp_path / "golden")
    run_dir = golden_run(root)
    manifest = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    manifest["provenance"]["robot"] = robot
    (run_dir / "run.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    assert schema_errors(manifest) == []
    assert verify_run(run_dir).manifest["provenance"]["robot"] == robot
    assert_conforms(root)


def test_schema_marks_legacy_robot_string_deprecated_and_keeps_the_object():
    robot = load_schema()["properties"]["provenance"]["properties"]["robot"]
    branches = robot["oneOf"]
    assert [branch["type"] for branch in branches] == ["object", "string"]
    object_branch, string_branch = branches
    assert object_branch["required"] == ["name"]
    assert object_branch["properties"]["name"]["pattern"] == "^[a-z][a-z0-9-]*$(?!\\n)"
    assert "deprecated" in string_branch["description"].lower()
    assert string_branch["deprecated"] is True
    assert "deprecated" in robot["description"].lower()


def test_legacy_string_robot_validates_through_verify_and_conformance(tmp_path):
    from livingproof_results import assert_conforms

    root = copy_golden(tmp_path / "golden")
    run_dir = golden_run(root)
    manifest = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    manifest["provenance"]["robot"] = "fixture-bot"
    (run_dir / "run.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    assert manifest["format"] == RUN_FORMAT
    assert list(Draft202012Validator(load_schema()).iter_errors(manifest)) == []
    assert schema_errors(manifest) == []
    assert verify_run(run_dir).manifest["provenance"]["robot"] == "fixture-bot"
    assert_conforms(root)
    assert_conforms(run_dir)


def test_legacy_golden_run_validates_on_every_path():
    """The v2.4.0 golden run, copied as a fixture, still conforms with a string robot."""
    from livingproof_results import assert_conforms

    manifest = json.loads((LEGACY_GOLDEN_RUN / "run.json").read_text(encoding="utf-8"))
    assert manifest["format"] == RUN_FORMAT
    assert manifest["provenance"]["robot"] == "fixture-bot"
    assert list(Draft202012Validator(load_schema()).iter_errors(manifest)) == []
    assert schema_errors(manifest) == []
    assert verify_run(LEGACY_GOLDEN_RUN).id == manifest["id"]
    assert_conforms(LEGACY_GOLDEN_RUN)
    result = CliRunner().invoke(results, ["verify", str(LEGACY_GOLDEN_RUN)], catch_exceptions=False)
    assert result.exit_code == 0, result.output
    assert result.output.splitlines() == [manifest["id"]]


# provenance.simulator (results#45)

ROBOT_NAME_PATTERN = "^[a-z][a-z0-9-]*$(?!\\n)"


def _golden_with_provenance(tmp_path, **provenance):
    """Copy the golden folder and set provenance keys on its run (the shipped copy is untouched)."""
    root = copy_golden(tmp_path / "golden")
    run_dir = golden_run(root)
    manifest = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    manifest["provenance"].update(provenance)
    (run_dir / "run.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return root, run_dir, manifest


@pytest.mark.parametrize(
    "simulator",
    [FULL_SIMULATOR, {"name": "mock"}],
    ids=["full", "name-only"],
)
def test_schema_accepts_provenance_simulator_on_every_path(tmp_path, simulator):
    from livingproof_results import assert_conforms

    root, run_dir, manifest = _golden_with_provenance(tmp_path, simulator=simulator)
    assert list(Draft202012Validator(load_schema()).iter_errors(manifest)) == []
    assert schema_errors(manifest) == []
    assert verify_run(run_dir).manifest["provenance"]["simulator"] == simulator
    assert_conforms(root)
    assert_conforms(run_dir)
    result = CliRunner().invoke(results, ["verify", str(run_dir)], catch_exceptions=False)
    assert result.exit_code == 0, result.output


def test_schema_accepts_simulator_without_robot(tmp_path):
    from livingproof_results import assert_conforms

    root, run_dir, manifest = _golden_with_provenance(tmp_path, simulator=FULL_SIMULATOR)
    manifest["provenance"].pop("robot", None)
    (run_dir / "run.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    assert schema_errors(manifest) == []
    assert_conforms(root)


def test_schema_accepts_run_without_provenance_simulator():
    for fixture in (GOLDEN_RUN, LEGACY_GOLDEN_RUN):
        manifest = json.loads((fixture / "run.json").read_text(encoding="utf-8"))
        assert "simulator" not in manifest["provenance"], fixture
        assert schema_errors(manifest) == [], fixture
        assert verify_run(fixture).id == manifest["id"]
        result = CliRunner().invoke(results, ["verify", str(fixture)], catch_exceptions=False)
        assert result.exit_code == 0, result.output


@pytest.mark.parametrize(
    "bad_simulator",
    [
        "mock",
        {},
        {"distribution": "livingproof-sim", "version": "1.2.0"},
        {"name": ""},
        {"name": "Mock"},
        {"name": "mock_sim"},
        {"name": "1mock"},
        {"name": " mock"},
        {"name": 1},
        {"name": "mock", "version": ""},
        {"name": "mock", "version": 1},
        {"name": "mock", "distribution": ""},
        {"name": "mock", "distribution": 1},
        {"name": "mock", "entry_point": ""},
        {"name": "mock", "entry_point": 1},
        {"name": "mock", "entry_point": ["livingproof_sim.contract:FakeSimulator"]},
        123,
        [],
        None,
        True,
    ],
    ids=[
        "string-instead-of-object",
        "missing-name",
        "missing-name-with-other-fields",
        "empty-name",
        "uppercase-name",
        "underscore-name",
        "leading-digit-name",
        "leading-space-name",
        "non-string-name",
        "empty-version",
        "non-string-version",
        "empty-distribution",
        "non-string-distribution",
        "empty-entry-point",
        "non-string-entry-point",
        "list-entry-point",
        "int",
        "list",
        "null",
        "boolean",
    ],
)
def test_schema_rejects_invalid_provenance_simulator(tmp_path, bad_simulator):
    manifest = json.loads((GOLDEN_RUN / "run.json").read_text(encoding="utf-8"))
    manifest["provenance"]["simulator"] = bad_simulator
    problems = schema_errors(manifest)
    assert any(p.startswith("schema: provenance/simulator") for p in problems), problems
    _, run_dir, _ = _golden_with_provenance(tmp_path, simulator=bad_simulator)
    result = CliRunner().invoke(results, ["verify", str(run_dir)], catch_exceptions=False)
    assert result.exit_code != 0, result.output
    assert "provenance/simulator" in result.output, result.output


def test_schema_rejects_simulator_name_with_trailing_newline():
    manifest = json.loads((GOLDEN_RUN / "run.json").read_text(encoding="utf-8"))
    manifest["provenance"]["simulator"] = {"name": "mock\n"}
    problems = schema_errors(manifest)
    assert any(
        p.startswith("schema: provenance/simulator/name:") and "does not match" in p
        for p in problems
    ), problems


def test_schema_simulator_name_uses_the_robot_name_pattern():
    provenance = load_schema()["properties"]["provenance"]["properties"]
    simulator = provenance["simulator"]
    assert simulator["type"] == "object"
    assert simulator["required"] == ["name"]
    assert set(simulator["properties"]) == {"name", "distribution", "version", "entry_point"}
    assert simulator["properties"]["name"]["pattern"] == ROBOT_NAME_PATTERN
    assert provenance["robot"]["oneOf"][0]["properties"]["name"]["pattern"] == ROBOT_NAME_PATTERN
    for field in ("distribution", "version", "entry_point"):
        assert simulator["properties"][field] == {
            "description": simulator["properties"][field]["description"],
            "type": "string",
            "minLength": 1,
        }
    assert "simulator" not in load_schema()["properties"]["provenance"].get("required", [])


def test_schema_keeps_unknown_simulator_keys_like_robot(tmp_path):
    """The simulator object is open, like the robot object: unknown keys are kept."""
    simulator = {"name": "mock", "x-vendor": "acme"}
    _, run_dir, manifest = _golden_with_provenance(tmp_path, simulator=simulator)
    assert schema_errors(manifest) == []
    assert verify_run(run_dir).manifest["provenance"]["simulator"] == simulator
