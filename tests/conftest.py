# SPDX-License-Identifier: Apache-2.0
from pathlib import Path

import pytest

from livingproof_results import RunWriter

ROOT = Path(__file__).resolve().parents[1]
FIXTURE_STORE = ROOT / "fixtures" / "local"
GOLDEN_RUN_ID = "0193a8f0-0000-7000-8000-000000000001"
GOLDEN_RUN = FIXTURE_STORE / "runs" / GOLDEN_RUN_ID


def build_run(base: Path, *, name: str = "run", run_id: str | None = None) -> Path:
    """Write a small valid run folder through the writer and return it."""
    sources = base / f"{name}-sources"
    sources.mkdir(parents=True)
    (sources / "walk-hallway.json").write_text('{"verdict": "PASS"}\n', encoding="utf-8")
    (sources / "camera.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42fake-video")
    (sources / "thermal.bin").write_bytes(bytes(range(256)))
    folder = base / name
    writer = RunWriter(folder, run_id=run_id)
    result = writer.add_file(
        sources / "walk-hallway.json",
        "evaluator-result",
        evaluator="scenario",
        trial="walk-hallway",
    )
    writer.add_file(sources / "camera.mp4", "video", trial="walk-hallway")
    writer.add_file(sources / "thermal.bin", "x-thermal-frames", evaluator="thermal")
    writer.add_evaluator("scenario", version="1.2.3", verdict="PASS", artifacts=[result])
    writer.finish(
        trial="walk-hallway",
        verdict="PASS",
        started_at="2026-12-07T06:00:00Z",
        provenance={"robot": "fixture-bot"},
    )
    return folder


@pytest.fixture
def run_folder(tmp_path: Path) -> Path:
    return build_run(tmp_path)
