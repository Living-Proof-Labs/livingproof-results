# SPDX-License-Identifier: Apache-2.0
import json

import pytest

from livingproof_results import store


def test_save_run_writes_file_and_rebuilds_index(tmp_path):
    run_id = "0193a8f0-0000-7000-8000-000000000002"
    payload = {
        "id": run_id,
        "timestamp": "2026-12-07T06:10:00Z",
        "scenario": "stair-climb",
        "outcome": "FAIL",
    }
    written = store.save_run(tmp_path, run_id, payload)
    assert written == tmp_path / "runs" / run_id / "run.json"
    assert store.run_dir(tmp_path, run_id, must_exist=True) == tmp_path / "runs" / run_id
    assert store.list_runs(tmp_path) == [run_id]
    assert store.load_run(tmp_path, run_id) == payload

    index = json.loads((tmp_path / "index.json").read_text(encoding="utf-8"))
    assert index == {
        "runs": [
            {
                "id": run_id,
                "timestamp": "2026-12-07T06:10:00Z",
                "scenario": "stair-climb",
                "outcome": "FAIL",
            }
        ]
    }


@pytest.mark.parametrize("bad_id", ["", "../escape", "a/b", "a\\b"])
def test_rejects_unsafe_run_ids(tmp_path, bad_id):
    with pytest.raises(ValueError, match="Invalid run ID"):
        store.load_run(tmp_path, bad_id)


def test_pagination_constants():
    assert store.DEFAULT_PAGE_LIMIT == 20
    assert store.MAX_PAGE_LIMIT == 100


def test_list_runs_pagination_and_full_index_rebuild(tmp_path):
    store.init_store(tmp_path)
    runs_dir = tmp_path / "runs"
    for i in range(105):
        run_id = f"run-{i:03d}"
        (runs_dir / run_id).mkdir(parents=True)
        (runs_dir / run_id / "run.json").write_text(
            json.dumps({"id": run_id, "seq": i}),
            encoding="utf-8",
        )

    default_page = store.list_runs_page(tmp_path)
    assert len(default_page.items) == 20
    assert default_page.items[0] == "run-000"
    assert default_page.items[-1] == "run-019"
    assert default_page.total == 105
    assert default_page.limit == 20
    assert default_page.offset == 0
    assert default_page.has_more is True
    assert default_page.next_offset == 20

    max_page = store.list_runs_page(tmp_path, limit=store.MAX_PAGE_LIMIT, offset=100)
    assert len(max_page.items) == 5
    assert max_page.items == ["run-100", "run-101", "run-102", "run-103", "run-104"]
    assert max_page.has_more is False
    assert max_page.next_offset is None
    assert max_page.to_dict()["total"] == 105

    assert store.list_runs(tmp_path, limit=3, offset=10) == ["run-010", "run-011", "run-012"]

    rebuilt = store.rebuild_index(tmp_path)
    assert rebuilt == tmp_path / "index.json"
    index_data = store.load_index(tmp_path)
    assert len(index_data["runs"]) == 105

    index_page = store.list_index_page(tmp_path, limit=10, offset=95)
    assert len(index_page.items) == 10
    assert index_page.items[0]["id"] == "run-095"
    assert index_page.has_more is False


@pytest.mark.parametrize(
    ("limit", "offset"),
    [
        (0, 0),
        (-1, 0),
        (store.MAX_PAGE_LIMIT + 1, 0),
        (True, 0),
        (10, -1),
        (10, False),
    ],
)
def test_rejects_invalid_pagination(tmp_path, limit, offset):
    store.init_store(tmp_path)
    with pytest.raises((ValueError, TypeError)):
        store.list_runs_page(tmp_path, limit=limit, offset=offset)


def test_init_store_is_idempotent_and_preserves_existing_runs(tmp_path):
    store.save_run(tmp_path, "run-1", {"custom": {"nested": [1, 2, 3]}})
    store.init_store(tmp_path)
    assert store.load_run(tmp_path, "run-1") == {"custom": {"nested": [1, 2, 3]}}
    assert (tmp_path / "index.json").is_file()


def test_ensure_index_rebuilds_when_missing(tmp_path):
    store.save_run(tmp_path, "run-a", {})
    index_file = store.index_path(tmp_path)
    index_file.unlink()
    assert not index_file.exists()

    ensured = store.ensure_index(tmp_path)
    assert ensured == index_file
    assert index_file.is_file()
    assert store.load_index(tmp_path) == {"runs": [{"id": "run-a"}]}


def test_load_index_without_rebuild_raises_when_missing(tmp_path):
    store.init_store(tmp_path)
    store.index_path(tmp_path).unlink()
    with pytest.raises(FileNotFoundError, match="Index file does not exist"):
        store.load_index(tmp_path, rebuild_if_missing=False)


def test_delete_run_and_run_exists(tmp_path):
    store.save_run(tmp_path, "run-del", {"ok": True})
    (store.run_dir(tmp_path, "run-del") / "evidence.log").write_text("log", encoding="utf-8")
    assert store.run_exists(tmp_path, "run-del") is True
    assert store.run_path(tmp_path, "run-del", must_exist=True).is_file()

    store.delete_run(tmp_path, "run-del")
    assert store.run_exists(tmp_path, "run-del") is False
    assert not store.run_dir(tmp_path, "run-del").exists()
    assert store.list_runs(tmp_path) == []
    assert store.load_index(tmp_path) == {"runs": []}

    with pytest.raises(FileNotFoundError, match="was not found"):
        store.delete_run(tmp_path, "run-del")


