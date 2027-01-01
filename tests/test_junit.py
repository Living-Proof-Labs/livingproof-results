# SPDX-License-Identifier: Apache-2.0
"""Unit and contract tests for platform-neutral JUnit XML export."""

from __future__ import annotations

import json
import os
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest
from click.testing import CliRunner

from conftest import GOLDEN_RUN, GOLDEN_RUN_ID
from livingproof_results import (
    ROLE_EVALUATOR_RESULT,
    ROLE_STOP_RECORD,
    PlannedTrial,
    RunWriter,
    collect_run_folders,
    copy_golden,
    export_junit,
    write_junit,
)
from livingproof_results.cli import results
from livingproof_results.junit import MAX_STOP_RECORD_BYTES


def _write_run(
    folder: Path,
    *,
    run_id: str,
    trial: str,
    verdict: str,
    started_at: str = "2026-12-20T10:00:00Z",
    completed_at: str | None = "2026-12-20T10:00:05.250Z",
    scenario: dict | None = None,
    world: dict | None = None,
    robot: dict | None = None,
    simulator: dict | None = None,
    preconditions: list[dict] | None = None,
    evaluators: list[dict] | None = None,
    stop_record: dict | str | None = None,
    commit: str = "1" * 40,
    verifier_version: str = "20.0.0",
    image_version: str | None = "17.0.0",
    ci_run_url: str | None = "https://github.com/Living-Proof-Labs/example/actions/runs/42",
) -> Path:
    writer = RunWriter(folder, run_id=run_id)
    if evaluators is not None:
        for ev in evaluators:
            writer.add_evaluator(**ev)
    if stop_record is not None:
        stop_file = folder.parent / f".{folder.name}-stop.json"
        if isinstance(stop_record, str):
            stop_file.write_text(stop_record, encoding="utf-8")
        else:
            stop_file.write_text(json.dumps(stop_record, indent=2) + "\n", encoding="utf-8")
        writer.add_file(
            stop_file,
            ROLE_STOP_RECORD,
            title="Stop record",
            description="Recorded execution error for the trial.",
            dest="stop.json",
        )
        stop_file.unlink()
    provenance: dict = {
        "verifier_version": verifier_version,
        "commit": commit,
        "ci_run_url": ci_run_url,
    }
    if completed_at is not None:
        provenance["completed_at"] = completed_at
    if robot is not None:
        provenance["robot"] = robot
    if simulator is not None:
        provenance["simulator"] = simulator
    if image_version is not None:
        provenance["image"] = {"version": image_version}
    writer.finish(
        trial=trial,
        verdict=verdict,
        started_at=started_at,
        provenance=provenance,
        scenario=scenario,
        world=world,
        preconditions=preconditions,
    )
    return folder


def _parse(xml_text: str) -> ET.Element:
    root = ET.fromstring(xml_text)
    assert root.tag == "testsuites"
    return root


def _props(testcase: ET.Element) -> dict[str, str]:
    props_elem = testcase.find("properties")
    if props_elem is None:
        return {}
    return {item.attrib["name"]: item.attrib["value"] for item in props_elem.findall("property")}


def _set_revision(
    folder: Path,
    *,
    revision: int,
    verdict: str,
    automated_verdict: str | None = None,
    extra_evaluators: list[dict] | None = None,
) -> None:
    manifest_path = folder / "run.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["revision"] = revision
    manifest["verdict"] = verdict
    if automated_verdict is not None:
        manifest["automated_verdict"] = automated_verdict
    manifest["predecessor_sha256"] = "b" * 64
    if extra_evaluators:
        manifest["evaluators"].extend(extra_evaluators)
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


