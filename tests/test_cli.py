# SPDX-License-Identifier: Apache-2.0
import json
from pathlib import Path

from click.testing import CliRunner

from livingproof_results.cli import results

FIXTURE_STORE = Path(__file__).resolve().parents[1] / "fixtures" / "local"
FIXTURE_RUN_ID = "0193a8f0-0000-7000-8000-000000000001"


def test_help_lists_subcommands():
    runner = CliRunner()
    res = runner.invoke(results, ["--help"])
    assert res.exit_code == 0
    assert "list" in res.output
    assert "load" in res.output


def test_list_fixture_runs():
    runner = CliRunner()
    res = runner.invoke(results, ["list", "--store", str(FIXTURE_STORE)])
    assert res.exit_code == 0, res.output
    assert res.output.splitlines() == [FIXTURE_RUN_ID]


def test_load_fixture_run():
    runner = CliRunner()
    res = runner.invoke(results, ["load", FIXTURE_RUN_ID, "--store", str(FIXTURE_STORE)])
    assert res.exit_code == 0, res.output
    payload = json.loads(res.output)
    assert payload["id"] == FIXTURE_RUN_ID
    assert payload["outcome"] == "PASS"


def test_load_missing_run_fails_cleanly():
    runner = CliRunner()
    res = runner.invoke(results, ["load", "missing-run-id", "--store", str(FIXTURE_STORE)])
    assert res.exit_code != 0
    assert "not found" in res.output


def test_list_missing_store_fails_cleanly(tmp_path):
    runner = CliRunner()
    res = runner.invoke(results, ["list", "--store", str(tmp_path / "absent")])
    assert res.exit_code != 0
    assert "does not exist" in res.output
