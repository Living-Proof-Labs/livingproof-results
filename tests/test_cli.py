# SPDX-License-Identifier: Apache-2.0
import json
from pathlib import Path

from click.testing import CliRunner

from livingproof_results.cli import results

FIXTURE_STORE = Path(__file__).resolve().parents[1] / "fixtures" / "local"
FIXTURE_RUN_ID = "0193a8f0-0000-7000-8000-000000000001"


def test_help_lists_subcommands():
    runner = CliRunner()
    res = runner.invoke(results, ["--help"])
    assert res.exit_code == 0
    for name in ("init", "list", "load", "save", "delete", "path", "index"):
        assert name in res.output


def test_list_fixture_runs():
    runner = CliRunner()
    res = runner.invoke(results, ["list", "--store", str(FIXTURE_STORE)])
    assert res.exit_code == 0, res.output
    assert res.output.splitlines() == [FIXTURE_RUN_ID]


def test_load_fixture_run():
    runner = CliRunner()
    res = runner.invoke(results, ["load", FIXTURE_RUN_ID, "--store", str(FIXTURE_STORE)])
    assert res.exit_code == 0, res.output
    payload = json.loads(res.output)
    assert payload["id"] == FIXTURE_RUN_ID
    assert payload["outcome"] == "PASS"


def test_load_missing_run_fails_cleanly():
    runner = CliRunner()
    res = runner.invoke(results, ["load", "missing-run-id", "--store", str(FIXTURE_STORE)])
    assert res.exit_code != 0
    assert "not found" in res.output


def test_list_missing_store_fails_cleanly(tmp_path):
    runner = CliRunner()
    res = runner.invoke(results, ["list", "--store", str(tmp_path / "absent")])
    assert res.exit_code != 0
    assert "does not exist" in res.output


def test_init_and_save_from_file_and_stdin(tmp_path):
    runner = CliRunner()
    store_dir = tmp_path / "store"
    init_res = runner.invoke(results, ["init", "--store", str(store_dir), "--json"])
    assert init_res.exit_code == 0, init_res.output
    init_data = json.loads(init_res.output)
    assert Path(init_data["store"]) == store_dir
    assert Path(init_data["index"]).is_file()

    input_file = tmp_path / "run.json"
    input_file.write_text(json.dumps({"arbitrary": "value", "count": 42}), encoding="utf-8")
    save_res = runner.invoke(
        results,
        ["save", "run-file", "--store", str(store_dir), "--file", str(input_file)],
    )
    assert save_res.exit_code == 0, save_res.output
    assert Path(save_res.output.strip()).is_file()

    stdin_res = runner.invoke(
        results,
        ["save", "run-stdin", "--store", str(store_dir), "--file", "-", "--json"],
        input=json.dumps({"from": "stdin"}),
    )
    assert stdin_res.exit_code == 0, stdin_res.output
    stdin_data = json.loads(stdin_res.output)
    assert stdin_data["id"] == "run-stdin"
    assert Path(stdin_data["path"]).is_file()

    list_res = runner.invoke(results, ["list", "--store", str(store_dir)])
    assert list_res.exit_code == 0
    assert list_res.output.splitlines() == ["run-file", "run-stdin"]


def test_save_rejects_invalid_json_and_non_object(tmp_path):
    runner = CliRunner()
    store_dir = tmp_path / "store"
    bad_json = runner.invoke(
        results,
        ["save", "bad", "--store", str(store_dir), "--file", "-"],
        input="{not-json",
    )
    assert bad_json.exit_code != 0
    assert "Invalid JSON" in bad_json.output

    non_obj = runner.invoke(
        results,
        ["save", "bad", "--store", str(store_dir), "--file", "-"],
        input="[1, 2, 3]",
    )
    assert non_obj.exit_code != 0
    assert "JSON object" in non_obj.output


def test_list_pagination_and_json_output(tmp_path):
    runner = CliRunner()
    store_dir = tmp_path / "store"
    init_res = runner.invoke(results, ["init", "--store", str(store_dir)])
    assert init_res.exit_code == 0, init_res.output
    for i in range(25):
        run_dir = store_dir / "runs" / f"run-{i:02d}"
        run_dir.mkdir()
        (run_dir / "run.json").write_text("{}", encoding="utf-8")

    default_res = runner.invoke(results, ["list", "--store", str(store_dir), "--json"])
    assert default_res.exit_code == 0, default_res.output
    default_page = json.loads(default_res.output)
    assert len(default_page["items"]) == 20
    assert default_page["total"] == 25
    assert default_page["limit"] == 20
    assert default_page["offset"] == 0
    assert default_page["has_more"] is True
    assert default_page["next_offset"] == 20

    second_res = runner.invoke(
        results,
        ["list", "--store", str(store_dir), "--limit", "10", "--offset", "20", "--json"],
    )
    assert second_res.exit_code == 0, second_res.output
    second_page = json.loads(second_res.output)
    assert second_page["items"] == ["run-20", "run-21", "run-22", "run-23", "run-24"]
    assert second_page["has_more"] is False
    assert second_page["next_offset"] is None

    too_big = runner.invoke(
        results,
        ["list", "--store", str(store_dir), "--limit", "101"],
    )
    assert too_big.exit_code != 0
    assert "between 1 and 100" in too_big.output