def test_exports_pass_fail_unsupported_inconclusive_none_and_infra_errors(tmp_path: Path):
    pass_run = _write_run(
        tmp_path / "pass",
        run_id="0193a8f0-0000-7000-8000-000000000001",
        trial="walk-hallway-g1-mujoco",
        verdict="PASS",
        scenario={"id": "walk-hallway", "version": "1.0.0", "sha256": "a" * 64},
        robot={"name": "g1", "version": "2.0.0"},
        simulator={"name": "mujoco", "version": "3.0.0"},
        evaluators=[
            {
                "evaluator_id": "eval-a",
                "title": "Evaluator A",
                "version": "1.0.0",
                "verdict": "PASS",
                "participation": "grading",
            }
        ],
    )
    fail_run = _write_run(
        tmp_path / "fail",
        run_id="0193a8f0-0000-7000-8000-000000000002",
        trial="climb-stairs-g1-mujoco",
        verdict="FAIL",
        scenario={"id": "climb-stairs", "version": "1.2.0", "sha256": "c" * 64},
        robot={"name": "g1", "version": "2.0.0"},
        simulator={"name": "mujoco", "version": "3.0.0"},
        evaluators=[
            {
                "evaluator_id": "eval-a",
                "title": "Evaluator A",
                "version": "1.0.0",
                "verdict": "FAIL",
                "participation": "grading",
                "reasons": ["Robot fell on step 2."],
            },
            {
                "evaluator_id": "eval-advisory",
                "title": "Advisory",
                "version": "1.0.0",
                "verdict": "INCONCLUSIVE",
                "participation": "advisory",
                "reasons": ["Advisory note should not override failure reason."],
            },
        ],
    )
    unsupported_run = _write_run(
        tmp_path / "unsupported",
        run_id="0193a8f0-0000-7000-8000-000000000003",
        trial="turn-back-g1-mujoco",
        verdict="UNSUPPORTED",
        scenario={"id": "turn-back", "version": "1.0.0", "sha256": "d" * 64},
        robot={"name": "g1"},
        simulator={"name": "mujoco"},
        preconditions=[
            {
                "name": "scenario_supported",
                "met": False,
                "required": True,
                "detail": "Robot does not declare turn-back.",
            }
        ],
    )
    inconclusive_run = _write_run(
        tmp_path / "inconclusive",
        run_id="0193a8f0-0000-7000-8000-000000000004",
        trial="door-open-g1-mujoco",
        verdict="INCONCLUSIVE",
        scenario={"id": "door-open", "version": "1.0.0", "sha256": "e" * 64},
        robot={"name": "g1"},
        simulator={"name": "mujoco"},
        evaluators=[
            {
                "evaluator_id": "eval-a",
                "title": "Evaluator A",
                "version": "1.0.0",
                "verdict": "INCONCLUSIVE",
                "participation": "grading",
                "reasons": ["Camera view occluded during handle turn."],
            }
        ],
    )
    none_run = _write_run(
        tmp_path / "none",
        run_id="0193a8f0-0000-7000-8000-000000000005",
        trial="idle-g1-mujoco",
        verdict="NONE",
        scenario={"id": "idle", "version": "1.0.0", "sha256": "f" * 64},
        robot={"name": "g1"},
        simulator={"name": "mujoco"},
    )
    stop_error_run = _write_run(
        tmp_path / "stop-error",
        run_id="0193a8f0-0000-7000-8000-000000000006",
        trial="ramp-g1-mujoco",
        verdict="INCONCLUSIVE",
        scenario={"id": "ramp", "version": "1.0.0", "sha256": "1" * 64},
        robot={"name": "g1"},
        simulator={"name": "mujoco"},
        stop_record={
            "outcome": "execution-error",
            "planned_steps": 100,
            "control_calls": 42,
            "end": {"reason": "left-world", "tick": 42, "detail": "Exited south edge."},
            "error": "Simulator crashed before completing planned steps.",
        },
    )
    missing_planned = PlannedTrial(
        trial="carry-box-g1-mujoco",
        scenario="carry-box",
        robot="g1",
        simulator="mujoco",
        execution_mode="simulation",
        replicate=1,
    )

    report = export_junit(
        [pass_run, fail_run, unsupported_run, inconclusive_run, none_run, stop_error_run],
        planned=[missing_planned],
        report_base_url="https://reports.example.com/demo",
    )
    assert (report.tests, report.passed, report.failures, report.errors, report.skipped) == (
        7,
        1,
        1,
        2,
        3,
    )
    assert report.time_s == pytest.approx(31.5)

    root = _parse(report.xml)
    suite = root.find("testsuite")
    assert suite is not None
    assert suite.attrib == {
        "name": "livingproof-scenarios",
        "tests": "7",
        "failures": "1",
        "errors": "2",
        "skipped": "3",
        "time": "31.500",
    }

    cases = {tc.attrib["classname"]: tc for tc in suite.findall("testcase")}
    assert cases["livingproof.walk-hallway"].find("failure") is None
    assert cases["livingproof.walk-hallway"].find("error") is None
    assert cases["livingproof.walk-hallway"].find("skipped") is None
    assert _props(cases["livingproof.walk-hallway"])["report_url"] == (
        "https://reports.example.com/demo/#run=0193a8f0-0000-7000-8000-000000000001"
    )

    fail_elem = cases["livingproof.climb-stairs"].find("failure")
    assert fail_elem is not None
    assert fail_elem.attrib["type"] == "scenario-failure"
    assert "Robot fell on step 2." in fail_elem.attrib["message"]
    assert "Advisory note" not in (fail_elem.text or "")

    skip_unsupported = cases["livingproof.turn-back"].find("skipped")
    assert skip_unsupported is not None
    assert skip_unsupported.attrib["type"] == "unsupported"
    assert "scenario_supported" in skip_unsupported.attrib["message"]

    skip_inconclusive = cases["livingproof.door-open"].find("skipped")
    assert skip_inconclusive is not None
    assert skip_inconclusive.attrib["type"] == "inconclusive"
    assert "Camera view occluded" in skip_inconclusive.attrib["message"]

    skip_none = cases["livingproof.idle"].find("skipped")
    assert skip_none is not None
    assert skip_none.attrib["type"] == "no-verdict"

    stop_err = cases["livingproof.ramp"].find("error")
    assert stop_err is not None
    assert stop_err.attrib["type"] == "execution-error"
    assert "Simulator crashed" in stop_err.attrib["message"]
    assert "planned_steps: 100" in (stop_err.text or "")
    assert "control_calls: 42" in (stop_err.text or "")
    assert cases["livingproof.ramp"].find("skipped") is None

    missing_err = cases["livingproof.carry-box"].find("error")
    assert missing_err is not None
    assert missing_err.attrib["type"] == "missing-result"


