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
    assert written == tmp_path / "runs" / f"{run_id}.json"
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
