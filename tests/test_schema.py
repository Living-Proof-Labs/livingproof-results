# SPDX-License-Identifier: Apache-2.0
import json
import re
import subprocess
from importlib.resources import files

import pytest
from click.testing import CliRunner
from jsonschema import Draft202012Validator

from conftest import FULL_SIMULATOR, GOLDEN_RUN, ROOT
from livingproof_results import (
    RUN_FORMAT,
    RunVerificationError,
    RunWriter,
    assert_conforms,
    conformance_problems,
    copy_golden,
    golden_run,
    load_schema,
    save_run,
    schema_text,
    verify_run,
)
from livingproof_results.cli import results
from livingproof_results.run import FORMAT_CHECKER, RUN_FILE, schema_errors, verify_manifest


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


def test_schema_accepts_none_verdict_with_reasons():
    manifest = json.loads((GOLDEN_RUN / "run.json").read_text(encoding="utf-8"))
    manifest["verdict"] = "NONE"
    manifest["evaluators"][0]["verdict"] = "NONE"
    manifest["evaluators"][0]["reasons"] = ["Informational evaluator; no judgement made."]
    assert schema_errors(manifest) == []


def test_schema_allows_optional_artifact_scope():
    manifest = json.loads((GOLDEN_RUN / "run.json").read_text(encoding="utf-8"))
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


def test_schema_accepts_spaces_only_distribution(tmp_path):
    from livingproof_results import assert_conforms

    robot = {"name": "mock", "distribution": "  "}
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
    assert object_branch["properties"]["name"]["pattern"] == "^[a-z][a-z0-9\\-]*$(?!\\n)"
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


# provenance.simulator (results#45)

ROBOT_NAME_PATTERN = "^[a-z][a-z0-9\\-]*$(?!\\n)"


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
    for fixture in (GOLDEN_RUN,):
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


# Cross-engine pattern parity and date-time format enforcement (results#42)


def _walk_patterns(schema_name: str, node, pointer: str = ""):
    if isinstance(node, dict):
        if "pattern" in node:
            yield schema_name, f"{pointer}/pattern", node["pattern"]
        for key, value in node.items():
            yield from _walk_patterns(schema_name, value, f"{pointer}/{key}")
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from _walk_patterns(schema_name, value, f"{pointer}/{index}")


def _iter_schema_patterns():
    schema_dir = files("livingproof_results") / "schema"
    for resource in sorted(schema_dir.iterdir(), key=lambda item: item.name):
        if not resource.name.endswith(".schema.json"):
            continue
        document = json.loads(resource.read_text(encoding="utf-8"))
        yield from _walk_patterns(resource.name, document)


def _unescaped_end_anchor_positions(pattern: str) -> list[int]:
    """Indices of unescaped '$' anchors outside [...] character classes."""
    positions: list[int] = []
    in_class = False
    index = 0
    while index < len(pattern):
        ch = pattern[index]
        if ch == "\\":
            index += 2
            continue
        if ch == "[" and not in_class:
            in_class = True
            if index + 1 < len(pattern) and pattern[index + 1] == "^":
                index += 2
                continue
        elif ch == "]" and in_class:
            in_class = False
        elif ch == "$" and not in_class:
            positions.append(index)
        index += 1
    return positions


def _char_class_v_mode_issues(pattern: str) -> list[str]:
    """Return unescaped '-' or '/' inside [...] character classes that fail JS /v."""
    issues: list[str] = []
    in_class = False
    class_items: list[tuple[int, str, bool]] = []
    index = 0
    while index < len(pattern):
        ch = pattern[index]
        if ch == "\\":
            if in_class and index + 1 < len(pattern):
                class_items.append((index, pattern[index + 1], True))
            index += 2
            continue
        if ch == "[" and not in_class:
            in_class = True
            class_items = []
            if index + 1 < len(pattern) and pattern[index + 1] == "^":
                index += 2
                continue
        elif ch == "]" and in_class:
            for pos, item in enumerate(class_items):
                offset, char, escaped = item
                if escaped:
                    continue
                if char == "/":
                    issues.append(f"unescaped '/' in character class at index {offset}")
                elif char == "-":
                    prev_ok = (
                        pos > 0
                        and not class_items[pos - 1][2]
                        and class_items[pos - 1][1].isalnum()
                    )
                    next_ok = (
                        pos + 1 < len(class_items)
                        and not class_items[pos + 1][2]
                        and class_items[pos + 1][1].isalnum()
                    )
                    if not (prev_ok and next_ok):
                        issues.append(f"unescaped '-' in character class at index {offset}")
            in_class = False
        elif in_class:
            class_items.append((index, ch, False))
        index += 1
    return issues