def test_invalid_evidence_and_missing_folder_become_infrastructure_errors(tmp_path: Path):
    tampered = _write_run(
        tmp_path / "tampered",
        run_id="0193a8f0-0000-7000-8000-000000000010",
        trial="walk-hallway",
        verdict="PASS",
        evaluators=[
            {
                "evaluator_id": "eval-a",
                "title": "Evaluator A",
                "version": "1.0.0",
                "verdict": "PASS",
            }
        ],
    )
    (tampered / "unlisted.txt").write_text("tamper", encoding="utf-8")

    bad_schema = _write_run(
        tmp_path / "bad-schema",
        run_id="0193a8f0-0000-7000-8000-000000000011",
        trial="walk-hallway",
        verdict="PASS",
    )
    data = json.loads((bad_schema / "run.json").read_text(encoding="utf-8"))
    data.pop("verdict")
    (bad_schema / "run.json").write_text(json.dumps(data), encoding="utf-8")

    symlink_run = _write_run(
        tmp_path / "symlink-run",
        run_id="0193a8f0-0000-7000-8000-000000000012",
        trial="walk-hallway",
        verdict="PASS",
    )
    outside = tmp_path / "outside.json"
    outside.write_bytes((symlink_run / "run.json").read_bytes())
    (symlink_run / "run.json").unlink()
    os.symlink(outside, symlink_run / "run.json")

    planned_bad = tmp_path / "0193a8f0-0000-7000-8000-000000000013"
    _write_run(
        planned_bad,
        run_id="0193a8f0-0000-7000-8000-000000000013",
        trial="walk-hallway",
        verdict="PASS",
    )
    (planned_bad / "extra.bin").write_bytes(b"oops")

    missing_dir = tmp_path / "does-not-exist"
    report = export_junit(
        [tampered, bad_schema, symlink_run, planned_bad, missing_dir],
        planned=[
            PlannedTrial(
                run_id="0193a8f0-0000-7000-8000-000000000013",
                scenario="walk-hallway",
                robot="g1",
                execution_mode="hardware",
            )
        ],
    )
    assert report.tests == 5
    assert report.errors == 5
    assert report.passed == 0
    by_name = {case.name: case for case in report.testcases}
    assert by_name["tampered"].outcome_type == "invalid-evidence"
    assert by_name["bad-schema"].outcome_type == "invalid-evidence"
    assert by_name["symlink-run"].outcome_type == "invalid-evidence"
    assert by_name["does-not-exist"].outcome_type == "missing-result"
    # Invalid folder matched by exact run_id keeps its planned identity and avoids duplicate error.
    planned_case = next(c for c in report.testcases if c.classname == "livingproof.walk-hallway")
    assert planned_case.outcome_type == "invalid-evidence"


