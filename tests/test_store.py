# SPDX-License-Identifier: Apache-2.0
import json
import shutil
from pathlib import Path

import pytest

from conftest import GOLDEN_RUN_ID, GOLDEN_STORE, build_run
from livingproof_results import RunVerificationError, store
from livingproof_results.run import RUN_FILE


def _tree(root: Path) -> dict[str, bytes]:
    if not root.exists():
        return {}
    return {
        p.relative_to(root).as_posix(): (p.read_bytes() if p.is_file() else b"<dir>")
        for p in sorted(root.rglob("*"))
    }


def _run_id(folder: Path) -> str:
    return json.loads((folder / RUN_FILE).read_text(encoding="utf-8"))["id"]


def test_save_run_stores_whole_folder_under_runs_id(tmp_path, run_folder):
    results = tmp_path / "results"
    stored = store.save_run(results, run_folder)
    run_id = _run_id(run_folder)
    assert stored == results / "runs" / run_id
    assert _tree(stored) == _tree(run_folder)
    assert store.open_stored_run(results, run_id).verify().id == run_id


@pytest.mark.parametrize("existing_store", [False, True])
def test_save_run_refuses_failing_folder_and_leaves_store_unchanged(
    tmp_path, run_folder, existing_store
):
    results = tmp_path / "results"
    if existing_store:
        store.save_run(results, build_run(tmp_path, name="other"))
    before = _tree(results)
    (run_folder / "evaluators" / "scenario" / "walk-hallway.json").write_text("tampered", "utf-8")
    with pytest.raises(RunVerificationError, match="sha256 mismatch"):
        store.save_run(results, run_folder)
    assert _tree(results) == before


def test_save_run_reverifies_the_copy_before_it_lands(tmp_path, run_folder, monkeypatch):
    results = tmp_path / "results"
    store.init_store(results)
    before = _tree(results)
    real_copy = store._copy_run_tree

    def corrupting_copy(source, target):
        real_copy(source, target)
        (target / "evaluators" / "scenario" / "walk-hallway.json").write_text("torn", "utf-8")

    monkeypatch.setattr(store, "_copy_run_tree", corrupting_copy)
    with pytest.raises(RunVerificationError, match="sha256 mismatch"):
        store.save_run(results, run_folder)
    assert _tree(results) == before


def test_save_run_refuses_folder_without_run_json(tmp_path):
    results = tmp_path / "results"
    (tmp_path / "half").mkdir()
    (tmp_path / "half" / "a.txt").write_text("a", encoding="utf-8")
    with pytest.raises(RunVerificationError):
        store.save_run(results, tmp_path / "half")
    assert not results.exists()


def test_save_run_is_idempotent_and_refuses_a_different_run_with_same_id(tmp_path, run_folder):
    results = tmp_path / "results"
    store.save_run(results, run_folder)
    before = _tree(results)
    store.save_run(results, run_folder)
    assert _tree(results) == before
    clash = tmp_path / "clash"
    shutil.copytree(run_folder, clash)
    manifest = json.loads((clash / RUN_FILE).read_text(encoding="utf-8"))
    manifest["verdict"] = "FAIL"
    (clash / RUN_FILE).write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(FileExistsError):
        store.save_run(results, clash)
    assert _tree(results) == before


def test_load_run_round_trips_whole_folder_byte_for_byte(tmp_path, run_folder):
    results = tmp_path / "results"
    store.save_run(results, run_folder)
    dest = tmp_path / "elsewhere" / "copy"
    assert store.load_run(results, _run_id(run_folder), dest) == dest
    assert _tree(dest) == _tree(run_folder)
    empty = tmp_path / "empty"
    empty.mkdir()
    store.load_run(results, _run_id(run_folder), empty)
    assert _tree(empty) == _tree(run_folder)