def test_path_and_delete_commands(tmp_path):
    runner = CliRunner()
    store_dir = tmp_path / "store"
    runner.invoke(
        results,
        ["save", "r1", "--store", str(store_dir), "--file", "-"],
        input="{}",
    )

    store_path_res = runner.invoke(results, ["path", "--store", str(store_dir)])
    assert store_path_res.exit_code == 0
    assert Path(store_path_res.output.strip()) == store_dir

    run_path_res = runner.invoke(results, ["path", "r1", "--store", str(store_dir)])
    assert run_path_res.exit_code == 0
    assert Path(run_path_res.output.strip()) == store_dir / "runs" / "r1" / "run.json"

    run_dir_res = runner.invoke(results, ["path", "r1", "--dir", "--store", str(store_dir)])
    assert run_dir_res.exit_code == 0
    assert Path(run_dir_res.output.strip()) == store_dir / "runs" / "r1"

    del_res = runner.invoke(results, ["delete", "r1", "--store", str(store_dir), "--json"])
    assert del_res.exit_code == 0
    assert json.loads(del_res.output) == {"deleted": "r1"}

    missing_path = runner.invoke(results, ["path", "r1", "--store", str(store_dir)])
    assert missing_path.exit_code != 0
    assert "not found" in missing_path.output


def test_index_path_rebuild_and_show(tmp_path):
    runner = CliRunner()
    store_dir = tmp_path / "store"
    (store_dir / "runs" / "r1").mkdir(parents=True)
    (store_dir / "runs" / "r1" / "run.json").write_text(
        json.dumps({"id": "r1", "outcome": "PASS"}),
        encoding="utf-8",
    )
    # index.json does not exist yet; index path should build it and return its path
    idx_path_res = runner.invoke(results, ["index", "path", "--store", str(store_dir)])
    assert idx_path_res.exit_code == 0, idx_path_res.output
    idx_path = Path(idx_path_res.output.strip())
    assert idx_path.is_file()
    assert json.loads(idx_path.read_text(encoding="utf-8")) == {
        "runs": [{"id": "r1", "outcome": "PASS"}]
    }

    # Add a second run directly on disk and rebuild
    (store_dir / "runs" / "r2").mkdir(parents=True)
    (store_dir / "runs" / "r2" / "run.json").write_text(
        json.dumps({"id": "r2", "outcome": "FAIL"}),
        encoding="utf-8",
    )
    rebuild_res = runner.invoke(results, ["index", "rebuild", "--store", str(store_dir), "--json"])
    assert rebuild_res.exit_code == 0, rebuild_res.output
    assert json.loads(rebuild_res.output)["count"] == 2

    show_res = runner.invoke(
        results,
        ["index", "show", "--store", str(store_dir), "--limit", "1", "--offset", "1"],
    )
    assert show_res.exit_code == 0, show_res.output
    page = json.loads(show_res.output)
    assert page["total"] == 2
    assert page["items"] == [{"id": "r2", "outcome": "FAIL"}]


def test_save_file_list_files_and_path_file_cli(tmp_path):
    runner = CliRunner()
    store_dir = tmp_path / "store"
    runner.invoke(
        results,
        ["save", "r-media", "--store", str(store_dir), "--file", "-"],
        input="{}",
    )

    video = tmp_path / "walk.mp4"
    video.write_bytes(b"mp4-data")

    save_dir_res = runner.invoke(
        results,
        [
            "save-file",
            "r-media",
            "--store",
            str(store_dir),
            "--source",
            str(video),
            "--dest",
            "media",
            "--dir",
            "--json",
        ],
    )
    assert save_dir_res.exit_code == 0, save_dir_res.output
    saved_meta = json.loads(save_dir_res.output)
    assert saved_meta["relative_path"] == "media/walk.mp4"
    assert Path(saved_meta["path"]).read_bytes() == b"mp4-data"

    list_res = runner.invoke(
        results,
        ["list-files", "r-media", "--store", str(store_dir), "--json"],
    )
    assert list_res.exit_code == 0, list_res.output
    assert json.loads(list_res.output)["items"] == ["media/walk.mp4"]

    path_res = runner.invoke(
        results,
        ["path", "r-media", "--file", "media/walk.mp4", "--store", str(store_dir)],
    )
    assert path_res.exit_code == 0, path_res.output
    assert Path(path_res.output.strip()).read_bytes() == b"mp4-data"

    bad_combo = runner.invoke(
        results,
        ["path", "r-media", "--dir", "--file", "media/walk.mp4", "--store", str(store_dir)],
    )
    assert bad_combo.exit_code != 0

    run_idx_path = runner.invoke(
        results,
        ["index", "path", "r-media", "--store", str(store_dir)],
    )
    assert run_idx_path.exit_code == 0, run_idx_path.output
    assert Path(run_idx_path.output.strip()) == store_dir / "runs" / "r-media" / "index.json"

    run_idx_show = runner.invoke(
        results,
        ["index", "show", "r-media", "--store", str(store_dir)],
    )
    assert run_idx_show.exit_code == 0, run_idx_show.output
    assert json.loads(run_idx_show.output) == {
        "id": "r-media",
        "run": "run.json",
        "files": ["media/walk.mp4"],
    }