def test_stable_correlation_key_ignores_uuids_versions_hashes_and_distinguishes_hardware(
    tmp_path: Path,
):
    run1 = _write_run(
        tmp_path / "run1",
        run_id="0193a8f0-0000-7000-8000-000000000021",
        trial="walk-hallway-baseline-g1-mujoco",
        verdict="PASS",
        scenario={"id": "walk-hallway", "version": "1.0.0", "sha256": "1" * 64},
        world={"id": "office", "version": "1.0.0", "sha256": "2" * 64},
        robot={"name": "g1", "version": "1.0.0"},
        simulator={"name": "mujoco", "version": "1.0.0"},
        commit="a" * 40,
        verifier_version="19.0.0",
        image_version="16.0.0",
        started_at="2026-12-01T00:00:00Z",
        completed_at="2026-12-01T00:00:10Z",
    )
    run2 = _write_run(
        tmp_path / "run2",
        run_id="0193a8f0-0000-7000-8000-000000000022",
        trial="walk-hallway-baseline-g1-mujoco",
        verdict="FAIL",
        scenario={"id": "walk-hallway", "version": "2.4.0", "sha256": "9" * 64},
        world={"id": "office", "version": "3.1.0", "sha256": "8" * 64},
        robot={"name": "g1", "version": "4.5.0"},
        simulator={"name": "mujoco", "version": "5.0.0"},
        commit="f" * 40,
        verifier_version="20.0.0",
        image_version="17.0.0",
        started_at="2026-12-20T00:00:00Z",
        completed_at="2026-12-20T00:00:20Z",
    )
    hw_run = _write_run(
        tmp_path / "hw",
        run_id="0193a8f0-0000-7000-8000-000000000023",
        trial="walk-hallway-baseline-g1",
        verdict="PASS",
        scenario={"id": "walk-hallway", "version": "2.4.0", "sha256": "9" * 64},
        robot={"name": "g1", "version": "4.5.0"},
    )
    planned_sim = PlannedTrial(
        scenario="walk-hallway",
        robot="g1",
        simulator="mujoco",
        execution_mode="simulation",
        variant="baseline",
        replicate=1,
    )
    planned_hw = PlannedTrial(
        scenario="walk-hallway",
        robot="g1",
        execution_mode="hardware",
        variant="baseline",
        replicate=1,
    )
    r1 = export_junit([run1], planned=[planned_sim])
    r2 = export_junit([run2], planned=[planned_sim])
    r_hw = export_junit([hw_run], planned=[planned_hw])

    assert r1.testcases[0].identity == r2.testcases[0].identity
    assert r1.testcases[0].identity != r_hw.testcases[0].identity
    for token in ("0193a8f0", "1.0.0", "2.4.0", "19.0.0", "20.0.0", "1" * 16, "a" * 16):
        assert token not in r1.testcases[0].classname
        assert token not in r1.testcases[0].name
    props2 = dict(r2.testcases[0].properties)
    assert props2["run_id"] == "0193a8f0-0000-7000-8000-000000000022"
    assert props2["scenario_version"] == "2.4.0"
    assert props2["scenario_sha256"] == "9" * 64
    assert props2["world_version"] == "3.1.0"
    assert props2["world_sha256"] == "8" * 64
    assert props2["commit"] == "f" * 40


