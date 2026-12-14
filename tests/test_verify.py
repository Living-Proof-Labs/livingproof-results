# SPDX-License-Identifier: Apache-2.0
import json
import os

import pytest

from livingproof_results import RunVerificationError, verify_run
from livingproof_results.run import RUN_FILE, schema_errors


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


def test_verify_accepts_a_run_without_an_observation(run_folder):
    manifest = json.loads((run_folder / RUN_FILE).read_text(encoding="utf-8"))
    assert all(item["role"] != "observation" for item in manifest["artifacts"])
    assert schema_errors(manifest) == []
    assert verify_run(run_folder).id


def test_verify_fails_on_missing_file(run_folder):
    (run_folder / "evaluators" / "scenario" / "result.json").unlink()
    assert any("missing file" in p for p in _problems(run_folder))


def test_verify_fails_on_sha256_mismatch(run_folder):
    (run_folder / "evaluators" / "scenario" / "result.json").write_text("{}", "utf-8")
    assert any("sha256 mismatch" in p for p in _problems(run_folder))


@pytest.mark.parametrize("bad", ["../walk.json", "/tmp/walk.json", "a\\b.json", "a/./b.json"])
def test_verify_fails_on_unsafe_path(run_folder, bad):
    _edit(run_folder, lambda m: m["artifacts"][0].update(path=bad))
    assert any("unsafe path" in p for p in _problems(run_folder))


def test_verify_fails_on_symlink_escape(tmp_path, run_folder):
    outside = tmp_path / "outside.json"
    outside.write_text('{"verdict": "PASS"}\n', encoding="utf-8")
    target = run_folder / "evaluators" / "scenario" / "result.json"
    target.unlink()
    os.symlink(outside, target)
    assert any("escapes" in p for p in _problems(run_folder))


def test_verify_fails_on_duplicate_paths(run_folder):
    _edit(run_folder, lambda m: m["artifacts"][1].update(path=m["artifacts"][0]["path"]))
    assert any("duplicate path" in p for p in _problems(run_folder))


def test_verify_fails_on_schema_violation(run_folder):
    _edit(run_folder, lambda m: m.pop("verdict"))
    assert any(p.startswith("schema:") and "verdict" in p for p in _problems(run_folder))


def test_verify_fails_on_unlisted_file(run_folder):
    (run_folder / "stray.txt").write_text("x", encoding="utf-8")
    problems = _problems(run_folder)
    assert any("unlisted file 'stray.txt'" in p for p in problems)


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


def test_verify_refuses_symlinked_artifact_inside_the_run_folder(run_folder):
    target = run_folder / "evaluators" / "scenario" / "result.json"
    real = target.with_name("walk-hallway-real.json")
    target.rename(real)
    os.symlink(real.name, target)
    problems = _problems(run_folder)
    assert any("is a symlink at 'evaluators/scenario/result.json'" in p for p in problems)
    assert not any("sha256 mismatch" in p for p in problems)


def test_verify_refuses_symlinked_parent_folder_inside_the_run_folder(run_folder):
    parent = run_folder / "evaluators" / "scenario"
    parent.rename(run_folder / "evaluators" / "scenario-real")
    os.symlink("scenario-real", parent)
    assert any("is a symlink at 'evaluators/scenario'" in p for p in _problems(run_folder))


def test_run_path_never_returns_a_symlink(run_folder):
    run = verify_run(run_folder)
    (artifact,) = run.find(role="evaluator-result")
    target = run.path(artifact)
    real = target.with_name("real.json")
    target.rename(real)
    os.symlink(real.name, target)
    with pytest.raises(ValueError, match="is a symlink"):
        run.path(artifact)


def test_sha256_without_following_refuses_a_symlink(run_folder):
    from livingproof_results.run import sha256_file

    target = run_folder / "evaluators" / "scenario" / "result.json"
    link = run_folder / "link.json"
    os.symlink(target, link)
    assert sha256_file(link) == sha256_file(target)
    with pytest.raises(OSError):
        sha256_file(link, follow_symlinks=False)
