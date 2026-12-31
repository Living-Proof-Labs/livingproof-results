# SPDX-License-Identifier: Apache-2.0
"""The index.json descriptor: producer, source, generated_at, limit, count, more_available."""

import json
import shutil
from datetime import UTC, datetime, timedelta, timezone

import pytest
from click.testing import CliRunner

import livingproof_results
from conftest import GOLDEN_STORE, ROOT, build_run
from livingproof_results import conformance_problems, index_schema_errors, store
from livingproof_results.cli import results as results_cli
from livingproof_results.run import RUN_FILE

INDEX_FIXTURES = ROOT / "tests" / "fixtures" / "index"
DESCRIPTOR_KEYS = {"producer", "source", "generated_at", "limit", "count", "more_available"}
GHA_SOURCE = {
    "kind": "github-actions-artifacts",
    "location": "Living-Proof-Labs/verification-report-template",
    "ref": "main",
}


def _run_id(n: int) -> str:
    return f"0193a8f0-0000-7000-8000-{n:012d}"


def _store_with(tmp_path, count):
    results = tmp_path / "results"
    for n in range(1, count + 1):
        store.save_run(results, build_run(tmp_path, name=f"r{n}", run_id=_run_id(n)))
    return results


def _index(results):
    return json.loads((results / "index.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    ("name", "limit", "count", "more_available"),
    [
        ("capped.json", 2, 2, True),
        ("not-capped.json", 20, 2, False),
        ("no-limit.json", None, 1, False),
    ],
)
def test_each_descriptor_fixture_is_valid_and_self_consistent(name, limit, count, more_available):
    index = json.loads((INDEX_FIXTURES / name).read_text(encoding="utf-8"))
    assert index_schema_errors(index) == []
    assert (index["limit"], index["count"], index["more_available"]) == (
        limit,
        count,
        more_available,
    )
    assert index["count"] == len(index["runs"])


def test_index_without_descriptor_stays_valid():
    legacy = json.loads((GOLDEN_STORE / "index.json").read_text(encoding="utf-8"))
    assert set(legacy) == {"runs"}
    assert index_schema_errors(legacy) == []


@pytest.mark.parametrize(
    "change",
    [
        lambda i: i.update(extra=1),
        lambda i: i.update(limit=0),
        lambda i: i.update(limit=None, more_available=True),
        lambda i: i.update(count=-1),
        lambda i: i.update(generated_at="2026-12-16T16:00:00+11:00"),
        lambda i: i.update(source={"location": "x"}),
        lambda i: i.update(source={"kind": "Local", "location": "x"}),
        lambda i: i["source"].update(extra="x"),
        lambda i: i["producer"].update(extra="x"),
        lambda i: i["runs"][0].update(extra="x"),
    ],
)
def test_index_schema_is_closed_and_refuses_bad_descriptors(change):
    index = json.loads((INDEX_FIXTURES / "capped.json").read_text(encoding="utf-8"))
    change(index)
    assert index_schema_errors(index) != []


def test_rebuild_writes_the_descriptor_without_a_limit(tmp_path, monkeypatch):
    now = datetime(2026, 12, 16, 16, 0, 5, tzinfo=timezone(timedelta(hours=11)))
    monkeypatch.setattr(store, "_utc_now", lambda: now)
    results = _store_with(tmp_path, 3)
    store.rebuild_index(results)
    index = _index(results)
    assert DESCRIPTOR_KEYS | {"runs"} == set(index)
    assert index["producer"] == {
        "name": "livingproof-results",
        "version": livingproof_results.__version__,
    }
    assert index["source"] is None
    assert index["generated_at"] == "2026-12-16T05:00:05Z"
    assert datetime.fromisoformat(index["generated_at"]).tzinfo == UTC
    assert (index["limit"], index["count"], index["more_available"]) == (None, 3, False)
    assert [entry["id"] for entry in index["runs"]] == [_run_id(n) for n in (1, 2, 3)]
    assert index_schema_errors(index) == []
    assert conformance_problems(results) == []


@pytest.mark.parametrize(
    ("stored", "count", "more_available"),
    [(0, 0, False), (2, 2, False), (3, 3, False), (4, 3, True), (6, 3, True)],
)
def test_more_available_only_when_runs_exist_past_the_limit(
    tmp_path, stored, count, more_available
):
    results = _store_with(tmp_path, stored) if stored else tmp_path / "results"
    store.init_store(results)
    store.rebuild_index(results, limit=3)
    index = _index(results)
    assert (index["limit"], index["count"], index["more_available"]) == (3, count, more_available)
    assert [entry["id"] for entry in index["runs"]] == [
        _run_id(n) for n in range(stored - count + 1, stored + 1)
    ]
    assert index_schema_errors(index) == []
    assert conformance_problems(results) == []


def test_limit_reads_only_limit_plus_one_runs(tmp_path, monkeypatch):
    results = _store_with(tmp_path, 6)
    read: list[str] = []
    real_entry = store.index_entry

    def counting_entry(store_dir, run_id):
        read.append(run_id)
        return real_entry(store_dir, run_id)

    monkeypatch.setattr(store, "index_entry", counting_entry)
    store.rebuild_index(results, limit=2)
    assert read == [_run_id(6), _run_id(5), _run_id(4)]
    assert _index(results)["more_available"] is True


def test_unreadable_newest_run_is_skipped_and_the_limit_still_filled(tmp_path):
    results = _store_with(tmp_path, 4)
    (results / "runs" / _run_id(4) / RUN_FILE).write_text("{not json", encoding="utf-8")
    with pytest.warns(store.CorruptRunWarning):
        store.rebuild_index(results, limit=3)
    index = _index(results)
    assert [entry["id"] for entry in index["runs"]] == [_run_id(n) for n in (1, 2, 3)]
    assert (index["count"], index["more_available"]) == (3, False)


def test_rebuild_records_the_given_source(tmp_path):
    results = _store_with(tmp_path, 1)
    store.rebuild_index(results, limit=20, source=GHA_SOURCE)
    assert _index(results)["source"] == GHA_SOURCE


@pytest.mark.parametrize(
    ("limit", "error"),
    [(0, ValueError), (-1, ValueError), (True, TypeError), ("3", TypeError), (2.0, TypeError)],
)
def test_rebuild_refuses_a_bad_limit_before_writing(tmp_path, limit, error):
    results = _store_with(tmp_path, 1)
    before = (results / "index.json").read_bytes()
    with pytest.raises(error):
        store.rebuild_index(results, limit=limit)
    assert (results / "index.json").read_bytes() == before


@pytest.mark.parametrize(
    "source",
    [
        {"location": "Living-Proof-Labs/x"},
        {"kind": "github-actions-artifacts"},
        {"kind": "Bad Kind", "location": "x"},
        {"kind": "local", "location": ""},
        {"kind": "local", "location": "x", "branch": "main"},
    ],
)
def test_rebuild_refuses_a_source_that_breaks_the_schema(tmp_path, source):
    results = _store_with(tmp_path, 1)
    before = (results / "index.json").read_bytes()
    with pytest.raises(store.IndexDescriptorError) as caught:
        store.rebuild_index(results, source=source)
    assert caught.value.problems
    assert (results / "index.json").read_bytes() == before


@pytest.mark.parametrize(
    "change",
    [
        lambda i: i.update(more_available=not i["more_available"]),
        lambda i: i.update(count=i["count"] + 1),
        lambda i: i.update(limit=4),
        lambda i: i["runs"].pop(0),
        lambda i: i.update(extra=True),
    ],
)
def test_conformance_refuses_an_index_whose_descriptor_does_not_match(tmp_path, change):
    results = _store_with(tmp_path, 4)
    store.rebuild_index(results, limit=3)
    assert conformance_problems(results) == []
    index = _index(results)
    change(index)
    (results / "index.json").write_text(json.dumps(index), encoding="utf-8")
    assert conformance_problems(results) != []


def test_capped_index_conforms_beside_unlisted_older_runs(tmp_path):
    results = tmp_path / "golden"
    shutil.copytree(GOLDEN_STORE, results)
    store.save_run(results, build_run(tmp_path, name="newer", run_id=_run_id(99)))
    store.rebuild_index(results, limit=1, source=GHA_SOURCE)
    index = _index(results)
    assert [entry["id"] for entry in index["runs"]] == [_run_id(99)]
    assert index["more_available"] is True
    assert conformance_problems(results) == []


def test_cli_index_rebuild_takes_a_limit(tmp_path):
    results = _store_with(tmp_path, 3)
    runner = CliRunner()
    outcome = runner.invoke(
        results_cli,
        ["index", "rebuild", "--store", str(results), "--limit", "2", "--json"],
        catch_exceptions=False,
    )
    payload = json.loads(outcome.output)
    assert (payload["count"], payload["limit"], payload["more_available"]) == (2, 2, True)
    refused = runner.invoke(
        results_cli, ["index", "rebuild", "--store", str(results), "--limit", "0"]
    )
    assert refused.exit_code == 2


def test_conformance_reads_a_whole_number_float_limit(tmp_path):
    results = _store_with(tmp_path, 4)
    store.rebuild_index(results, limit=3)
    index = _index(results)
    index["limit"] = 3.0
    (results / "index.json").write_text(json.dumps(index), encoding="utf-8")
    assert index_schema_errors(index) == []
    assert conformance_problems(results) == []


def test_capped_index_accepts_more_available_without_an_extra_stored_run(tmp_path):
    results = _store_with(tmp_path, 3)
    store.rebuild_index(results, limit=3, source=GHA_SOURCE, more_available=True)
    index = _index(results)
    assert (index["limit"], index["count"], index["more_available"]) == (3, 3, True)
    assert [entry["id"] for entry in index["runs"]] == [_run_id(n) for n in (1, 2, 3)]
    assert index_schema_errors(index) == []
    assert conformance_problems(results) == []

    # A whole-number float limit follows the same rule.
    index["limit"] = 3.0
    (results / "index.json").write_text(json.dumps(index), encoding="utf-8")
    assert index_schema_errors(index) == []
    assert conformance_problems(results) == []


def test_rebuild_with_more_available_true_and_extra_stored_run(tmp_path):
    results = _store_with(tmp_path, 4)
    store.rebuild_index(results, limit=3, more_available=True)
    index = _index(results)
    assert (index["limit"], index["count"], index["more_available"]) == (3, 3, True)
    assert [entry["id"] for entry in index["runs"]] == [_run_id(n) for n in (2, 3, 4)]
    assert conformance_problems(results) == []


def test_rebuild_with_more_available_false_at_limit(tmp_path):
    results = _store_with(tmp_path, 3)
    store.rebuild_index(results, limit=3, more_available=False)
    index = _index(results)
    assert (index["limit"], index["count"], index["more_available"]) == (3, 3, False)
    assert conformance_problems(results) == []


@pytest.mark.parametrize(
    ("stored", "limit", "more_available"),
    [
        (2, 3, True),
        (3, None, True),
        (4, 3, False),
    ],
)
def test_rebuild_refuses_inconsistent_more_available_before_writing(
    tmp_path, stored, limit, more_available
):
    results = _store_with(tmp_path, stored)
    before = (results / "index.json").read_bytes()
    with pytest.raises(store.IndexDescriptorError) as caught:
        store.rebuild_index(results, limit=limit, more_available=more_available)
    assert caught.value.problems
    assert (results / "index.json").read_bytes() == before


@pytest.mark.parametrize("bad_flag", ["true", 1, 0])
def test_rebuild_refuses_non_boolean_more_available_before_writing(tmp_path, bad_flag):
    results = _store_with(tmp_path, 2)
    before = (results / "index.json").read_bytes()
    with pytest.raises(TypeError):
        store.rebuild_index(results, limit=2, more_available=bad_flag)
    assert (results / "index.json").read_bytes() == before


def test_conformance_refuses_more_available_true_below_limit(tmp_path):
    results = _store_with(tmp_path, 2)
    store.rebuild_index(results, limit=3)
    index = _index(results)
    index["more_available"] = True
    (results / "index.json").write_text(json.dumps(index), encoding="utf-8")
    assert index_schema_errors(index) == []
    assert conformance_problems(results) != []


def test_conformance_refuses_tampered_runs_or_count_with_more_available_true(tmp_path):
    results = _store_with(tmp_path, 3)
    store.rebuild_index(results, limit=3, more_available=True)
    assert conformance_problems(results) == []

    bad_count = _index(results)
    bad_count["count"] = 2
    (results / "index.json").write_text(json.dumps(bad_count), encoding="utf-8")
    assert conformance_problems(results) != []

    bad_runs = _index(results)
    bad_runs["runs"][0]["verdict"] = "FAIL"
    (results / "index.json").write_text(json.dumps(bad_runs), encoding="utf-8")
    assert conformance_problems(results) != []


def test_schema_refuses_more_available_true_when_limit_is_omitted():
    index = json.loads((INDEX_FIXTURES / "capped.json").read_text(encoding="utf-8"))
    del index["limit"]
    assert index_schema_errors(index) != []


def test_more_available_false_without_limit_or_below_limit(tmp_path):
    empty = tmp_path / "empty"
    store.init_store(empty)
    store.rebuild_index(empty, more_available=False)
    assert (_index(empty)["limit"], _index(empty)["more_available"]) == (None, False)
    assert conformance_problems(empty) == []

    results = _store_with(tmp_path, 2)
    store.rebuild_index(results, more_available=False)
    assert (_index(results)["limit"], _index(results)["more_available"]) == (None, False)
    assert conformance_problems(results) == []

    store.rebuild_index(results, limit=3, more_available=False)
    assert (_index(results)["limit"], _index(results)["more_available"]) == (3, False)
    assert conformance_problems(results) == []


def test_corrupt_run_with_explicit_more_available(tmp_path):
    results = _store_with(tmp_path, 3)
    (results / "runs" / _run_id(3) / RUN_FILE).write_text("{not json", encoding="utf-8")
    before = (results / "index.json").read_bytes()
    with pytest.warns(store.CorruptRunWarning), pytest.raises(store.IndexDescriptorError):
        store.rebuild_index(results, limit=3, more_available=True)
    assert (results / "index.json").read_bytes() == before

    # With 3 folders (1 corrupt, 2 readable) and limit=2, derived_more is False.
    with pytest.warns(store.CorruptRunWarning):
        store.rebuild_index(results, limit=2, more_available=False)
    assert (_index(results)["count"], _index(results)["more_available"]) == (2, False)

    # Conformance rejects more_available: true when corrupt run drops readable count below limit.
    bad = _index(results)
    bad["limit"] = 3
    bad["more_available"] = True
    (results / "index.json").write_text(json.dumps(bad), encoding="utf-8")
    assert conformance_problems(results) != []


def test_rebuild_refuses_inconsistent_more_available_when_index_missing(tmp_path):
    results = tmp_path / "results"
    (results / "runs").mkdir(parents=True)
    store.save_run(results, build_run(tmp_path, name="r1", run_id=_run_id(1)))
    (results / "index.json").unlink()
    with pytest.raises(store.IndexDescriptorError) as caught:
        store.rebuild_index(results, more_available=True)
    assert "more_available cannot be true without an integer limit" in str(caught.value)
    assert not (results / "index.json").exists()

    with pytest.raises(store.IndexDescriptorError) as caught_under:
        store.rebuild_index(results, limit=2, more_available=True)
    assert "omit more_available or lower limit to 1" in str(caught_under.value)
    assert not (results / "index.json").exists()


def test_cli_index_rebuild_more_available(tmp_path):
    results = _store_with(tmp_path, 2)
    runner = CliRunner()
    outcome = runner.invoke(
        results_cli,
        ["index", "rebuild", "--store", str(results), "--limit", "2", "--more-available", "--json"],
        catch_exceptions=False,
    )
    assert outcome.exit_code == 0
    payload = json.loads(outcome.output)
    assert (payload["count"], payload["limit"], payload["more_available"]) == (2, 2, True)
    assert conformance_problems(results) == []

    spaced = tmp_path / "my results"
    spaced.mkdir()
    no_limit = runner.invoke(
        results_cli, ["index", "rebuild", "--store", str(spaced), "--more-available"]
    )
    assert no_limit.exit_code == 2
    assert "--more-available requires --limit" in no_limit.output
    assert f"'{spaced}'" in no_limit.output

    under_limit = runner.invoke(
        results_cli,
        ["index", "rebuild", "--store", str(results), "--limit", "3", "--more-available"],
    )
    assert under_limit.exit_code == 1
    assert "more_available cannot be true" in under_limit.output

    store.save_run(results, build_run(tmp_path, name="r3", run_id=_run_id(3)))
    over_limit = runner.invoke(
        results_cli,
        ["index", "rebuild", "--store", str(results), "--limit", "2", "--more-available", "--json"],
        catch_exceptions=False,
    )
    assert over_limit.exit_code == 0
    over_payload = json.loads(over_limit.output)
    assert (over_payload["count"], over_payload["limit"], over_payload["more_available"]) == (
        2,
        2,
        True,
    )
    assert conformance_problems(results) == []