def test_preserves_automated_verdict_on_late_human_review_revision(tmp_path: Path):
    fail_revised_pass = _write_run(
        tmp_path / "rev-pass",
        run_id="0193a8f0-0000-7000-8000-000000000031",
        trial="trial-a",
        verdict="FAIL",
        scenario={"id": "scenario-a", "version": "1.0.0", "sha256": "a" * 64},
        evaluators=[
            {
                "evaluator_id": "auto-eval",
                "title": "Auto",
                "version": "1.0.0",
                "verdict": "FAIL",
                "participation": "grading",
                "reasons": ["Automated check failed threshold."],
            }
        ],
    )
    _set_revision(
        fail_revised_pass,
        revision=2,
        verdict="PASS",
        automated_verdict="FAIL",
        extra_evaluators=[
            {
                "id": "review-1",
                "title": "Review",
                "version": "1.0.0",
                "participation": "grading",
                "verdict": "PASS",
                "reasons": ["Human reviewer approved exception."],
            }
        ],
    )

    pass_revised_fail = _write_run(
        tmp_path / "rev-fail",
        run_id="0193a8f0-0000-7000-8000-000000000032",
        trial="trial-b",
        verdict="PASS",
        scenario={"id": "scenario-b", "version": "1.0.0", "sha256": "b" * 64},
        evaluators=[
            {
                "evaluator_id": "auto-eval",
                "title": "Auto",
                "version": "1.0.0",
                "verdict": "PASS",
                "participation": "grading",
            }
        ],
    )
    _set_revision(
        pass_revised_fail,
        revision=2,
        verdict="FAIL",
        automated_verdict="PASS",
        extra_evaluators=[
            {
                "id": "review-1",
                "title": "Review",
                "version": "1.0.0",
                "participation": "grading",
                "verdict": "FAIL",
                "reasons": ["Late review marked failure."],
            }
        ],
    )

    report = export_junit([fail_revised_pass, pass_revised_fail])
    assert (report.tests, report.passed, report.failures, report.errors, report.skipped) == (
        2,
        1,
        1,
        0,
        0,
    )
    by_class = {c.classname: c for c in report.testcases}
    case_a = by_class["livingproof.scenario-a"]
    assert case_a.outcome == "failure"
    assert "Automated check failed threshold." in case_a.detail
    assert "Human reviewer approved exception." not in case_a.detail
    assert "revised run verdict: PASS at revision 2" in case_a.detail
    assert dict(case_a.properties)["automated_verdict"] == "FAIL"
    assert dict(case_a.properties)["verdict"] == "PASS"
    assert dict(case_a.properties)["revision"] == "2"

    case_b = by_class["livingproof.scenario-b"]
    assert case_b.outcome == "passed"
    assert dict(case_b.properties)["automated_verdict"] == "PASS"
    assert dict(case_b.properties)["verdict"] == "FAIL"


def test_xml_escaping_control_chars_and_bounds(tmp_path: Path):
    nasty = "Bad <tag> & \"quotes\" 'apos' ]]> \x00\x08\x1b[31mred\x1b[0m 日本語 " + ("x" * 1000)
    run = _write_run(
        tmp_path / "xml-escape",
        run_id="0193a8f0-0000-7000-8000-000000000040",
        trial='trial-<>&"',
        verdict="FAIL",
        evaluators=[
            {
                "evaluator_id": "eval-<1>",
                "title": "Eval",
                "version": "1.0.0",
                "verdict": "FAIL",
                "reasons": [nasty],
            }
        ],
    )
    report = export_junit([run])
    root = _parse(report.xml)
    tc = root.find(".//testcase")
    assert tc is not None
    failure = tc.find("failure")
    assert failure is not None
    assert "\x00" not in report.xml
    assert "\x1b" not in report.xml
    assert "日本語" in failure.attrib["message"]
    assert "<tag>" in failure.attrib["message"]
    assert len(failure.attrib["message"]) <= 500


def test_oversized_and_malformed_stop_records_emit_execution_error(tmp_path: Path):
    malformed = _write_run(
        tmp_path / "bad-stop",
        run_id="0193a8f0-0000-7000-8000-000000000051",
        trial="trial-bad-stop",
        verdict="INCONCLUSIVE",
        stop_record="{not json",
    )
    oversized = _write_run(
        tmp_path / "big-stop",
        run_id="0193a8f0-0000-7000-8000-000000000052",
        trial="trial-big-stop",
        verdict="INCONCLUSIVE",
        stop_record=json.dumps(
            {"outcome": "execution-error", "error": "e" * (MAX_STOP_RECORD_BYTES + 10)}
        ),
    )
    report = export_junit([malformed, oversized])
    assert report.errors == 2
    assert all(c.outcome_type == "execution-error" for c in report.testcases)
    assert "exceeded size limit" in report.testcases[1].message


def test_duplicate_run_ids_and_colliding_identities_are_rejected(tmp_path: Path):
    r1 = _write_run(
        tmp_path / "dup1",
        run_id="0193a8f0-0000-7000-8000-000000000061",
        trial="same-trial",
        verdict="PASS",
        scenario={"id": "same-scenario", "version": "1.0.0", "sha256": "a" * 64},
    )
    with pytest.raises(ValueError, match="Duplicate run ID"):
        export_junit([r1, r1])

    r2 = _write_run(
        tmp_path / "dup2",
        run_id="0193a8f0-0000-7000-8000-000000000062",
        trial="same-trial",
        verdict="PASS",
        scenario={"id": "same-scenario", "version": "1.0.0", "sha256": "a" * 64},
    )
    with pytest.raises(ValueError, match="Duplicate testcase identity"):
        export_junit([r1, r2])

    # Distinct replicates disambiguate cleanly.
    report = export_junit(
        [r1, r2],
        planned=[
            PlannedTrial(
                run_id="0193a8f0-0000-7000-8000-000000000061", scenario="same-scenario", replicate=1
            ),
            PlannedTrial(
                run_id="0193a8f0-0000-7000-8000-000000000062", scenario="same-scenario", replicate=2
            ),
        ],
    )
    assert report.tests == 2


