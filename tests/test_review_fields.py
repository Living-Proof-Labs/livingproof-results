# SPDX-License-Identifier: Apache-2.0
"""Optional review fields for later revisions (livingproof-verifier#101).

Evaluator `verdict` is optional, `participation` says how an entry takes part in the
overall grade, and a revision may record `automated_verdict` and `predecessor_sha256`.
Every earlier run.json stays valid.
"""

import json
from pathlib import Path

import pytest

from conftest import GOLDEN_RUN
from livingproof_results import RunWriter, load_schema, verify_run
from livingproof_results.run import schema_errors

DIGEST = "a" * 64


def _golden() -> dict:
    return json.loads((GOLDEN_RUN / "run.json").read_text(encoding="utf-8"))


def _with_entry(**fields) -> dict:
    manifest = _golden()
    entry = {"id": "ai-agent", "title": "AI Agent", "version": "1.0.0"}
    entry.update(fields)
    manifest["evaluators"].append(entry)
    return manifest


@pytest.mark.parametrize(
    "fixture",
    [GOLDEN_RUN / "run.json"],
    ids=["golden"],
)
def test_existing_fixtures_stay_valid(fixture: Path):
    manifest = json.loads(fixture.read_text(encoding="utf-8"))
    assert schema_errors(manifest) == []
    assert verify_run(fixture.parent).id == manifest["id"]


def test_instructional_entry_without_verdict_validates():
    assert schema_errors(_with_entry(participation="instructional")) == []


def test_instructional_entry_with_verdict_is_rejected():
    problems = schema_errors(_with_entry(participation="instructional", verdict="INCONCLUSIVE"))
    assert any(p.startswith("schema: evaluators/1") for p in problems)


@pytest.mark.parametrize("verdict", ["PASS", "FAIL", "INCONCLUSIVE"])
def test_grading_entry_with_a_verdict_validates(verdict: str):
    assert schema_errors(_with_entry(participation="grading", verdict=verdict)) == []


def test_grading_entry_without_verdict_is_rejected():
    problems = schema_errors(_with_entry(participation="grading"))
    assert any(p.startswith("schema: evaluators/1") for p in problems)


def test_grading_entry_with_none_verdict_is_rejected():
    problems = schema_errors(_with_entry(participation="grading", verdict="NONE"))
    assert any(p.startswith("schema: evaluators/1") for p in problems)


@pytest.mark.parametrize("fields", [{}, {"verdict": "INCONCLUSIVE"}, {"verdict": "NONE"}])
def test_advisory_entry_may_have_a_verdict_or_not(fields: dict):
    assert schema_errors(_with_entry(participation="advisory", **fields)) == []


def test_legacy_entry_without_participation_may_omit_verdict():
    assert schema_errors(_with_entry()) == []


@pytest.mark.parametrize("participation", ["grading", "advisory", "instructional"])
def test_participation_accepts_the_three_values(participation: str):
    fields = {"verdict": "PASS"} if participation == "grading" else {}
    assert schema_errors(_with_entry(participation=participation, **fields)) == []


@pytest.mark.parametrize("participation", ["robot", "none", "GRADING", "", 1, None])
def test_participation_rejects_other_values(participation):
    problems = schema_errors(_with_entry(participation=participation, verdict="PASS"))
    assert any(p.startswith("schema: evaluators/1/participation") for p in problems)


@pytest.mark.parametrize("verdict", ["PASS", "FAIL", "INCONCLUSIVE"])
def test_automated_verdict_accepts_valid_verdicts(verdict: str):
    manifest = _golden()
    manifest.update(revision=2, automated_verdict=verdict, predecessor_sha256=DIGEST)
    assert schema_errors(manifest) == []


@pytest.mark.parametrize("verdict", ["NONE", "DISPUTED", "pass", "", 1, None])
def test_automated_verdict_rejects_other_values(verdict):
    manifest = _golden()
    manifest["automated_verdict"] = verdict
    problems = schema_errors(manifest)
    assert any(p.startswith("schema: automated_verdict") for p in problems)


def test_predecessor_sha256_accepts_a_64_hex_digest():
    manifest = _golden()
    manifest.update(revision=2, predecessor_sha256="0123456789abcdef" * 4)
    assert schema_errors(manifest) == []


@pytest.mark.parametrize(
    "digest",
    ["a" * 63, "a" * 65, "A" * 64, "g" * 64, "a" * 64 + "\n", "", 1, None],
)
def test_predecessor_sha256_rejects_other_values(digest):
    manifest = _golden()
    manifest["predecessor_sha256"] = digest
    problems = schema_errors(manifest)
    assert any(p.startswith("schema: predecessor_sha256") for p in problems)


def test_new_top_level_fields_do_not_open_the_schema():
    manifest = _golden()
    manifest["predecessor_digest"] = DIGEST
    assert any(p.startswith("schema: <root>") for p in schema_errors(manifest))


def test_writer_records_an_instructional_entry_without_verdict(tmp_path: Path):
    folder = tmp_path / "run"
    writer = RunWriter(folder)
    writer.add_evaluator("scenario", title="Scenario", version="1.2.3", verdict="PASS")
    offer = writer.add_evaluator(
        "ai-agent", title="AI Agent", version="1.0.0", participation="instructional"
    )
    assert "verdict" not in offer
    assert offer["participation"] == "instructional"
    review = writer.add_evaluator(
        "human-review-1",
        title="Review",
        version="1.0.0",
        verdict="FAIL",
        participation="grading",
    )
    assert review["participation"] == "grading"
    path = writer.finish(trial="walk-hallway", verdict="FAIL", started_at="2026-12-07T06:00:00Z")
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["evaluators"][1] == offer
    assert verify_run(folder).manifest == saved


def test_schema_keeps_the_new_fields_optional():
    schema = load_schema()
    assert "automated_verdict" not in schema["required"]
    assert "predecessor_sha256" not in schema["required"]
    items = schema["properties"]["evaluators"]["items"]
    assert "verdict" not in items["required"]
    assert "participation" not in items["required"]
