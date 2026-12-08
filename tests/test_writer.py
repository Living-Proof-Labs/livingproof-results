# SPDX-License-Identifier: Apache-2.0
import hashlib
import json
import os

import pytest

from conftest import build_run
from livingproof_results import RunVerificationError, RunWriter, run
from livingproof_results.run import RUN_FILE, schema_errors, uuid7


def test_writer_output_validates(run_folder):
    manifest = json.loads((run_folder / RUN_FILE).read_text(encoding="utf-8"))
    assert schema_errors(manifest) == []
    assert run.verify_run(run_folder).id == manifest["id"]


def test_writer_computes_path_hash_and_media_type(tmp_path):
    source = tmp_path / "walk-hallway.json"
    source.write_bytes(b'{"ok": true}\n')
    video = tmp_path / "front camera.mp4"
    video.write_bytes(b"video-bytes")
    writer = RunWriter(tmp_path / "run")
    result = writer.add_file(source, "evaluator-result", evaluator="scenario", trial="walk-hallway")
    clip = writer.add_file(video, "video", trial="walk-hallway")
    misc = writer.add_file(source, "notes", dest="extra/notes.weird")

    assert result.path == "evaluators/scenario/walk-hallway.json"
    assert result.sha256 == hashlib.sha256(b'{"ok": true}\n').hexdigest()
    assert result.media_type == "application/json"
    assert clip.path == "trials/walk-hallway/video/front camera.mp4"
    assert clip.media_type == "video/mp4"
    assert misc.path == "extra/notes.weird"
    assert misc.media_type == "application/octet-stream"
    assert (tmp_path / "run" / "evaluators" / "scenario" / "walk-hallway.json").read_bytes() == (
        source.read_bytes()
    )


def test_writer_writes_run_json_last(tmp_path, monkeypatch):
    replaced: list[str] = []
    real_replace = os.replace

    def recording_replace(src, dst):
        replaced.append(os.fspath(dst))
        return real_replace(src, dst)

    monkeypatch.setattr(os, "replace", recording_replace)
    folder = build_run(tmp_path)
    assert replaced, "writer should place files atomically"
    assert replaced[-1] == os.fspath(folder / RUN_FILE)
    assert [p for p in replaced if p.endswith(RUN_FILE)] == [os.fspath(folder / RUN_FILE)]


def test_folder_is_not_a_run_until_finish(tmp_path):
    source = tmp_path / "a.txt"
    source.write_text("a", encoding="utf-8")
    writer = RunWriter(tmp_path / "run")
    writer.add_file(source, "log")
    assert not (tmp_path / "run" / RUN_FILE).exists()
    with pytest.raises(FileNotFoundError):
        run.open_run(tmp_path / "run")


def test_finish_refuses_invalid_run_and_writes_nothing(tmp_path):
    source = tmp_path / "a.txt"
    source.write_text("a", encoding="utf-8")
    writer = RunWriter(tmp_path / "run")
    writer.add_file(source, "log")
    with pytest.raises(RunVerificationError, match="verdict"):
        writer.finish(trial="t", verdict="MAYBE", started_at="2026-12-07T06:00:00Z")
    assert not (tmp_path / "run" / RUN_FILE).exists()


def test_save_file_alias_registers_role_file(tmp_path):
    source = tmp_path / "report.txt"
    source.write_text("r", encoding="utf-8")
    writer = RunWriter(tmp_path / "run")
    artifact = writer.save_file(source)
    assert (artifact.role, artifact.path) == ("file", "report.txt")
    assert writer.save_file(source, "nested/again.txt").role == "file"


@pytest.mark.parametrize("dest", ["/abs.txt", "../out.txt", "a\\b.txt", "a/../b.txt", "run.json"])
def test_writer_refuses_unsafe_dest(tmp_path, dest):
    source = tmp_path / "a.txt"
    source.write_text("a", encoding="utf-8")
    writer = RunWriter(tmp_path / "run")
    with pytest.raises(ValueError):
        writer.add_file(source, "log", dest=dest)
    assert not (tmp_path / "out.txt").exists()


