# SPDX-License-Identifier: Apache-2.0
import hashlib
import json
import os

import pytest

from conftest import FULL_SIMULATOR, build_run
from livingproof_results import RunVerificationError, RunWriter, assert_conforms, run, store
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
    result = writer.add_file(
        source,
        "evaluator-result",
        producer="scenario",
        title="Scenario result",
        description="Scenario result.",
    )
    clip = writer.add_file(video, "video", title="Screencast", description="Video.")
    misc = writer.add_file(
        source, "x-notes", dest="extra/notes.weird", title="Notes", description="Notes."
    )

    assert result.path == "evaluators/scenario/result.json"
    assert result.sha256 == hashlib.sha256(b'{"ok": true}\n').hexdigest()
    assert result.media_type == "application/json"
    assert result.size_bytes == len(b'{"ok": true}\n')
    assert clip.path == "video/front camera.mp4"
    assert clip.media_type == "video/mp4"
    assert misc.path == "extra/notes.weird"
    assert misc.media_type == "application/octet-stream"
    assert (tmp_path / "run" / "evaluators" / "scenario" / "result.json").read_bytes() == (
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
    writer.add_file(source, "x-log", title="Sample", description="Sample file.")
    assert not (tmp_path / "run" / RUN_FILE).exists()
    with pytest.raises(FileNotFoundError):
        run.open_run(tmp_path / "run")


def test_finish_refuses_invalid_run_and_writes_nothing(tmp_path):
    source = tmp_path / "a.txt"
    source.write_text("a", encoding="utf-8")
    writer = RunWriter(tmp_path / "run")
    writer.add_file(source, "x-log", title="Sample", description="Sample file.")
    with pytest.raises(RunVerificationError, match="verdict"):
        writer.finish(trial="t", verdict="MAYBE", started_at="2026-12-07T06:00:00Z")
    assert not (tmp_path / "run" / RUN_FILE).exists()


def test_save_file_alias_registers_role_file(tmp_path):
    source = tmp_path / "report.txt"
    source.write_text("r", encoding="utf-8")
    writer = RunWriter(tmp_path / "run")
    artifact = writer.save_file(source, title="Sample", description="Sample file.")
    assert (artifact.role, artifact.path) == ("file", "report.txt")
    assert (
        writer.save_file(
            source, dest="nested/again.txt", title="Sample", description="Sample file."
        ).role
        == "file"
    )


@pytest.mark.parametrize("dest", ["/abs.txt", "../out.txt", "a\\b.txt", "a/../b.txt", "run.json"])
def test_writer_refuses_unsafe_dest(tmp_path, dest):
    source = tmp_path / "a.txt"
    source.write_text("a", encoding="utf-8")
    writer = RunWriter(tmp_path / "run")
    with pytest.raises(ValueError):
        writer.add_file(source, "x-log", dest=dest, title="Sample", description="Sample file.")
    assert not (tmp_path / "out.txt").exists()


def test_writer_refuses_duplicates_and_existing_run(tmp_path, run_folder):
    source = tmp_path / "a.txt"
    source.write_text("a", encoding="utf-8")
    writer = RunWriter(tmp_path / "fresh")
    writer.add_file(source, "x-log", dest="a.txt", title="Sample", description="Sample file.")
    with pytest.raises(ValueError, match="already registered"):
        writer.add_file(source, "x-log", dest="a.txt", title="Sample", description="Sample file.")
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


def test_role_review_instructions_is_exported_and_recorded(tmp_path):
    import livingproof_results as results

    assert results.ROLE_REVIEW_INSTRUCTIONS == "review-instructions"
    assert "ROLE_REVIEW_INSTRUCTIONS" in results.__all__
    assert results.ROLE_REVIEW_INSTRUCTIONS in results.ROLES

    guide = tmp_path / "review-instructions.md"
    guide.write_text("# Review instructions\n\nCheck the recording.\n", encoding="utf-8")
    folder = tmp_path / "run"
    writer = RunWriter(folder)
    writer.add_evaluator("reviewer", title="Reviewer", version="1.0.0", verdict="INCONCLUSIVE")
    artifact = writer.add_file(
        guide,
        results.ROLE_REVIEW_INSTRUCTIONS,
        title="Review instructions",
        description="How to review this run.",
        producer="reviewer",
    )
    assert artifact.role == "review-instructions"
    assert artifact.path == "evaluators/reviewer/review-instructions/review-instructions.md"
    assert artifact.media_type == "text/markdown"
    writer.finish(trial="t", verdict="PASS", started_at="2026-12-07T06:00:00Z")
    verified = run.verify_run(folder)
    assert verified.find(role=results.ROLE_REVIEW_INSTRUCTIONS) == [artifact]


def test_role_live_record_is_exported_and_recorded(tmp_path):
    import livingproof_results as results

    assert results.ROLE_LIVE_RECORD == "live-record"
    assert "ROLE_LIVE_RECORD" in results.__all__
    assert results.ROLE_LIVE_RECORD in results.ROLES

    live_record = tmp_path / "live.json"
    live_record.write_text(
        json.dumps(
            {
                "protocol": "livingproof-evaluator-live/1",
                "end_on_settled": True,
                "delivered_ticks": 10,
                "stop_event": None,
                "evaluators": [],
            }
        ),
        encoding="utf-8",
    )
    folder = tmp_path / "run"
    writer = RunWriter(folder)
    artifact = writer.add_file(
        live_record,
        results.ROLE_LIVE_RECORD,
        title="Live evaluator record",
        description="Live evaluator stream trace and live-vs-replay comparison.",
    )
    assert artifact.role == "live-record"
    assert artifact.path == "live-record/live.json"
    assert artifact.media_type == "application/json"
    writer.finish(trial="t", verdict="PASS", started_at="2026-12-07T06:00:00Z")
    verified = run.verify_run(folder)
    assert verified.find(role=results.ROLE_LIVE_RECORD) == [artifact]


def test_add_file_records_an_mcap_observation(tmp_path):
    source = tmp_path / "clip.mcap"
    payload = b"\x89MCAP0\r\nclip"
    source.write_bytes(payload)
    folder = tmp_path / "run"
    writer = RunWriter(folder)
    artifact = writer.add_file(
        source, "observation", title="Observations", description="MCAP observations."
    )
    assert artifact.path == "observation/clip.mcap"
    assert artifact.media_type == "application/x-mcap"
    assert artifact.sha256 == hashlib.sha256(payload).hexdigest()
    assert artifact.size_bytes == len(payload)
    assert (folder / "observation" / "clip.mcap").read_bytes() == payload
    assert run.media_type_for("clip.mcap") == "application/x-mcap"
    assert run.media_type_for("observation/clip.mcap") == "application/x-mcap"
    writer.finish(trial="t", verdict="PASS", started_at="2026-12-07T06:00:00Z")
    assert run.verify_run(folder).id == writer.id


def _tree(folder):
    return {path.relative_to(folder).as_posix() for path in folder.rglob("*")}


@pytest.mark.parametrize(
    ("name", "role", "producer", "relative"),
    [
        ("note.txt", "x-log", None, "x-log/note.txt"),
        ("report.txt", "file", None, "report.txt"),
        ("frames.bin", "x-thermal", "thermal", "evaluators/thermal/x-thermal/frames.bin"),
        (
            "walk-hallway.json",
            "evaluator-result",
            "scenario",
            "evaluators/scenario/result.json",
        ),
    ],
    ids=["plain", "file", "evaluator", "evaluator-result"],
)
def test_target_path_matches_add_file_layout(tmp_path, name, role, producer, relative):
    folder = tmp_path / "run"
    writer = RunWriter(folder)
    target = writer.target_path(name, role, producer=producer or "verifier")
    expected = folder.joinpath(*relative.split("/"))
    assert target.is_absolute()
    assert target == expected
    assert target.parent.is_dir()
    assert not target.exists()
    assert writer.artifacts == []
    assert writer.target_path(name, role, producer=producer or "verifier") == target

    payload = b"payload-" + name.encode()
    target.write_bytes(payload)
    inode = target.stat().st_ino
    artifact = writer.add_file(
        target, role, producer=producer or "verifier", title="Sample", description="Sample file."
    )
    assert artifact.path == relative
    assert target.relative_to(folder).as_posix() == artifact.path
    assert target.stat().st_ino == inode
    assert target.read_bytes() == payload

    outside = tmp_path / "outside" / name
    outside.parent.mkdir()
    outside.write_bytes(payload)
    other = RunWriter(tmp_path / "copied")
    copied = other.add_file(
        outside, role, producer=producer or "verifier", title="Sample", description="Sample file."
    )
    assert copied.path == artifact.path == relative
    assert (tmp_path / "copied").joinpath(*relative.split("/")).read_bytes() == payload


def test_add_file_registers_target_path_without_copying(tmp_path, monkeypatch):
    folder = tmp_path / "run"
    writer = RunWriter(folder)
    target = writer.target_path("observations.mcap", "observation")
    payload = b"\x89MCAP0\r\nrecording"
    target.write_bytes(payload)
    inode = (target.stat().st_dev, target.stat().st_ino)

    def refuse_copy(source, dest):
        raise AssertionError(f"copy routine called for {source} -> {dest}")

    monkeypatch.setattr(run, "_copy_file", refuse_copy)
    artifact = writer.add_file(target, "observation", title="Sample", description="Sample file.")
    assert (target.stat().st_dev, target.stat().st_ino) == inode
    assert artifact.path == "observation/observations.mcap"
    assert artifact.path == target.relative_to(folder).as_posix()
    assert artifact.sha256 == hashlib.sha256(payload).hexdigest()
    assert artifact.media_type == "application/x-mcap"
    writer.finish(trial="walk-hallway", verdict="PASS", started_at="2026-12-07T06:00:00Z")
    manifest = json.loads((folder / RUN_FILE).read_text(encoding="utf-8"))
    (entry,) = manifest["artifacts"]
    assert entry["sha256"] == artifact.sha256
    assert entry["media_type"] == "application/x-mcap"
    assert entry["path"] == artifact.path
    assert run.verify_run(folder).id == writer.id
    assert_conforms(folder)


@pytest.mark.parametrize(
    ("name", "role", "evaluator", "trial"),
    [
        ("..", "x-log", None, None),
        ("../out.txt", "x-log", None, None),
        ("nested/file.txt", "x-log", None, None),
        ("a\\b.txt", "x-log", None, None),
        ("/abs.txt", "x-log", None, None),
        ("x.txt", "x-log", "..", None),
        ("x.txt", "x-log", "a/b", None),
        ("x.txt", "x-log", "a\\b", None),
        ("x.txt", "x-log", None, ".."),
        ("x.txt", "x-log", None, "a/../../etc"),
        ("x.txt", "x-log", None, "a\\b"),
        ("x.txt", "..", None, None),
    ],
    ids=[
        "name-dotdot",
        "name-dotdot-slash",
        "name-slash",
        "name-backslash",
        "name-absolute",
        "evaluator-dotdot",
        "evaluator-slash",
        "evaluator-backslash",
        "trial-dotdot",
        "trial-slash",
        "trial-backslash",
        "role-dotdot",
    ],
)
def test_target_path_refuses_unsafe_names(tmp_path, name, role, evaluator, trial):
    folder = tmp_path / "run"
    writer = RunWriter(folder)
    before = _tree(folder)
    with pytest.raises(ValueError):
        writer.target_path(name, role, producer=evaluator or trial or "verifier")
    assert _tree(folder) == before
    assert writer.artifacts == []
    assert not (tmp_path / "out.txt").exists()
    assert not (tmp_path / "abs.txt").exists()


def test_target_path_refuses_a_symlink_escape(tmp_path):
    folder = tmp_path / "run"
    outside = tmp_path / "outside"
    outside.mkdir()
    writer = RunWriter(folder)
    try:
        os.symlink(outside, folder / "evaluators")
    except (OSError, NotImplementedError) as exc:
        raise OSError(
            "Cannot make the symlink escape here: this platform or account "
            f"cannot create symlinks ({exc})."
        ) from exc
    before = _tree(folder)
    before_outside = _tree(outside)
    with pytest.raises(ValueError, match="escapes|symlink"):
        writer.target_path("x.txt", "x-log", producer="thermal")
    assert _tree(folder) == before
    assert _tree(outside) == before_outside
    assert writer.artifacts == []


def test_target_path_refuses_a_registered_path(tmp_path):
    source = tmp_path / "a.txt"
    source.write_bytes(b"a")
    folder = tmp_path / "run"
    writer = RunWriter(folder)
    writer.add_file(source, "x-log", title="Sample", description="Sample file.")
    before = _tree(folder)
    with pytest.raises(ValueError, match="already registered"):
        writer.target_path("a.txt", "x-log")
    assert _tree(folder) == before
    assert len(writer.artifacts) == 1


def test_target_path_refuses_a_finished_writer(tmp_path):
    source = tmp_path / "a.txt"
    source.write_text("a", encoding="utf-8")
    folder = tmp_path / "run"
    writer = RunWriter(folder)
    writer.add_file(source, "x-log", title="Sample", description="Sample file.")
    writer.finish(trial="t", verdict="PASS", started_at="2026-12-07T06:00:00Z")
    before = _tree(folder)
    with pytest.raises(RuntimeError, match="finished"):
        writer.target_path("more.txt", "x-log")
    assert _tree(folder) == before
    assert len(writer.artifacts) == 1


@pytest.mark.parametrize("role", ["", 5], ids=["empty", "non-string"])
def test_target_path_refuses_a_blank_role(tmp_path, role):
    folder = tmp_path / "run"
    writer = RunWriter(folder)
    before = _tree(folder)
    with pytest.raises(ValueError, match="role must be a non-empty string"):
        writer.target_path("a.txt", role)
    assert _tree(folder) == before
    assert writer.artifacts == []


def test_add_file_still_copies_an_outside_file_and_honors_dest(tmp_path):
    source = tmp_path / "outside.txt"
    payload = b"outside-bytes"
    source.write_bytes(payload)
    source_inode = source.stat().st_ino
    folder = tmp_path / "run"
    writer = RunWriter(folder)

    copied = writer.add_file(source, "x-log", title="Sample", description="Sample file.")
    placed = folder.joinpath(*copied.path.split("/"))
    assert copied.path == "x-log/outside.txt"
    assert placed.read_bytes() == payload
    assert placed.stat().st_ino != source_inode
    assert source.read_bytes() == payload
    assert source.stat().st_ino == source_inode

    custom = writer.add_file(
        source, "x-notes", dest="custom/place.txt", title="Sample", description="Sample file."
    )
    assert custom.path == "custom/place.txt"
    assert custom.role == "x-notes"
    assert (folder / "custom" / "place.txt").read_bytes() == payload
    assert (folder / "custom" / "place.txt").stat().st_ino != source_inode
    assert not (folder / "notes" / "outside.txt").exists()
    assert source.stat().st_ino == source_inode


@pytest.mark.parametrize(
    "robot",
    [
        {"name": "mock"},
        {"name": "mock", "distribution": "livingproof-robot"},
    ],
    ids=["name-only", "with-distribution"],
)
def test_finish_accepts_valid_provenance_robot(tmp_path, robot):
    from livingproof_results import assert_conforms

    source = tmp_path / "a.txt"
    source.write_text("a", encoding="utf-8")
    folder = tmp_path / "run"
    writer = RunWriter(folder)
    writer.add_file(source, "x-log", title="Sample", description="Sample file.")
    writer.finish(
        trial="t",
        verdict="PASS",
        started_at="2026-12-07T06:00:00Z",
        provenance={"robot": robot},
    )
    assert run.verify_run(folder).manifest["provenance"]["robot"] == robot
    assert_conforms(folder)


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
def test_finish_refuses_invalid_provenance_robot_and_writes_nothing(tmp_path, bad_robot):
    source = tmp_path / "a.txt"
    source.write_text("a", encoding="utf-8")
    folder = tmp_path / "run"
    writer = RunWriter(folder)
    writer.add_file(source, "x-log", title="Sample", description="Sample file.")
    with pytest.raises(RunVerificationError, match="provenance/robot"):
        writer.finish(
            trial="t",
            verdict="PASS",
            started_at="2026-12-07T06:00:00Z",
            provenance={"robot": bad_robot},
        )
    assert not (folder / RUN_FILE).exists()


def test_finish_accepts_legacy_string_robot_and_keeps_object_emission(tmp_path):
    """A legacy string is accepted. An object passed in is what finish writes."""
    source = tmp_path / "a.txt"
    source.write_text("a", encoding="utf-8")
    legacy = tmp_path / "legacy"
    writer = RunWriter(legacy)
    writer.add_file(source, "x-log", title="Sample", description="Sample file.")
    writer.finish(
        trial="t",
        verdict="PASS",
        started_at="2026-12-07T06:00:00Z",
        provenance={"robot": "fixture-bot"},
    )
    written = json.loads((legacy / RUN_FILE).read_text(encoding="utf-8"))
    assert written["provenance"]["robot"] == "fixture-bot"
    assert schema_errors(written) == []
    assert_conforms(legacy)

    typed = {"name": "fixture-bot"}
    folder = tmp_path / "typed"
    writer = RunWriter(folder)
    writer.add_file(source, "x-log", title="Sample", description="Sample file.")
    writer.finish(
        trial="t",
        verdict="PASS",
        started_at="2026-12-07T06:00:00Z",
        provenance={"robot": typed},
    )
    written = json.loads((folder / RUN_FILE).read_text(encoding="utf-8"))
    assert written["provenance"]["robot"] == typed
    assert run.verify_run(folder).manifest["provenance"]["robot"] == typed
    assert_conforms(folder)


def test_finish_refuses_sha256_with_trailing_newline_and_writes_nothing(tmp_path, monkeypatch):
    source = tmp_path / "a.txt"
    source.write_text("a", encoding="utf-8")
    real_sha256 = run.sha256_file

    def sha256_with_trailing_newline(path, *, follow_symlinks=True):
        return real_sha256(path, follow_symlinks=follow_symlinks) + "\n"

    monkeypatch.setattr(run, "sha256_file", sha256_with_trailing_newline)
    folder = tmp_path / "run"
    writer = RunWriter(folder)
    writer.add_file(source, "x-log", title="Sample", description="Sample file.")
    with pytest.raises(RunVerificationError, match="sha256") as raised:
        writer.finish(trial="t", verdict="PASS", started_at="2026-12-07T06:00:00Z")
    assert not (folder / RUN_FILE).exists()
    assert any("does not match" in problem for problem in raised.value.problems), (
        raised.value.problems
    )


def test_finish_keeps_spaces_only_distribution(tmp_path):
    robot = {"name": "mock", "distribution": "  "}
    source = tmp_path / "a.txt"
    source.write_text("a", encoding="utf-8")
    folder = tmp_path / "run"
    writer = RunWriter(folder)
    writer.add_file(source, "x-log", title="Sample", description="Sample file.")
    writer.finish(
        trial="t",
        verdict="PASS",
        started_at="2026-12-07T06:00:00Z",
        provenance={"robot": robot},
    )
    assert run.verify_run(folder).manifest["provenance"]["robot"] == robot
    assert_conforms(folder)


# provenance.simulator (results#45)


def _finish_with_provenance(tmp_path, provenance, name="run"):
    source = tmp_path / f"{name}-a.txt"
    source.write_text("a", encoding="utf-8")
    folder = tmp_path / name
    writer = RunWriter(folder)
    writer.add_file(source, "x-log", title="Sample", description="Sample file.")
    writer.finish(
        trial="t",
        verdict="PASS",
        started_at="2026-12-07T06:00:00Z",
        provenance=provenance,
    )
    return folder


@pytest.mark.parametrize(
    "provenance",
    [
        {"simulator": FULL_SIMULATOR},
        {"simulator": {"name": "mock"}},
        {"robot": {"name": "mock"}, "simulator": FULL_SIMULATOR},
    ],
    ids=["full", "name-only", "with-robot"],
)
def test_finish_writes_provenance_simulator_and_round_trips_through_the_store(tmp_path, provenance):
    folder = _finish_with_provenance(tmp_path, provenance)
    written = json.loads((folder / RUN_FILE).read_text(encoding="utf-8"))
    assert written["provenance"] == provenance
    assert schema_errors(written) == []
    assert run.verify_run(folder).manifest["provenance"] == provenance
    assert_conforms(folder)

    results = tmp_path / "results"
    stored = store.save_run(results, folder)
    assert json.loads((stored / RUN_FILE).read_text(encoding="utf-8"))["provenance"] == provenance
    loaded = store.load_run(results, written["id"], tmp_path / "loaded")
    assert (loaded / RUN_FILE).read_bytes() == (folder / RUN_FILE).read_bytes()
    assert run.verify_run(loaded).manifest["provenance"] == provenance
    assert_conforms(results)


def test_finish_without_simulator_writes_no_simulator_key(tmp_path):
    folder = _finish_with_provenance(tmp_path, {"robot": {"name": "mock"}})
    written = json.loads((folder / RUN_FILE).read_text(encoding="utf-8"))
    assert "simulator" not in written["provenance"]
    assert schema_errors(written) == []


@pytest.mark.parametrize(
    "bad_simulator",
    [
        "mock",
        {},
        {"name": "Mock"},
        {"name": "mock\n"},
        {"name": "mock", "version": ""},
        {"name": "mock", "entry_point": 1},
        {"name": "mock", "distribution": ""},
    ],
    ids=[
        "string-instead-of-object",
        "missing-name",
        "uppercase-name",
        "trailing-newline",
        "empty-version",
        "non-string-entry-point",
        "empty-distribution",
    ],
)
def test_finish_refuses_invalid_provenance_simulator_and_writes_nothing(tmp_path, bad_simulator):
    folder = tmp_path / "run"
    with pytest.raises(RunVerificationError, match="provenance/simulator"):
        _finish_with_provenance(tmp_path, {"simulator": bad_simulator})
    assert not (folder / RUN_FILE).exists()


@pytest.mark.parametrize("field", ["title", "description", "size_bytes", "producer"])
def test_schema_rejects_missing_self_describing_artifact_field(run_folder, field):
    manifest = json.loads((run_folder / RUN_FILE).read_text(encoding="utf-8"))
    del manifest["artifacts"][0][field]
    errors = run.schema_errors(manifest)
    assert any(field in e for e in errors), errors


@pytest.mark.parametrize("field", ["title", "description"])
@pytest.mark.parametrize("bad", ["", "   "], ids=["empty", "whitespace"])
def test_schema_rejects_empty_artifact_title_or_description(run_folder, field, bad):
    manifest = json.loads((run_folder / RUN_FILE).read_text(encoding="utf-8"))
    manifest["artifacts"][0][field] = bad
    errors = run.schema_errors(manifest)
    assert any(field in e for e in errors), errors


def test_schema_requires_evaluator_title_and_accepts_description_and_reasons(run_folder):
    manifest = json.loads((run_folder / RUN_FILE).read_text(encoding="utf-8"))
    manifest["evaluators"][0]["description"] = "Checks scenario expectations."
    manifest["evaluators"][0]["reasons"] = ["path-plot.png has no description"]
    assert run.schema_errors(manifest) == []

    del manifest["evaluators"][0]["title"]
    errors = run.schema_errors(manifest)
    assert any("title" in e for e in errors), errors


def test_writer_rejects_empty_title_or_description(tmp_path):
    source = tmp_path / "a.txt"
    source.write_text("a", encoding="utf-8")
    writer = RunWriter(tmp_path / "run")
    with pytest.raises(ValueError, match="title"):
        writer.add_file(source, "file", title="   ", description="Valid.")
    with pytest.raises(ValueError, match="description"):
        writer.add_file(source, "file", title="Valid", description="")


def test_verify_detects_size_bytes_mismatch(run_folder):
    manifest = json.loads((run_folder / RUN_FILE).read_text(encoding="utf-8"))
    manifest["artifacts"][0]["size_bytes"] += 1
    problems = run.verify_manifest(run_folder, manifest)
    assert any("size_bytes mismatch" in p for p in problems), problems


def test_schema_rejects_whitespace_only_evaluator_title(run_folder):
    manifest = json.loads((run_folder / RUN_FILE).read_text(encoding="utf-8"))
    manifest["evaluators"][0]["title"] = "   "
    errors = run.schema_errors(manifest)
    assert any("title" in e for e in errors), errors


def test_verify_rejects_unknown_producer(run_folder):
    manifest = json.loads((run_folder / RUN_FILE).read_text(encoding="utf-8"))
    manifest["artifacts"][0]["producer"] = "typo-evaluator"
    problems = run.verify_manifest(run_folder, manifest)
    assert any("unknown producer" in p and "typo-evaluator" in p for p in problems), problems
