# SPDX-License-Identifier: Apache-2.0
from pathlib import Path

import pytest

from livingproof_results import GOLDEN_RUN_ID, RunWriter

ROOT = Path(__file__).resolve().parents[1]
# The golden results folder that ships in the package (read-only in tests; copy before editing).
GOLDEN_STORE = ROOT / "src" / "livingproof_results" / "golden"
GOLDEN_RUN = GOLDEN_STORE / "runs" / GOLDEN_RUN_ID
# v2.4.0 golden run, the last release before provenance.robot became an object.
LEGACY_GOLDEN_RUN = ROOT / "tests" / "fixtures" / "legacy-golden-run"
# The provenance.simulator a verifier records for the mock simulator (results#45).
FULL_SIMULATOR = {
    "name": "mock",
    "distribution": "livingproof-sim",
    "version": "1.2.0",
    "entry_point": "livingproof_sim.contract:FakeSimulator",
}


def build_run(base: Path, *, name: str = "run", run_id: str | None = None) -> Path:
    """Write a small valid run folder through the writer and return it."""
    sources = base / f"{name}-sources"
    sources.mkdir(parents=True)
    (sources / "walk-hallway.json").write_text('{"verdict": "PASS"}\n', encoding="utf-8")
    (sources / "camera.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42fake-video")
    (sources / "thermal.bin").write_bytes(bytes(range(256)))
    folder = base / name
    writer = RunWriter(folder, run_id=run_id)
    writer.add_file(
        sources / "walk-hallway.json",
        "evaluator-result",
        title="Scenario result",
        description="Result of the scenario evaluator.",
        producer="scenario",
    )
    writer.add_file(
        sources / "camera.mp4",
        "video",
        title="Screencast",
        description="Video recording of the trial.",
        producer="verifier",
    )
    writer.add_file(
        sources / "thermal.bin",
        "x-thermal-frames",
        title="Thermal frames",
        description="Raw thermal frames from the sensor.",
        producer="thermal",
    )
    writer.add_evaluator("scenario", title="Scenario", version="1.2.3", verdict="PASS")
    writer.add_evaluator("thermal", title="Thermal", version="1.0.0", verdict="PASS")
    writer.finish(
        trial="walk-hallway",
        verdict="PASS",
        started_at="2026-12-07T06:00:00Z",
        provenance={"robot": {"name": "fixture-bot"}},
    )
    return folder


@pytest.fixture
def run_folder(tmp_path: Path) -> Path:
    return build_run(tmp_path)