def test_never_reads_index_or_modifies_saved_runs(tmp_path: Path):
    store_dir = copy_golden(tmp_path / "store")
    (store_dir / "index.json").write_text("{corrupt index", encoding="utf-8")
    run_dir = store_dir / "runs" / GOLDEN_RUN_ID
    before = {
        p.relative_to(run_dir).as_posix(): p.read_bytes()
        for p in sorted(run_dir.rglob("*"))
        if p.is_file()
    }
    folders = collect_run_folders(store_dir / "runs")
    out = tmp_path / "out" / "scenarios.xml"
    report = write_junit(out, folders)
    assert report.passed == 1
    assert out.is_file()
    after = {
        p.relative_to(run_dir).as_posix(): p.read_bytes()
        for p in sorted(run_dir.rglob("*"))
        if p.is_file()
    }
    assert before == after

    with pytest.raises(ValueError, match="results store"):
        export_junit([store_dir])


def test_elapsed_time_handles_missing_bad_and_skewed_timestamps(tmp_path: Path):
    missing = _write_run(
        tmp_path / "t-missing",
        run_id="0193a8f0-0000-7000-8000-000000000071",
        trial="t-missing",
        verdict="PASS",
        completed_at=None,
    )
    skewed = _write_run(
        tmp_path / "t-skewed",
        run_id="0193a8f0-0000-7000-8000-000000000072",
        trial="t-skewed",
        verdict="PASS",
        started_at="2026-12-20T10:00:10Z",
        completed_at="2026-12-20T10:00:05Z",
    )
    bad = _write_run(
        tmp_path / "t-bad",
        run_id="0193a8f0-0000-7000-8000-000000000073",
        trial="t-bad",
        verdict="PASS",
        completed_at="not-a-timestamp",
    )
    report = export_junit([missing, skewed, bad])
    assert [c.time_s for c in report.testcases] == [0.0, 0.0, 0.0]


def test_rejects_unsafe_report_urls_and_unknown_planned_keys(tmp_path: Path):
    with pytest.raises(ValueError, match="http:// or https://"):
        export_junit([GOLDEN_RUN], report_base_url="javascript:alert(1)")
    with pytest.raises(ValueError, match="Unknown planned trial field"):
        PlannedTrial.from_mapping({"trial": "a", "unexpected": 1})


def test_cli_junit_exports_json_summary_and_rejects_missing_inputs(tmp_path: Path):
    runner = CliRunner()
    out = tmp_path / "artifacts" / "scenarios.xml"
    bad = runner.invoke(results, ["junit", "--out", str(out)])
    assert bad.exit_code != 0
    assert "Provide at least one of --run, --runs-dir, or --planned" in bad.output

    planned_file = tmp_path / "planned.json"
    planned_file.write_text(
        json.dumps(
            [
                {"run_id": GOLDEN_RUN_ID, "trial": "walk-hallway", "scenario": "walk-hallway"},
                {"trial": "missing-trial", "scenario": "missing-scenario", "robot": "g1"},
            ]
        ),
        encoding="utf-8",
    )
    outcome = runner.invoke(
        results,
        [
            "junit",
            "--run",
            str(GOLDEN_RUN),
            "--planned",
            str(planned_file),
            "--out",
            str(out),
            "--suite-name",
            "ci-demo",
            "--report-base-url",
            "https://reports.example.com",
            "--json",
        ],
        catch_exceptions=False,
    )
    assert outcome.exit_code == 0, outcome.output
    summary = json.loads(outcome.output)
    assert summary["tests"] == 2
    assert summary["passed"] == 1
    assert summary["errors"] == 1
    assert summary["failures"] == 0
    assert summary["skipped"] == 0
    assert summary["suite_name"] == "ci-demo"
    assert Path(summary["output"]) == out
    _parse(out.read_text(encoding="utf-8"))

    # Also exercise --runs-dir scanning immediate children only.
    store_dir = copy_golden(tmp_path / "store")
    (store_dir / "index.json").unlink()
    out2 = tmp_path / "scenarios-from-dir.xml"
    res2 = runner.invoke(
        results,
        ["junit", "--runs-dir", str(store_dir / "runs"), "--out", str(out2)],
        catch_exceptions=False,
    )
    assert res2.exit_code == 0, res2.output
    assert _parse(out2.read_text(encoding="utf-8")).find(".//testcase") is not None