def test_every_end_anchored_schema_pattern_uses_newline_lookahead():
    patterns = list(_iter_schema_patterns())
    assert patterns
    for schema_name, pointer, pattern in patterns:
        re.compile(pattern)
        positions = _unescaped_end_anchor_positions(pattern)
        for pos in positions:
            assert pattern[pos:].startswith("$(?!\\n)"), (
                f"{schema_name} {pointer}: end anchor at index {pos} in {pattern!r} "
                "must be '$(?!\\n)' so Python and JS match on trailing newlines"
            )
        if pattern.endswith("$"):
            pytest.fail(
                f"{schema_name} {pointer}: pattern {pattern!r} ends with bare '$' "
                "instead of '$(?!\\n)'"
            )
    media_type = load_schema()["properties"]["artifacts"]["items"]["properties"]["media_type"]
    assert media_type["pattern"].startswith("^")
    assert media_type["pattern"].endswith("$(?!\\n)")


def test_schema_patterns_escape_char_class_hyphens_and_slashes_for_js_v_mode():
    patterns = list(_iter_schema_patterns())
    assert patterns
    for schema_name, pointer, pattern in patterns:
        issues = _char_class_v_mode_issues(pattern)
        assert issues == [], f"{schema_name} {pointer} ({pattern!r}): {issues}"


