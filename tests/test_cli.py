# SPDX-License-Identifier: Apache-2.0
import json
import shutil

from click.testing import CliRunner

from conftest import GOLDEN_RUN, GOLDEN_RUN_ID
from livingproof_results.cli import results
from livingproof_results.run import schema_text


def _invoke(*args):
    return CliRunner().invoke(results, list(args), catch_exceptions=False)


def test_cli_save_list_files_load_round_trip(tmp_path, run_folder):
    store_dir = tmp_path / "results"
    assert _invoke("init", "--store", str(store_dir)).exit_code == 0
    assert _invoke("verify", str(run_folder)).exit_code == 0
    saved = _invoke("save", str(run_folder), "--store", str(store_dir), "--json")
    assert saved.exit_code == 0, saved.output
    run_id = json.loads(saved.output)["id"]

    listed = json.loads(_invoke("list", "--store", str(store_dir), "--json").output)
    assert [item["id"] for item in listed["items"]] == [run_id]

    files = _invoke("files", run_id, "--store", str(store_dir), "--role", "video", "--json")
    (video,) = json.loads(files.output)
    assert video["path"] == "trials/walk-hallway/video/camera.mp4"

    dest = tmp_path / "loaded"
    assert _invoke("load", run_id, "--store", str(store_dir), "--dest", str(dest)).exit_code == 0
    assert (dest / "run.json").read_bytes() == (run_folder / "run.json").read_bytes()

    shown = json.loads(_invoke("show", run_id, "--store", str(store_dir)).output)
    assert shown["id"] == run_id
    assert _invoke("delete", run_id, "--store", str(store_dir)).exit_code == 0


def test_cli_verify_reports_problems(run_folder):
    (run_folder / "stray.bin").write_bytes(b"x")
    outcome = CliRunner().invoke(results, ["verify", str(run_folder)])
    assert outcome.exit_code != 0
    assert "unlisted file 'stray.bin'" in outcome.output


def test_cli_save_refuses_bad_folder(tmp_path, run_folder):
    (run_folder / "run.json").write_text("{}", encoding="utf-8")
    outcome = CliRunner().invoke(results, ["save", str(run_folder), "--store", str(tmp_path / "s")])
    assert outcome.exit_code != 0
    assert "failed verification" in outcome.output
    assert not (tmp_path / "s").exists()


def test_cli_schema_prints_shipped_schema():
    assert _invoke("schema").output == schema_text()


def test_cli_index_rebuild_and_show(tmp_path):
    store_dir = tmp_path / "results"
    shutil.copytree(GOLDEN_RUN.parents[1], store_dir)
    (store_dir / "index.json").unlink()
    rebuilt = json.loads(_invoke("index", "rebuild", "--store", str(store_dir), "--json").output)
    assert rebuilt["count"] == 1
    shown = json.loads(_invoke("index", "show", "--store", str(store_dir)).output)
    assert shown["items"][0]["manifest"] == f"runs/{GOLDEN_RUN_ID}/run.json"