def test_cli_junit_refuses_store_root_passed_to_run(tmp_path: Path):
    store_dir = copy_golden(tmp_path / "store")
    outcome = CliRunner().invoke(
        results,
        ["junit", "--run", str(store_dir), "--out", str(tmp_path / "out.xml")],
    )
    assert outcome.exit_code != 0
    assert "results store" in outcome.output


def test_does_not_regrade_when_advisory_evaluator_disagrees(tmp_path: Path):
    eval_file = tmp_path / "res.json"
    eval_file.write_text('{"verdict": "FAIL"}\n', encoding="utf-8")
    folder = tmp_path / "no-regrade"
    writer = RunWriter(folder, run_id="0193a8f0-0000-7000-8000-000000000081")
    writer.add_evaluator(
        "eval-advisory",
        title="Advisory",
        version="1.0.0",
        verdict="FAIL",
        participation="advisory",
    )
    writer.add_file(
        eval_file,
        ROLE_EVALUATOR_RESULT,
        title="Advisory result",
        description="Advisory JSON payload.",
        producer="eval-advisory",
    )
    writer.finish(
        trial="no-regrade",
        verdict="PASS",
        started_at="2026-12-20T10:00:00Z",
    )
    report = export_junit([folder])
    assert report.passed == 1
    assert report.failures == 0


def test_symlinked_run_folder_and_runs_dir_are_rejected(tmp_path: Path):
    real = _write_run(
        tmp_path / "real-run",
        run_id="0193a8f0-0000-7000-8000-000000000090",
        trial="walk-hallway",
        verdict="PASS",
    )
    runs_dir = tmp_path / "runs"
    runs_dir.mkdir()
    link = runs_dir / "linked-run"
    os.symlink(real, link)

    report = export_junit(collect_run_folders(runs_dir))
    assert report.tests == 1
    assert report.passed == 0
    assert report.errors == 1
    assert report.testcases[0].outcome_type == "invalid-evidence"
    assert "symlink" in report.testcases[0].message.lower()

    runs_link = tmp_path / "runs-link"
    os.symlink(runs_dir, runs_link)
    with pytest.raises(ValueError, match="symlink"):
        collect_run_folders(runs_link)


def test_planned_identity_matches_across_valid_invalid_and_missing_without_variant(tmp_path: Path):
    run_id = "0193a8f0-0000-7000-8000-000000000091"
    planned_omitted_trial = PlannedTrial(
        run_id=run_id,
        scenario="walk-hallway",
        robot="g1",
        execution_mode="hardware",
    )
    valid = _write_run(
        tmp_path / "valid" / run_id,
        run_id=run_id,
        trial="walk-hallway-baseline-g1",
        verdict="PASS",
        scenario={"id": "walk-hallway", "version": "1.0.0", "sha256": "a" * 64},
        robot={"name": "g1"},
    )
    invalid = tmp_path / "invalid" / run_id
    invalid.mkdir(parents=True)
    (invalid / "run.json").write_text("{broken", encoding="utf-8")

    r_valid = export_junit([valid], planned=[planned_omitted_trial])
    r_invalid = export_junit([invalid], planned=[planned_omitted_trial])
    r_missing = export_junit([], planned=[planned_omitted_trial])

    assert r_valid.testcases[0].identity == r_invalid.testcases[0].identity
    assert r_valid.testcases[0].identity == r_missing.testcases[0].identity

    planned_named_trial = PlannedTrial(
        run_id=run_id,
        trial="custom-trial-label",
        scenario="walk-hallway",
        robot="g1",
        execution_mode="hardware",
    )
    assert (
        export_junit([valid], planned=[planned_named_trial]).testcases[0].identity
        == export_junit([invalid], planned=[planned_named_trial]).testcases[0].identity
        == export_junit([], planned=[planned_named_trial]).testcases[0].identity
    )


