# SPDX-License-Identifier: Apache-2.0
"""File and CLI integration tests for livingproof-results."""

import json
import subprocess
import sys
from pathlib import Path

from livingproof_results import DEFAULT_PAGE_LIMIT, MAX_PAGE_LIMIT


def _cli_bin() -> str:
    candidate = Path(sys.executable).with_name("livingproof-results")
    assert candidate.is_file(), f"Expected installed CLI script at {candidate}"
    return str(candidate)


def _run_cli(*args: str, stdin_text: str | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [_cli_bin(), *args],
        input=stdin_text,
        capture_output=True,
        text=True,
        check=False,
    )


def test_end_to_end_cli_lifecycle_and_non_cli_consumer(tmp_path):
    store_dir = tmp_path / "results-store"

    init_proc = _run_cli("init", "--store", str(store_dir))
    assert init_proc.returncode == 0, init_proc.stderr
    assert Path(init_proc.stdout.strip()) == store_dir

    total_runs = 125
    for i in range(total_runs):
        run_id = f"run-{i:03d}"
        if i % 3 == 0:
            payload = {"id": run_id, "scenario": "hallway", "outcome": "PASS"}
        elif i % 3 == 1:
            payload = {"sensor": "imu", "nested": {"seq": i, "tags": ["a", "b"]}}
        else:
            payload = {}
        save_proc = _run_cli(
            "save",
            run_id,
            "--store",
            str(store_dir),
            "--file",
            "-",
            stdin_text=json.dumps(payload),
        )
        assert save_proc.returncode == 0, save_proc.stderr
        assert Path(save_proc.stdout.strip()).is_file()

    # Default pagination: 20 items
    page1_proc = _run_cli("list", "--store", str(store_dir), "--json")
    assert page1_proc.returncode == 0, page1_proc.stderr
    page1 = json.loads(page1_proc.stdout)
    assert len(page1["items"]) == DEFAULT_PAGE_LIMIT
    assert page1["total"] == total_runs
    assert page1["has_more"] is True
    assert page1["next_offset"] == DEFAULT_PAGE_LIMIT

    # Max pagination: 100 items, then remaining 25
    max_proc = _run_cli(
        "list",
        "--store",
        str(store_dir),
        "--limit",
        str(MAX_PAGE_LIMIT),
        "--offset",
        "0",
        "--json",
    )
    assert max_proc.returncode == 0, max_proc.stderr
    max_page = json.loads(max_proc.stdout)
    assert len(max_page["items"]) == MAX_PAGE_LIMIT
    assert max_page["next_offset"] == MAX_PAGE_LIMIT

    tail_proc = _run_cli(
        "list",
        "--store",
        str(store_dir),
        "--limit",
        str(MAX_PAGE_LIMIT),
        "--offset",
        str(MAX_PAGE_LIMIT),
        "--json",
    )
    assert tail_proc.returncode == 0, tail_proc.stderr
    tail_page = json.loads(tail_proc.stdout)
    assert len(tail_page["items"]) == 25
    assert tail_page["has_more"] is False
    assert tail_page["next_offset"] is None

    # Exceeding MAX_PAGE_LIMIT fails cleanly
    over_proc = _run_cli(
        "list",
        "--store",
        str(store_dir),
        "--limit",
        str(MAX_PAGE_LIMIT + 1),
    )
    assert over_proc.returncode != 0

    # Non-CLI consumer workflow: even if index.json is deleted, `index path` rebuilds
    # it and returns a path that a non-CLI consumer can read directly from disk.
    (store_dir / "index.json").unlink()
    idx_path_proc = _run_cli("index", "path", "--store", str(store_dir))
    assert idx_path_proc.returncode == 0, idx_path_proc.stderr
    idx_path = Path(idx_path_proc.stdout.strip())
    assert idx_path.is_file()
    index_payload = json.loads(idx_path.read_text(encoding="utf-8"))
    assert len(index_payload["runs"]) == total_runs

    # Non-CLI consumer reads a run file directly using `results path <run_id>`
    run_path_proc = _run_cli("path", "run-001", "--store", str(store_dir))
    assert run_path_proc.returncode == 0, run_path_proc.stderr
    run_file = Path(run_path_proc.stdout.strip())
    assert json.loads(run_file.read_text(encoding="utf-8")) == {
        "sensor": "imu",
        "nested": {"seq": 1, "tags": ["a", "b"]},
    }

    # Delete a run and verify index.json on disk is updated
    del_proc = _run_cli("delete", "run-001", "--store", str(store_dir))
    assert del_proc.returncode == 0, del_proc.stderr
    updated_index = json.loads(idx_path.read_text(encoding="utf-8"))
    assert len(updated_index["runs"]) == total_runs - 1
    assert all(entry["id"] != "run-001" for entry in updated_index["runs"])

    # External file drop into runs/<id>/run.json followed by `index rebuild`
    ext_dir = store_dir / "runs" / "external-run"
    ext_dir.mkdir(parents=True)
    (ext_dir / "run.json").write_text(
        json.dumps({"external": True}),
        encoding="utf-8",
    )
    rebuild_proc = _run_cli("index", "rebuild", "--store", str(store_dir), "--json")
    assert rebuild_proc.returncode == 0, rebuild_proc.stderr
    assert json.loads(rebuild_proc.stdout)["count"] == total_runs

    # Store binary media & log files in subpaths of a run folder and read directly
    media_src = tmp_path / "camera.mp4"
    media_src.write_bytes(b"\x00\xffvideo-bytes")
    save_media = _run_cli(
        "save-file",
        "external-run",
        "--store",
        str(store_dir),
        "--source",
        str(media_src),
        "--dest",
        "media/",
    )
    assert save_media.returncode == 0, save_media.stderr

    files_proc = _run_cli("list-files", "external-run", "--store", str(store_dir))
    assert files_proc.returncode == 0, files_proc.stderr
    assert files_proc.stdout.splitlines() == ["media/camera.mp4"]

    media_path_proc = _run_cli(
        "path",
        "external-run",
        "--file",
        "media/camera.mp4",
        "--store",
        str(store_dir),
    )
    assert media_path_proc.returncode == 0, media_path_proc.stderr
    assert Path(media_path_proc.stdout.strip()).read_bytes() == b"\x00\xffvideo-bytes"
