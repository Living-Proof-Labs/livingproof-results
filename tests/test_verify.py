# SPDX-License-Identifier: Apache-2.0
import json
import os

import pytest

from livingproof_results import RunVerificationError, verify_run
from livingproof_results.run import RUN_FILE


def _edit(folder, change):
    manifest = json.loads((folder / RUN_FILE).read_text(encoding="utf-8"))
    change(manifest)
    (folder / RUN_FILE).write_text(json.dumps(manifest, indent=2), encoding="utf-8")


def _problems(folder):
    with pytest.raises(RunVerificationError) as info:
        verify_run(folder)
    return info.value.problems


def test_verify_passes_on_writer_output(run_folder):
    assert verify_run(run_folder).id


def test_verify_fails_on_missing_file(run_folder):
    (run_folder / "evaluators" / "scenario" / "walk-hallway.json").unlink()
    assert any("missing file" in p for p in _problems(run_folder))


def test_verify_fails_on_sha256_mismatch(run_folder):
    (run_folder / "evaluators" / "scenario" / "walk-hallway.json").write_text("{}", "utf-8")
    assert any("sha256 mismatch" in p for p in _problems(run_folder))


@pytest.mark.parametrize("bad", ["../walk.json", "/tmp/walk.json", "a\\b.json", "a/./b.json"])
def test_verify_fails_on_unsafe_path(run_folder, bad):
    _edit(run_folder, lambda m: m["artifacts"][0].update(path=bad))
    assert any("unsafe path" in p for p in _problems(run_folder))


def test_verify_fails_on_symlink_escape(tmp_path, run_folder):
    outside = tmp_path / "outside.json"
    outside.write_text('{"verdict": "PASS"}\n', encoding="utf-8")
    target = run_folder / "evaluators" / "scenario" / "walk-hallway.json"
    target.unlink()
    os.symlink(outside, target)
    assert any("escapes" in p for p in _problems(run_folder))


def test_verify_fails_on_duplicate_artifact_ids(run_folder):
    _edit(run_folder, lambda m: m["artifacts"][1].update(id=m["artifacts"][0]["id"]))
    assert any("duplicate artifact id" in p for p in _problems(run_folder))


def test_verify_fails_on_schema_violation(run_folder):
    _edit(run_folder, lambda m: m.pop("verdict"))
    assert any(p.startswith("schema:") and "verdict" in p for p in _problems(run_folder))


def test_verify_fails_on_unlisted_file_and_unknown_evaluator_artifact(run_folder):
    (run_folder / "stray.txt").write_text("x", encoding="utf-8")
    _edit(run_folder, lambda m: m["evaluators"][0]["artifacts"].append("nope"))
    problems = _problems(run_folder)
    assert any("unlisted file 'stray.txt'" in p for p in problems)
    assert any("unknown artifact id 'nope'" in p for p in problems)


def test_verify_fails_without_run_json(tmp_path):
    assert any("run.json is missing" in p for p in _problems(tmp_path))


def test_verify_fails_on_invalid_json(run_folder):
    (run_folder / RUN_FILE).write_text("{not json", encoding="utf-8")
    assert any("not valid JSON" in p for p in _problems(run_folder))


def test_verify_refuses_symlinked_run_json(tmp_path, run_folder):
    outside = tmp_path / "outside-run.json"
    outside.write_bytes((run_folder / RUN_FILE).read_bytes())
    (run_folder / RUN_FILE).unlink()
    os.symlink(outside, run_folder / RUN_FILE)
    assert any("regular file, it is a symlink" in p for p in _problems(run_folder))


def test_verify_refuses_fifo_run_json(run_folder):
    (run_folder / RUN_FILE).unlink()
    os.mkfifo(run_folder / RUN_FILE)
    assert any("regular file, it is a special file" in p for p in _problems(run_folder))


def test_verify_flags_fifo_in_run_folder(run_folder):
    os.mkfifo(run_folder / "pipe")
    assert any("unlisted file 'pipe'" in p for p in _problems(run_folder))
