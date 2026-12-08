# SPDX-License-Identifier: Apache-2.0
import hashlib
import json
import shutil

import pytest
from click.testing import CliRunner

from livingproof_results import (
    BAD_FIXTURES,
    GOLDEN_RUN_ID,
    ConformanceError,
    RunWriter,
    assert_conforms,
    check_conformance,
    conformance_problems,
    copy_golden,
    golden_run,
    is_results_folder,
    make_bad_fixture,
    open_run,
    run_ids,
)
from livingproof_results.cli import results
from livingproof_results.run import RUN_FILE, schema_errors, verify_run
from livingproof_results.store import rebuild_index

MCAP_MAGIC = b"\x89MCAP0\r\n"
_MCAP_HEADER = 0x01
_MCAP_FOOTER = 0x02
_MCAP_MESSAGE = 0x05

# The defects issue 18 names; each must have a bad fixture.
REQUIRED_DEFECTS = {
    "tampered-hash",
    "missing-file",
    "dot-dot-path",
    "absolute-path",
    "symlink-escape",
    "duplicate-artifact-ids",
    "schema-violation",
    # Added in review: each rule gets a conformance-level fixture of its own.
    "run-id-mismatch",
    "unlisted-file",
    "unlisted-symlink",
    "symlinked-artifact",
}


def _invoke(*args):
    return CliRunner().invoke(results, list(args), catch_exceptions=False)


@pytest.fixture
def golden(tmp_path):
    return copy_golden(tmp_path / "golden")


def test_golden_results_folder_and_its_run_conform(golden):
    assert is_results_folder(golden) and not is_results_folder(golden_run(golden))
    assert run_ids(golden) == [GOLDEN_RUN_ID]
    assert conformance_problems(golden) == []
    assert conformance_problems(golden_run(golden)) == []
    assert check_conformance(golden) == golden
    assert_conforms(golden)
    assert_conforms(golden_run(golden))


def test_golden_run_holds_evaluator_result_evidence_media_and_unknown_role(golden):
    run = open_run(golden_run(golden))
    assert run.id == GOLDEN_RUN_ID
    roles = {artifact.role for artifact in run.artifacts}
    assert {"evaluator-result", "evidence-manifest", "image"} <= roles
    known = {
        "evaluator-result",
        "evidence-manifest",
        "image",
        "video",
        "log",
        "file",
        "observation",
    }
    assert roles - known == {"x-vendor-thermal"}
    (evaluator,) = run.manifest["evaluators"]
    assert evaluator["artifacts"] == [a.id for a in run.find(role="evaluator-result")]


def _mcap_opcodes(data: bytes) -> list[int]:
    """Walk MCAP records. Returns opcodes when the body is framed and ends on a boundary."""
    assert data.startswith(MCAP_MAGIC) and data.endswith(MCAP_MAGIC)
    body = data[len(MCAP_MAGIC) : -len(MCAP_MAGIC)]
    opcodes: list[int] = []
    offset = 0
    while offset < len(body):
        assert offset + 9 <= len(body), "truncated MCAP record header"
        opcode = body[offset]
        length = int.from_bytes(body[offset + 1 : offset + 9], "little")
        offset += 9 + length
        assert offset <= len(body), "truncated MCAP record"
        opcodes.append(opcode)
    return opcodes


def test_golden_run_has_one_mcap_observation(golden):
    run_dir = golden_run(golden)
    manifest = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    observations = [item for item in manifest["artifacts"] if item["role"] == "observation"]
    assert len(observations) == 1
    entry = observations[0]
    relative = "trials/walk-hallway/observation/observations.mcap"
    assert entry["id"] == relative
    assert entry["trial"] == "walk-hallway"
    assert entry["media_type"] == "application/x-mcap"
    assert entry["path"] == relative
    payload = (
        run_dir / "trials" / "walk-hallway" / "observation" / "observations.mcap"
    ).read_bytes()
    assert entry["sha256"] == hashlib.sha256(payload).hexdigest()
    opcodes = _mcap_opcodes(payload)
    assert opcodes[0] == _MCAP_HEADER
    assert opcodes[-1] == _MCAP_FOOTER
    assert _MCAP_MESSAGE in opcodes
    assert schema_errors(manifest) == []
    assert verify_run(run_dir).id == GOLDEN_RUN_ID
    assert_conforms(golden)
    assert_conforms(run_dir)