def test_schema_patterns_compile_under_js_u_and_v_and_match_python(node):
    patterns = list(_iter_schema_patterns())
    name_samples = [
        "walk-hallway",
        "a",
        "walk-hallway\n",
        "Walk",
        "1walk",
        "walk_hallway",
        "",
    ]
    sha256_samples = ["a" * 64, "a" * 64 + "\n", "a" * 63, "A" * 64]
    non_blank_samples = ["Title", "  Title  ", "   ", "\n", ""]
    samples_by_pointer = {
        "/properties/id/pattern": [
            "0193a8f0-0000-7000-8000-000000000018",
            "0193a8f0-0000-7000-8000-000000000018\n",
            "0193a8f0-0000-4000-8000-000000000018",
            "0193A8F0-0000-7000-8000-000000000018",
            "",
        ],
        "/properties/scenario/properties/id/pattern": name_samples,
        "/properties/predecessor_sha256/pattern": sha256_samples,
        "/properties/scenario/properties/sha256/pattern": sha256_samples,
        "/properties/world/properties/id/pattern": name_samples,
        "/properties/world/properties/sha256/pattern": sha256_samples,
        "/properties/started_at/pattern": [
            "2026-12-07T06:00:00Z",
            "2026-12-07T06:00:00.5+00:00",
            "2026-12-07T06:00:00.123456-05:30",
            "2026-12-07T06:00:00Z\n",
            "2026-12-07t06:00:00z",
            "2026-12-07 06:00:00Z",
        ],
        "/properties/provenance/properties/robot/oneOf/0/properties/name/pattern": name_samples,
        "/properties/provenance/properties/simulator/properties/name/pattern": name_samples,
        "/properties/provenance/properties/image/properties/digest/pattern": [
            "sha256:" + "0123456789abcdef" * 4,
            "sha256:" + "0123456789abcdef" * 4 + "\n",
            "sha256:abc",
        ],
        "/properties/provenance/properties/installed_packages/items/properties/name/pattern": (
            non_blank_samples
        ),
        "/properties/provenance/properties/installed_packages/items/properties/version/pattern": (
            non_blank_samples
        ),
        "/properties/provenance/properties/installed_packages/items/properties/wheel/pattern": [
            "livingproof_verifier-20.8.1-py3-none-any.whl",
            "torch-2.15.0+cpu-cp312-cp312-manylinux_2_17_x86_64.whl",
            "foo-1!2.0-py3-none-any.whl",
            "livingproof_verifier-20.8.1-py3-none-any.whl\n",
            "../pkg-1.0-py3-none-any.whl",
            "dir/pkg-1.0-py3-none-any.whl",
            "dir\\pkg-1.0-py3-none-any.whl",
            ".whl",
            "..whl",
            "pkg-1.0.tar.gz",
            "pkg 1.0.whl",
            "",
        ],
        "/properties/provenance/properties/installed_packages/items/properties/sha256/pattern": (
            sha256_samples
        ),
        "/properties/preconditions/items/properties/name/pattern": non_blank_samples,
        "/properties/preconditions/items/properties/detail/pattern": non_blank_samples,
        "/properties/evaluators/items/properties/title/pattern": non_blank_samples,
        "/properties/evaluators/items/properties/description/pattern": non_blank_samples,
        "/properties/artifacts/items/properties/path/pattern": [
            "trial/observations.mcap",
            "a/run.json",
            "run.json",
            "run.json\n",
            "..",
            "..\n",
            "a/..",
            "a/..\n",
            ".",
            ".\n",
            "a.txt\n",
            "/abs.txt",
            "a/",
            "a//b",
            "a\\b",
            "a\nb\\c",
            "a\rb\\c",
            "a\u2028b\\c",
            "a\r//c",
            "a\n//c",
            "a\n/..",
            "a\r/..",
        ],
        "/properties/artifacts/items/properties/sha256/pattern": sha256_samples,
        "/properties/artifacts/items/properties/media_type/pattern": [
            "application/json",
            "application/x-mcap",
            "application/vnd.custom+json",
            "text/plain",
            "text/plain\n",
            "text/plain; charset=utf-8",
            "text/plain extra",
            " text/plain",
            "application/",
            "/json",
            "",
        ],
        "/properties/artifacts/items/properties/title/pattern": non_blank_samples,
        "/properties/artifacts/items/properties/description/pattern": non_blank_samples,
        "/$defs/role/anyOf/1/pattern": [
            "x-vendor-thermal",
            "x-0",
            "x-vendor\n",
            "x-",
            "X-vendor",
        ],
        "/properties/source/oneOf/1/properties/kind/pattern": name_samples,
        "/properties/generated_at/pattern": [
            "2026-12-16T05:00:00Z",
            "2026-12-16T05:00:00Z\n",
            "2026-12-16T16:00:00+11:00",
            "2026-12-16T05:00:00z",
        ],
    }
    assert {pointer for _, pointer, _ in patterns} == set(samples_by_pointer)

    js_probe = """
const fs = require("fs");
const { patterns, samples } = JSON.parse(fs.readFileSync(0, "utf8"));
const results = {};
for (const [, pointer, pat] of patterns) {
  const reU = new RegExp(pat, "u");
  const reV = new RegExp(pat, "v");
  results[pointer] = samples[pointer].map((s) => ({
    value: s,
    u: reU.test(s),
    v: reV.test(s),
  }));
}
process.stdout.write(JSON.stringify(results));
"""
    payload = json.dumps({"patterns": patterns, "samples": samples_by_pointer})
    completed = subprocess.run(
        [node, "-e", js_probe],
        input=payload,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    js_results = json.loads(completed.stdout)

    for _schema_name, pointer, pattern in patterns:
        compiled = re.compile(pattern)
        for item in js_results[pointer]:
            sample = item["value"]
            py_match = compiled.search(sample) is not None
            assert py_match == item["u"] == item["v"], (
                f"{pointer}: mismatch for {sample!r}: "
                f"py={py_match}, js/u={item['u']}, js/v={item['v']}"
            )


@pytest.mark.parametrize(
    "valid_media_type",
    [
        "application/json",
        "application/x-mcap",
        "application/vnd.custom+json",
        "text/plain",
        "image/png",
    ],
)
def test_schema_accepts_valid_media_type_across_paths(tmp_path, valid_media_type):
    root = copy_golden(tmp_path / "golden")
    run_dir = golden_run(root)
    manifest = json.loads((run_dir / RUN_FILE).read_text(encoding="utf-8"))
    manifest["artifacts"][0]["media_type"] = valid_media_type
    (run_dir / RUN_FILE).write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    assert schema_errors(manifest) == []
    assert verify_run(run_dir).artifacts[0].media_type == valid_media_type
    assert_conforms(root)
    cli_outcome = CliRunner().invoke(results, ["verify", str(run_dir)], catch_exceptions=False)
    assert cli_outcome.exit_code == 0, cli_outcome.output


@pytest.mark.parametrize(
    "bad_media_type",
    [
        "text/plain\n",
        "text/plain; charset=utf-8",
        "text/plain extra",
        " text/plain",
        "text",
        "",
    ],
    ids=["trailing-newline", "parameters", "trailing-text", "leading-space", "no-slash", "empty"],
)
def test_schema_rejects_invalid_media_type_across_paths(tmp_path, bad_media_type):
    root = copy_golden(tmp_path / "golden")
    run_dir = golden_run(root)
    manifest = json.loads((run_dir / RUN_FILE).read_text(encoding="utf-8"))
    manifest["artifacts"][0]["media_type"] = bad_media_type
    (run_dir / RUN_FILE).write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    problems = schema_errors(manifest)
    assert any(p.startswith("schema: artifacts/0/media_type:") for p in problems), problems
    with pytest.raises(RunVerificationError) as raised:
        verify_run(run_dir)
    assert any("artifacts/0/media_type" in p for p in raised.value.problems)
    assert any("artifacts/0/media_type" in p for p in conformance_problems(root))
    cli_outcome = CliRunner().invoke(results, ["verify", str(run_dir)])
    assert cli_outcome.exit_code == 1
    assert "artifacts/0/media_type" in cli_outcome.output


@pytest.mark.parametrize(
    "valid_timestamp",
    [
        "2026-12-07T06:00:00Z",
        "2024-02-29T23:59:59Z",
        "2000-02-29T00:00:00Z",
        "2026-12-07T06:00:00.5+00:00",
        "2026-12-07T06:00:00.123456-05:30",
        "2026-12-07T00:00:00-00:00",
    ],
)
def test_schema_accepts_valid_rfc3339_date_time_across_paths(tmp_path, valid_timestamp):
    root = copy_golden(tmp_path / "golden")
    run_dir = golden_run(root)
    manifest = json.loads((run_dir / RUN_FILE).read_text(encoding="utf-8"))
    manifest["started_at"] = valid_timestamp
    (run_dir / RUN_FILE).write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    assert schema_errors(manifest) == []
    assert verify_run(run_dir).manifest["started_at"] == valid_timestamp
    assert_conforms(run_dir)
    cli_outcome = CliRunner().invoke(results, ["verify", str(run_dir)], catch_exceptions=False)
    assert cli_outcome.exit_code == 0, cli_outcome.output

    written_dir = tmp_path / "written"
    source = tmp_path / "note.txt"
    source.write_text("ok\n", encoding="utf-8")
    writer = RunWriter(written_dir)
    writer.add_file(source, "file", title="Note", description="Sample note.")
    writer.finish(trial="t", verdict="PASS", started_at=valid_timestamp)
    assert verify_run(written_dir).manifest["started_at"] == valid_timestamp


@pytest.mark.parametrize(
    "bad_timestamp",
    [
        "2026-13-07T00:00:00Z",
        "2026-00-07T00:00:00Z",
        "2026-02-29T00:00:00Z",
        "1900-02-29T00:00:00Z",
        "2026-02-30T00:00:00Z",
        "2026-04-31T00:00:00Z",
        "2026-12-00T00:00:00Z",
        "2026-12-07T24:00:00Z",
        "2026-12-07T00:60:00Z",
        "2026-12-07T00:00:60Z",
        "2026-12-07T00:00:00+24:00",
        "2026-12-07T00:00:00+00:60",
        "2026-12-07T00:00:00Z\n",
    ],
    ids=[
        "month-13",
        "month-00",
        "non-leap-feb-29",
        "century-non-leap-feb-29",
        "feb-30",
        "apr-31",
        "day-00",
        "hour-24",
        "minute-60",
        "second-60",
        "offset-hour-24",
        "offset-minute-60",
        "trailing-newline",
    ],
)
def test_schema_rejects_invalid_rfc3339_date_time_on_every_path(tmp_path, bad_timestamp):
    root = copy_golden(tmp_path / "golden")
    run_dir = golden_run(root)
    manifest = json.loads((run_dir / RUN_FILE).read_text(encoding="utf-8"))
    manifest["started_at"] = bad_timestamp
    (run_dir / RUN_FILE).write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    # 1. Direct schema_errors and Draft202012Validator with FORMAT_CHECKER
    problems = schema_errors(manifest)
    assert any(p.startswith("schema: started_at:") for p in problems), problems
    direct = list(
        Draft202012Validator(load_schema(), format_checker=FORMAT_CHECKER).iter_errors(manifest)
    )
    assert any(list(e.absolute_path) == ["started_at"] for e in direct)

    # 2. verify_run and conformance_problems
    with pytest.raises(RunVerificationError) as raised:
        verify_run(run_dir)
    assert any("started_at" in p for p in raised.value.problems)
    assert any("started_at" in p for p in conformance_problems(root))
    assert any("started_at" in p for p in conformance_problems(run_dir))

    # 3. store.save_run
    with pytest.raises(RunVerificationError) as save_raised:
        save_run(tmp_path / "store", run_dir)
    assert any("started_at" in p for p in save_raised.value.problems)
    assert not (tmp_path / "store").exists()

    # 4. CLI verify on run folder and results folder
    cli_run = CliRunner().invoke(results, ["verify", str(run_dir)])
    assert cli_run.exit_code == 1
    assert "started_at" in cli_run.output
    cli_store = CliRunner().invoke(results, ["verify", str(root)])
    assert cli_store.exit_code == 1
    assert "started_at" in cli_store.output

    # 5. RunWriter.finish
    writer_dir = tmp_path / "writer"
    source = tmp_path / "note.txt"
    source.write_text("x\n", encoding="utf-8")
    writer = RunWriter(writer_dir)
    writer.add_file(source, "file", title="Note", description="Sample note.")
    with pytest.raises(RunVerificationError) as writer_raised:
        writer.finish(trial="t", verdict="PASS", started_at=bad_timestamp)
    assert any("started_at" in p for p in writer_raised.value.problems)
    assert not (writer_dir / RUN_FILE).exists()


def test_format_checker_date_time_rules_directly():
    assert FORMAT_CHECKER.conforms("2026-12-07T06:00:00Z", "date-time")
    assert FORMAT_CHECKER.conforms(123, "date-time")
    assert not FORMAT_CHECKER.conforms("2026-13-07T00:00:00Z", "date-time")
    assert not FORMAT_CHECKER.conforms("2026-12-07T00:00:00Z\n", "date-time")


@pytest.mark.parametrize(
    "bad_path", ["run.json", "..", "a/..", ".", "a/.", "/a", "a/", "a//b", "a\\b"]
)
def test_schema_rejects_disallowed_artifact_paths(bad_path):
    manifest = json.loads((GOLDEN_RUN / RUN_FILE).read_text(encoding="utf-8"))
    manifest["artifacts"][0]["path"] = bad_path
    problems = schema_errors(manifest)
    assert any(p.startswith("schema: artifacts/0/path:") for p in problems), problems