def test_save_run_rejects_non_object_payload(tmp_path):
    with pytest.raises(TypeError, match="JSON object"):
        store.save_run(tmp_path, "bad-payload", ["not", "an", "object"])  # type: ignore[arg-type]


def test_load_run_rejects_non_object_json(tmp_path):
    store.init_store(tmp_path)
    (tmp_path / "runs" / "arr").mkdir()
    (tmp_path / "runs" / "arr" / "run.json").write_text("[1, 2, 3]", encoding="utf-8")
    with pytest.raises(TypeError, match="Expected a JSON object"):
        store.load_run(tmp_path, "arr")


def test_save_file_supports_root_folder_trailing_slash_dir_flag_and_explicit_path(tmp_path):
    store_dir = tmp_path / "store"
    store.save_run(store_dir, "run-media", {"id": "run-media"})

    src_video = tmp_path / "clip.mp4"
    src_video.write_bytes(b"\x00\x01\x02video")
    src_log = tmp_path / "telemetry.mcap"
    src_log.write_bytes(b"mcap-bytes")

    # 1. Default (dest=None): saved at <run_dir>/<source.name>
    root_saved = store.save_file(store_dir, "run-media", src_video)
    assert root_saved == store_dir / "runs" / "run-media" / "clip.mp4"
    assert root_saved.read_bytes() == b"\x00\x01\x02video"

    # 2. Trailing slash: treated as relative folder
    folder_saved = store.save_file(store_dir, "run-media", src_video, "media/")
    assert folder_saved == store_dir / "runs" / "run-media" / "media" / "clip.mp4"

    # 3. Existing directory without trailing slash: treated as folder
    existing_dir_saved = store.save_file(store_dir, "run-media", src_log, "media")
    assert existing_dir_saved == store_dir / "runs" / "run-media" / "media" / "telemetry.mcap"

    # 4. dest_is_dir=True: creates folder and saves with source filename
    flag_dir_saved = store.save_file(
        store_dir,
        "run-media",
        src_log,
        "logs/raw",
        dest_is_dir=True,
    )
    assert flag_dir_saved == store_dir / "runs" / "run-media" / "logs" / "raw" / "telemetry.mcap"

    # 5. Explicit relative file path (renaming)
    explicit_saved = store.save_file(
        store_dir,
        "run-media",
        src_video,
        "thumbnails/preview.mp4",
    )
    assert explicit_saved == store_dir / "runs" / "run-media" / "thumbnails" / "preview.mp4"

    assert store.list_run_files(store_dir, "run-media") == [
        "clip.mp4",
        "logs/raw/telemetry.mcap",
        "media/clip.mp4",
        "media/telemetry.mcap",
        "thumbnails/preview.mp4",
    ]
    assert (
        store.file_path(store_dir, "run-media", "media/clip.mp4", must_exist=True) == folder_saved
    )


@pytest.mark.parametrize(
    "bad_dest",
    [
        "/abs/path.bin",
        "../escape.bin",
        "a/../../escape.bin",
        "win\\path.bin",
        "run.json",
    ],
)
def test_save_file_rejects_unsafe_or_reserved_paths(tmp_path, bad_dest):
    store_dir = tmp_path / "store"
    store.save_run(store_dir, "run-safe", {"id": "run-safe"})
    src = tmp_path / "data.bin"
    src.write_bytes(b"123")
    with pytest.raises(ValueError):
        store.save_file(store_dir, "run-safe", src, bad_dest)


def test_list_run_files_pagination(tmp_path):
    store_dir = tmp_path / "store"
    store.save_run(store_dir, "run-files", {"id": "run-files"})
    src = tmp_path / "item.bin"
    src.write_bytes(b"x")
    for i in range(25):
        store.save_file(store_dir, "run-files", src, f"blobs/f-{i:02d}.bin")

    page1 = store.list_run_files_page(store_dir, "run-files")
    assert len(page1.items) == 20
    assert page1.total == 25
    assert page1.has_more is True
    assert page1.next_offset == 20

    page2 = store.list_run_files_page(store_dir, "run-files", limit=10, offset=20)
    assert len(page2.items) == 5
    assert page2.has_more is False


def test_per_run_index_is_maintained_and_rebuildable(tmp_path):
    store_dir = tmp_path / "store"
    store.save_run(store_dir, "run-idx", {"id": "run-idx"})
    run_idx_file = store.run_index_path(store_dir, "run-idx", must_exist=True)
    assert json.loads(run_idx_file.read_text(encoding="utf-8")) == {
        "id": "run-idx",
        "run": "run.json",
        "files": [],
    }

    media = tmp_path / "cam.mp4"
    media.write_bytes(b"video")
    store.save_file(store_dir, "run-idx", media, "media/cam.mp4")
    assert store.load_run_index(store_dir, "run-idx") == {
        "id": "run-idx",
        "run": "run.json",
        "files": ["media/cam.mp4"],
    }

    run_idx_file.unlink()
    ensured = store.ensure_run_index(store_dir, "run-idx")
    assert ensured == run_idx_file
    assert ensured.is_file()
    assert issubclass(store.StoreUnavailableError, RuntimeError)