def test_golden_matches_what_the_writer_and_index_rebuild_produce(golden, tmp_path):
    original = open_run(golden_run(golden))
    rebuilt_store = tmp_path / "rebuilt"
    writer = RunWriter(rebuilt_store / "runs" / original.id, run_id=original.id)
    by_id = {}
    for artifact in original.artifacts:
        by_id[artifact.id] = writer.add_file(
            original.path(artifact),
            artifact.role,
            evaluator=artifact.evaluator,
            trial=artifact.trial,
        )
    for entry in original.manifest["evaluators"]:
        writer.add_evaluator(
            entry["id"],
            version=entry["version"],
            grading=entry.get("grading"),
            verdict=entry["verdict"],
            result_format=entry.get("result_format"),
            artifacts=[by_id[ref] for ref in entry["artifacts"]],
        )
    manifest = original.manifest
    writer.finish(
        trial=manifest["trial"],
        verdict=manifest["verdict"],
        started_at=manifest["started_at"],
        provenance=manifest["provenance"],
    )
    rebuild_index(rebuilt_store)
    rebuilt_run = rebuilt_store / "runs" / original.id / RUN_FILE
    assert rebuilt_run.read_bytes() == (golden_run(golden) / RUN_FILE).read_bytes()
    assert (rebuilt_store / "index.json").read_bytes() == (golden / "index.json").read_bytes()


def test_bad_fixtures_cover_every_defect_the_issue_names():
    assert REQUIRED_DEFECTS <= set(BAD_FIXTURES)


@pytest.mark.parametrize("name", sorted(BAD_FIXTURES))
def test_each_bad_fixture_fails_with_its_specific_error(tmp_path, name):
    folder = make_bad_fixture(name, tmp_path / name)
    expected = BAD_FIXTURES[name]
    problems = conformance_problems(folder)
    assert any(expected in problem for problem in problems), problems
    with pytest.raises(ConformanceError) as info:
        check_conformance(folder)
    assert info.value.problems == problems
    with pytest.raises(AssertionError, match="does not conform"):
        assert_conforms(folder)
    # Only the defect was introduced: the untouched golden copy still conforms.
    assert conformance_problems(copy_golden(tmp_path / "clean")) == []


def test_unknown_bad_fixture_name_is_refused(tmp_path):
    with pytest.raises(KeyError, match="Unknown bad fixture"):
        make_bad_fixture("no-such-defect", tmp_path / "x")


def test_cli_verify_accepts_the_golden_results_folder(golden):
    result = _invoke("verify", str(golden))
    assert result.exit_code == 0, result.output
    assert result.output.splitlines() == [GOLDEN_RUN_ID]
    payload = json.loads(_invoke("verify", str(golden), "--json").output)
    assert payload == {"folder": str(golden), "ok": True, "runs": [GOLDEN_RUN_ID]}


@pytest.mark.parametrize("name", sorted(BAD_FIXTURES))
def test_cli_verify_fails_each_bad_fixture_with_its_error(tmp_path, name):
    folder = make_bad_fixture(name, tmp_path / name)
    result = _invoke("verify", str(folder))
    assert result.exit_code == 1
    assert "failed conformance" in result.output
    assert BAD_FIXTURES[name] in result.output


@pytest.mark.parametrize("name", ["observation-without-trial", "observation-trial-mismatch"])
def test_cli_verify_run_folder_fails_observation_trial_defects(tmp_path, name):
    run_folder = golden_run(make_bad_fixture(name, tmp_path / name))
    result = _invoke("verify", str(run_folder))
    assert result.exit_code == 1
    assert BAD_FIXTURES[name] in result.output


