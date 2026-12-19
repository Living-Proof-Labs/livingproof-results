# SPDX-License-Identifier: Apache-2.0
"""Optional preconditions and UNSUPPORTED verdict for pre-trial exits (livingproof-verifier#152)."""

import json
from pathlib import Path

import pytest

from conftest import GOLDEN_RUN
from livingproof_results import RunVerificationError, RunWriter, load_schema, verify_run
from livingproof_results.run import schema_errors


def _golden() -> dict:
    return json.loads((GOLDEN_RUN / "run.json").read_text(encoding="utf-8"))


def test_unsupported_verdict_is_accepted_on_run():
    manifest = _golden()
    manifest["verdict"] = "UNSUPPORTED"
    manifest["preconditions"] = [
        {
            "name": "scenario_supported",
            "met": False,
            "detail": "walk-hallway-backward-return is not named by the robot manifest scenarios",
        }
    ]
    assert schema_errors(manifest) == []


def test_unsupported_verdict_is_rejected_for_automated_verdict():
    manifest = _golden()
    manifest["automated_verdict"] = "UNSUPPORTED"
    problems = schema_errors(manifest)
    assert any(p.startswith("schema: automated_verdict") for p in problems)


def test_unsupported_verdict_is_rejected_for_grading_evaluator():
    manifest = _golden()
    manifest["evaluators"].append(
        {
            "id": "human-review-1",
            "title": "Review",
            "version": "1.0.0",
            "participation": "grading",
            "verdict": "UNSUPPORTED",
        }
    )
    problems = schema_errors(manifest)
    assert any(p.startswith("schema: evaluators/1") for p in problems)


@pytest.mark.parametrize(
    "preconditions",
    [
        [],
        [{"name": "scenario_supported", "met": False}],
        [{"name": "scenario_supported", "met": True, "required": True}],
        [
            {
                "name": "scenario_supported",
                "met": False,
                "required": True,
                "detail": "not listed in robot manifest scenarios",
            }
        ],
    ],
)
def test_preconditions_accepts_valid_entries(preconditions: list[dict]):
    manifest = _golden()
    manifest["preconditions"] = preconditions
    assert schema_errors(manifest) == []


@pytest.mark.parametrize(
    "bad",
    [
        "scenario_supported",
        {},
        [{"name": "scenario_supported"}],
        [{"met": False}],
        [{"name": "", "met": False}],
        [{"name": "   ", "met": False}],
        [{"name": "scenario_supported", "met": "false"}],
        [{"name": "scenario_supported", "met": False, "required": "true"}],
        [{"name": "scenario_supported", "met": False, "detail": ""}],
        [{"name": "scenario_supported", "met": False, "detail": "   "}],
        [{"name": "scenario_supported", "met": False, "extra": 1}],
        ["not-an-object"],
    ],
)
def test_preconditions_rejects_invalid_values(bad):
    manifest = _golden()
    manifest["preconditions"] = bad
    problems = schema_errors(manifest)
    assert any(p.startswith("schema: preconditions") for p in problems)


def test_writer_records_unsupported_run_with_preconditions_and_no_evaluators(tmp_path: Path):
    folder = tmp_path / "run"
    preconditions = [
        {
            "name": "scenario_supported",
            "met": False,
            "detail": "walk-hallway-backward-return is not named by the robot manifest scenarios",
        }
    ]
    writer = RunWriter(folder)
    path = writer.finish(
        trial="walk-hallway-backward-return-unitree-g1-mujoco",
        verdict="UNSUPPORTED",
        started_at="2026-12-19T20:00:00Z",
        preconditions=preconditions,
    )
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["verdict"] == "UNSUPPORTED"
    assert saved["evaluators"] == []
    assert saved["preconditions"] == preconditions
    assert verify_run(folder).manifest == saved


def test_writer_omits_preconditions_when_not_given(tmp_path: Path):
    folder = tmp_path / "run"
    writer = RunWriter(folder)
    path = writer.finish(trial="walk-hallway", verdict="PASS", started_at="2026-12-19T20:00:00Z")
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert "preconditions" not in saved


@pytest.mark.parametrize("bad", ["scenario_supported", {"name": "x", "met": False}, 123])
def test_writer_rejects_non_list_preconditions_cleanly(tmp_path: Path, bad):
    writer = RunWriter(tmp_path / "run")
    with pytest.raises(RunVerificationError, match="preconditions"):
        writer.finish(
            trial="walk-hallway",
            verdict="UNSUPPORTED",
            started_at="2026-12-19T20:00:00Z",
            preconditions=bad,
        )


def test_schema_keeps_preconditions_optional():
    schema = load_schema()
    assert "preconditions" not in schema["required"]