def test_load_run_refuses_non_empty_dest_and_tampered_store(tmp_path, run_folder):
    results = tmp_path / "results"
    stored = store.save_run(results, run_folder)
    busy = tmp_path / "busy"
    busy.mkdir()
    (busy / "keep.txt").write_text("k", encoding="utf-8")
    with pytest.raises(FileExistsError):
        store.load_run(results, stored.name, busy)
    (stored / "trials" / "walk-hallway" / "video" / "camera.mp4").write_bytes(b"changed")
    with pytest.raises(RunVerificationError):
        store.load_run(results, stored.name, tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_index_rebuilds_from_run_json_alone(tmp_path):
    results = tmp_path / "results"
    first = build_run(tmp_path, name="a")
    second = build_run(tmp_path, name="b")
    store.save_run(results, first)
    store.save_run(results, second)
    expected = sorted([_run_id(first), _run_id(second)])

    index = json.loads((results / "index.json").read_text(encoding="utf-8"))
    assert [entry["id"] for entry in index["runs"]] == expected
    for entry in index["runs"]:
        assert entry == {
            "id": entry["id"],
            "verdict": "PASS",
            "trial": {"name": "walk-hallway"},
            "started_at": "2026-12-07T06:00:00Z",
            "manifest": f"runs/{entry['id']}/run.json",
        }
        assert (results / entry["manifest"]).is_file()

    (results / "index.json").unlink()
    assert store.list_runs(results) == index["runs"]
    assert json.loads((results / "index.json").read_text(encoding="utf-8")) == index


def test_index_summary_keys_match_contract():
    assert store.INDEX_SUMMARY_KEYS == ("verdict", "trial", "started_at")


def test_golden_store_index_is_derived():
    expected = json.loads((GOLDEN_STORE / "index.json").read_text(encoding="utf-8"))
    entries = [store.index_entry(GOLDEN_STORE, rid) for rid in store._all_run_ids(GOLDEN_STORE)]
    assert {"runs": entries} == expected
    assert [e["id"] for e in expected["runs"]] == [GOLDEN_RUN_ID]


def test_list_runs_pagination(tmp_path):
    results = tmp_path / "results"
    for i in range(3):
        store.save_run(results, build_run(tmp_path, name=f"r{i}"))
    page = store.list_runs_page(results, limit=2)
    assert (len(page.items), page.total, page.has_more, page.next_offset) == (2, 3, True, 2)
    assert len(store.list_runs(results, limit=2, offset=2)) == 1


@pytest.mark.parametrize(
    ("limit", "offset"),
    [(0, 0), (-1, 0), (store.MAX_PAGE_LIMIT + 1, 0), (True, 0), (10, -1), (10, False)],
)
def test_rejects_invalid_pagination(tmp_path, limit, offset):
    store.init_store(tmp_path)
    with pytest.raises((ValueError, TypeError)):
        store.list_runs_page(tmp_path, limit=limit, offset=offset)


@pytest.mark.parametrize("bad_id", ["", "../escape", "a/b", "a\\b", ".incoming-x"])
def test_rejects_unsafe_run_ids(tmp_path, bad_id):
    with pytest.raises(ValueError, match="Invalid run ID"):
        store.load_run(tmp_path, bad_id, tmp_path / "out")


def test_delete_run_updates_index(tmp_path, run_folder):
    results = tmp_path / "results"
    stored = store.save_run(results, run_folder)
    store.delete_run(results, stored.name)
    assert store.list_runs(results) == []
    assert not stored.exists()


def test_init_store_is_idempotent_and_preserves_runs(tmp_path, run_folder):
    results = tmp_path / "results"
    stored = store.save_run(results, run_folder)
    store.init_store(results)
    assert [e["id"] for e in store.list_runs(results)] == [stored.name]


def test_corrupt_run_json_is_skipped_with_a_warning(tmp_path):
    results = tmp_path / "results"
    good = store.save_run(results, build_run(tmp_path, name="good"))
    bad = store.save_run(results, build_run(tmp_path, name="bad"))
    (bad / RUN_FILE).write_text("{not json", encoding="utf-8")
    (results / "index.json").unlink()

    with pytest.warns(store.CorruptRunWarning, match=bad.name):
        entries = store.list_runs(results)
    assert [entry["id"] for entry in entries] == [good.name]

    (bad / RUN_FILE).write_text("[1, 2]", encoding="utf-8")
    with pytest.warns(store.CorruptRunWarning, match=bad.name):
        store.rebuild_index(results)
    index = json.loads((results / "index.json").read_text(encoding="utf-8"))
    assert [entry["id"] for entry in index["runs"]] == [good.name]


def test_corrupt_run_warnings_point_at_the_caller(tmp_path):
    results = tmp_path / "results"
    store.save_run(results, build_run(tmp_path, name="good"))
    bad = store.save_run(results, build_run(tmp_path, name="bad"))
    (bad / RUN_FILE).write_text("{not json", encoding="utf-8")
    with pytest.warns(store.CorruptRunWarning) as derived:
        store.derived_index(results)
    with pytest.warns(store.CorruptRunWarning) as rebuilt:
        store.rebuild_index(results)
    assert [w.filename for w in (*derived, *rebuilt)] == [__file__, __file__]


def test_load_run_keeps_empty_directories(tmp_path, run_folder):
    (run_folder / "empty" / "nested").mkdir(parents=True)
    results = tmp_path / "results"
    stored = store.save_run(results, run_folder)
    assert (stored / "empty" / "nested").is_dir()
    dest = tmp_path / "copy"
    store.load_run(results, stored.name, dest)
    assert _tree(dest) == _tree(run_folder)
    assert (dest / "empty" / "nested").is_dir()


def test_failed_first_save_leaves_no_runs_directory(tmp_path, run_folder, monkeypatch):
    def failing_copy(source, target):
        raise OSError("disk full")

    monkeypatch.setattr(store, "_copy_run_tree", failing_copy)
    fresh = tmp_path / "fresh-store"
    with pytest.raises(OSError, match="disk full"):
        store.save_run(fresh, run_folder)
    assert not fresh.exists()

    existing = tmp_path / "existing-store"
    existing.mkdir()
    with pytest.raises(OSError, match="disk full"):
        store.save_run(existing, run_folder)
    assert existing.is_dir()
    assert not (existing / "runs").exists()
