# SPDX-License-Identifier: Apache-2.0
import json
import os

import pytest

from livingproof_results import open_run
from livingproof_results.run import RUN_FILE, resolve_in_folder, schema_errors


def test_unknown_role_validates_and_is_found(run_folder):
    manifest = json.loads((run_folder / RUN_FILE).read_text(encoding="utf-8"))
    assert schema_errors(manifest) == []
    found = open_run(run_folder).verify().find(role="x-thermal-frames")
    assert [a.path for a in found] == ["evaluators/thermal/x-thermal-frames/thermal.bin"]


def test_find_by_role_evaluator_and_trial(run_folder):
    reader = open_run(run_folder)
    assert [a.role for a in reader.find(evaluator="scenario")] == ["evaluator-result"]
    assert [a.role for a in reader.find(trial="walk-hallway")] == ["evaluator-result", "video"]
    assert [a.role for a in reader.find(role="video", trial="walk-hallway")] == ["video"]
    assert reader.find(role="video", evaluator="scenario") == []
    (result,) = reader.find(role="evaluator-result", evaluator="scenario", trial="walk-hallway")
    assert reader.path(result) == run_folder / "evaluators" / "scenario" / "walk-hallway.json"
    assert reader.path(result.id).read_text(encoding="utf-8") == '{"verdict": "PASS"}\n'


@pytest.mark.parametrize(
    "relative",
    [
        "/etc/passwd",
        "../outside.txt",
        "a/../../outside.txt",
        "a/../b.txt",
        "a\\b.txt",
        "",
        "a//b",
        "./a",
    ],
)
def test_path_resolution_refuses_unsafe_paths(tmp_path, relative):
    with pytest.raises(ValueError):
        resolve_in_folder(tmp_path, relative)


def test_path_resolution_refuses_symlink_escape(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("s", encoding="utf-8")
    folder = tmp_path / "run"
    folder.mkdir()
    os.symlink(outside, folder / "link")
    with pytest.raises(ValueError, match="escapes"):
        resolve_in_folder(folder, "link/secret.txt")
    os.symlink(outside / "secret.txt", folder / "file-link.txt")
    with pytest.raises(ValueError, match="escapes"):
        resolve_in_folder(folder, "file-link.txt")


def test_reader_refuses_unsafe_path_from_run_json(run_folder):
    manifest = json.loads((run_folder / RUN_FILE).read_text(encoding="utf-8"))
    manifest["artifacts"][0]["path"] = "../escape.json"
    (run_folder / RUN_FILE).write_text(json.dumps(manifest), encoding="utf-8")
    reader = open_run(run_folder)
    with pytest.raises(ValueError):
        reader.path(reader.artifacts[0])