def test_invalid_folder_does_not_steal_planned_entry_and_rejects_duplicate_or_conflicting_planned(
    tmp_path: Path,
):
    run_id = "0193a8f0-0000-7000-8000-000000000092"
    corrupt = tmp_path / "a" / run_id
    corrupt.mkdir(parents=True)
    (corrupt / "run.json").write_text("{}", encoding="utf-8")
    valid = _write_run(
        tmp_path / "b" / run_id,
        run_id=run_id,
        trial="walk-hallway",
        verdict="PASS",
        scenario={"id": "walk-hallway", "version": "1.0.0", "sha256": "a" * 64},
        robot={"name": "g1"},
        simulator={"name": "mujoco"},
    )
    planned = PlannedTrial(
        run_id=run_id,
        scenario="walk-hallway",
        robot="g1",
        simulator="mujoco",
        variant="smoke",
        replicate=1,
    )
    report = export_junit([corrupt, valid], planned=[planned])
    assert report.passed == 1
    assert report.errors == 1
    valid_case = next(c for c in report.testcases if c.outcome == "passed")
    assert "variant=smoke" in valid_case.name

    with pytest.raises(ValueError, match="Multiple planned trials declare run_id"):
        export_junit(
            [valid],
            planned=[
                PlannedTrial(run_id=run_id, scenario="walk-hallway", replicate=1),
                PlannedTrial(run_id=run_id, scenario="walk-hallway", replicate=2),
            ],
        )

    with pytest.raises(ValueError, match="conflicts with matched planned trial metadata"):
        export_junit(
            [valid],
            planned=[
                PlannedTrial(
                    run_id=run_id,
                    scenario="walk-hallway",
                    robot="g1",
                    execution_mode="hardware",
                )
            ],
        )


def test_unrevised_inconclusive_filters_pass_reasons_and_revised_stop_keeps_error(tmp_path: Path):
    inc = _write_run(
        tmp_path / "inc",
        run_id="0193a8f0-0000-7000-8000-000000000093",
        trial="inc-trial",
        verdict="INCONCLUSIVE",
        evaluators=[
            {
                "evaluator_id": "eval-pass",
                "title": "Pass Eval",
                "version": "1.0.0",
                "verdict": "PASS",
                "participation": "grading",
                "reasons": ["Should not appear as inconclusive reason."],
            },
            {
                "evaluator_id": "eval-inc",
                "title": "Inc Eval",
                "version": "1.0.0",
                "verdict": "INCONCLUSIVE",
                "participation": "grading",
                "reasons": ["Sensor dropped out."],
            },
        ],
    )
    stop_rev = _write_run(
        tmp_path / "stop-rev",
        run_id="0193a8f0-0000-7000-8000-000000000094",
        trial="stop-rev-trial",
        verdict="INCONCLUSIVE",
        stop_record={"outcome": "execution-error", "error": "Process exited."},
    )
    _set_revision(stop_rev, revision=2, verdict="PASS", automated_verdict="INCONCLUSIVE")

    report = export_junit([inc, stop_rev])
    inc_case = next(c for c in report.testcases if c.name == "inc-trial")
    assert inc_case.outcome == "skipped"
    assert "Sensor dropped out." in inc_case.message
    assert "Should not appear" not in inc_case.detail

    stop_case = next(c for c in report.testcases if c.name == "stop-rev-trial")
    assert stop_case.outcome == "error"
    assert stop_case.outcome_type == "execution-error"
    assert "revised run verdict: PASS at revision 2" in stop_case.detail


def test_whitespace_trial_osc_stripping_long_urls_query_and_store_without_index(tmp_path: Path):
    ws_run = _write_run(
        tmp_path / "ws",
        run_id="0193a8f0-0000-7000-8000-000000000095",
        trial="   ",
        verdict="FAIL",
        evaluators=[
            {
                "evaluator_id": "eval-a",
                "title": "Eval A",
                "version": "1.0.0",
                "verdict": "FAIL",
                "reasons": ["\x1b]0;secret-title\x07Visible failure"],
            }
        ],
    )
    long_base = "https://reports.example.com/" + ("segment/" * 40) + "?view=latest#old"
    report = export_junit([ws_run], report_base_url=long_base)
    tc = report.testcases[0]
    assert tc.name == "unknown"
    assert "secret-title" not in tc.message
    assert "Visible failure" in tc.message
    report_url = dict(tc.properties)["report_url"]
    assert "…" not in report_url
    assert "?view=latest#run=0193a8f0-0000-7000-8000-000000000095" in report_url
    assert "#old" not in report_url

    with pytest.raises(ValueError, match="embedded credentials"):
        export_junit([ws_run], report_base_url="https://user:pass@reports.example.com")

    store_dir = copy_golden(tmp_path / "store-no-index")
    (store_dir / "index.json").unlink()
    with pytest.raises(ValueError, match="results store"):
        export_junit([store_dir])
    with pytest.raises(ValueError, match="results store root"):
        collect_run_folders(store_dir)