def test_results_folder_without_index_or_with_stray_entries_fails(golden):
    (golden / "index.json").unlink()
    assert "index.json must be a regular file" in conformance_problems(golden)
    rebuild_index(golden)
    (golden / "runs" / "notes.txt").write_text("x", encoding="utf-8")
    shutil.copytree(golden_run(golden), golden / "runs" / ".incoming-abc")
    problems = conformance_problems(golden)
    assert "runs/notes.txt: must be a run folder, not a file or symlink" in problems
    assert "runs/.incoming-abc: folder name is not a valid run id" in problems


def test_stray_entries_at_the_results_root_are_allowed(golden):
    (golden / "notes.txt").write_text("assemble output", encoding="utf-8")
    (golden / "viewer").mkdir()
    assert conformance_problems(golden) == []


def test_folder_that_is_neither_run_nor_results_folder_fails(tmp_path):
    (problem,) = conformance_problems(tmp_path)
    assert "neither a run folder" in problem


def test_symlink_fixtures_fail_clearly_where_symlinks_cannot_be_made(tmp_path, monkeypatch):
    def refuse(*args, **kwargs):
        raise OSError("symlinks are not permitted")

    monkeypatch.setattr("livingproof_results.conformance.os.symlink", refuse)
    with pytest.raises(OSError, match="cannot create symlinks"):
        make_bad_fixture("symlink-escape", tmp_path / "x")


@pytest.mark.parametrize("trial", ["", "   "], ids=["empty", "spaces"])
def test_conformance_flags_empty_observation_trial(golden, trial):
    run_dir = golden_run(golden)
    manifest = json.loads((run_dir / RUN_FILE).read_text(encoding="utf-8"))
    idx, entry = next(
        (i, a) for i, a in enumerate(manifest["artifacts"]) if a["role"] == "observation"
    )
    entry["trial"] = trial
    (run_dir / RUN_FILE).write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    problems = conformance_problems(golden)
    assert any(f"artifacts/{idx}" in p and "observation" in p and "trial" in p for p in problems), (
        problems
    )
    with pytest.raises(ConformanceError):
        check_conformance(golden)
    result = _invoke("verify", str(golden))
    assert result.exit_code == 1
    assert f"artifacts/{idx}" in result.output


def test_whitespace_only_run_trial_name_fails_conformance_and_verify(golden):
    run_dir = golden_run(golden)
    manifest = json.loads((run_dir / RUN_FILE).read_text(encoding="utf-8"))
    manifest["trial"]["name"] = "   "
    (run_dir / RUN_FILE).write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    problems = conformance_problems(run_dir)
    assert any(
        "role 'observation'" in problem
        and "trial 'walk-hallway'" in problem
        and "does not match run trial '   '" in problem
        for problem in problems
    ), problems
    result = _invoke("verify", str(run_dir))
    assert result.exit_code == 1
    assert "trial 'walk-hallway'" in result.output
    assert "does not match run trial '   '" in result.output


def test_conformance_flags_observation_trial_mismatch_with_both_names(golden):
    run_dir = golden_run(golden)
    manifest = json.loads((run_dir / RUN_FILE).read_text(encoding="utf-8"))
    idx, entry = next(
        (i, a) for i, a in enumerate(manifest["artifacts"]) if a["role"] == "observation"
    )
    entry["trial"] = "other-trial"
    (run_dir / RUN_FILE).write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    problems = conformance_problems(golden)
    assert any(
        f"artifacts/{idx}" in p
        and "observation" in p
        and "other-trial" in p
        and "walk-hallway" in p
        for p in problems
    ), problems


@pytest.mark.parametrize("role", ["file", "evaluator-result", "x-vendor-thermal"])
def test_conformance_allows_non_observation_roles_without_trial(tmp_path, role):
    source = tmp_path / "note.bin"
    source.write_bytes(b"x")
    run_dir = tmp_path / "run"
    writer = RunWriter(run_dir)
    writer.add_file(source, role)
    writer.finish(trial="walk-hallway", verdict="PASS", started_at="2026-12-07T06:00:00Z")
    assert conformance_problems(run_dir) == []
