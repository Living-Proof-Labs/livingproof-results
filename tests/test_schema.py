# SPDX-License-Identifier: Apache-2.0
import json
from importlib.resources import files

import pytest
from jsonschema import Draft202012Validator

from conftest import GOLDEN_RUN, ROOT
from livingproof_results import (
    RUN_FORMAT,
    copy_golden,
    golden_run,
    load_schema,
    schema_text,
    verify_run,
)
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