def test_writer_refuses_duplicates_and_existing_run(tmp_path, run_folder):
    source = tmp_path / "a.txt"
    source.write_text("a", encoding="utf-8")
    writer = RunWriter(tmp_path / "fresh")
    writer.add_file(source, "log", dest="a.txt")
    with pytest.raises(ValueError, match="already registered"):
        writer.add_file(source, "log", dest="a.txt")
    with pytest.raises(FileExistsError):
        RunWriter(run_folder)


def test_uuid7_shape_and_order():
    first, second = uuid7(), uuid7()
    assert first[14] == "7" and first[19] in "89ab"
    assert first[:13] <= second[:13]


def test_role_observation_is_exported():
    import livingproof_results as results

    assert results.ROLE_OBSERVATION == "observation"
    assert "ROLE_OBSERVATION" in results.__all__


def test_add_file_records_an_mcap_observation(tmp_path):
    source = tmp_path / "clip.mcap"
    payload = b"\x89MCAP0\r\nclip"
    source.write_bytes(payload)
    folder = tmp_path / "run"
    writer = RunWriter(folder)
    artifact = writer.add_file(source, "observation", trial="t")
    assert artifact.path == "trials/t/observation/clip.mcap"
    assert artifact.media_type == "application/x-mcap"
    assert artifact.sha256 == hashlib.sha256(payload).hexdigest()
    assert artifact.trial == "t"
    assert (folder / "trials" / "t" / "observation" / "clip.mcap").read_bytes() == payload
    assert run.media_type_for("clip.mcap") == "application/x-mcap"
    assert run.media_type_for("trials/t/observation/clip.mcap") == "application/x-mcap"
    writer.finish(trial="t", verdict="PASS", started_at="2026-12-07T06:00:00Z")
    assert run.verify_run(folder).id == writer.id


@pytest.mark.parametrize(
    "trial",
    [None, "", "   ", "\t", 5],
    ids=["missing", "empty", "spaces", "tab", "non-string"],
)
def test_observation_without_trial_raises_and_writes_nothing(tmp_path, trial):
    source = tmp_path / "clip.mcap"
    source.write_bytes(b"\x89MCAP0\r\n")
    folder = tmp_path / "run"
    writer = RunWriter(folder)
    with pytest.raises(ValueError, match="role 'observation' requires trial"):
        writer.add_file(source, "observation", trial=trial)
    assert writer.artifacts == []
    assert [path for path in folder.rglob("*") if path.is_file()] == []


@pytest.mark.parametrize(
    "trial",
    [None, "", "   ", "\t", 5],
    ids=["missing", "empty", "spaces", "tab", "non-string"],
)
def test_observation_requires_trial_even_when_dest_is_given(tmp_path, trial):
    source = tmp_path / "clip.mcap"
    source.write_bytes(b"\x89MCAP0\r\n")
    folder = tmp_path / "run"
    writer = RunWriter(folder)
    with pytest.raises(ValueError, match="role 'observation' requires trial"):
        writer.add_file(source, "observation", trial=trial, dest="custom/clip.mcap")
    assert writer.artifacts == []
    assert not (folder / "custom" / "clip.mcap").exists()
    assert [path for path in folder.rglob("*") if path.is_file()] == []


@pytest.mark.parametrize("role", ["file", "evaluator-result", "x-vendor-thermal"])
def test_non_observation_role_accepts_a_missing_trial(tmp_path, role):
    source = tmp_path / "note.bin"
    source.write_bytes(b"x")
    folder = tmp_path / "run"
    writer = RunWriter(folder)
    artifact = writer.add_file(source, role)
    assert artifact.role == role
    assert artifact.trial is None
    assert (folder / artifact.path).is_file()
