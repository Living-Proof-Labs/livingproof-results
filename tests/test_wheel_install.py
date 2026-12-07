# SPDX-License-Identifier: Apache-2.0
import json
import os
import subprocess
import sys
from importlib.metadata import entry_points
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURE_STORE = ROOT / "fixtures" / "local"
FIXTURE_RUN_ID = "0193a8f0-0000-7000-8000-000000000001"


def test_entry_point_registered():
    eps = [
        ep for ep in entry_points(group="livingproof.capability.commands") if ep.name == "results"
    ]
    assert len(eps) == 1
    assert eps[0].value == "livingproof_results.cli:results"


def test_clean_wheel_install_and_cli(tmp_path):
    dist_dir = tmp_path / "dist"
    subprocess.run(
        [sys.executable, "-m", "build", "--wheel", "--no-isolation", "--outdir", str(dist_dir)],
        cwd=ROOT,
        check=True,
    )
    (wheel,) = dist_dir.glob("livingproof_results-*.whl")

    venv_dir = tmp_path / "venv"
    subprocess.run(["uv", "venv", "--python", sys.executable, str(venv_dir)], check=True)
    bin_dir = venv_dir / ("Scripts" if os.name == "nt" else "bin")
    python = bin_dir / "python"
    cli_bin = bin_dir / "livingproof-results"

    subprocess.run(
        ["uv", "pip", "install", "--python", str(python), "--no-cache", str(wheel)],
        check=True,
    )

    help_res = subprocess.run([str(cli_bin), "--help"], capture_output=True, text=True, check=True)
    assert "list" in help_res.stdout
    assert "load" in help_res.stdout

    list_res = subprocess.run(
        [str(cli_bin), "list", "--store", str(FIXTURE_STORE)],
        capture_output=True,
        text=True,
        check=True,
    )
    assert list_res.stdout.splitlines() == [FIXTURE_RUN_ID]

    load_res = subprocess.run(
        [str(cli_bin), "load", FIXTURE_RUN_ID, "--store", str(FIXTURE_STORE)],
        capture_output=True,
        text=True,
        check=True,
    )
    assert FIXTURE_RUN_ID in load_res.stdout

    work_store = tmp_path / "wheel-store"
    subprocess.run([str(cli_bin), "init", "--store", str(work_store)], check=True)
    subprocess.run(
        [str(cli_bin), "save", "wheel-run", "--store", str(work_store), "--file", "-"],
        input=json.dumps({"wheel": True}),
        text=True,
        check=True,
    )
    idx_path_res = subprocess.run(
        [str(cli_bin), "index", "path", "--store", str(work_store)],
        capture_output=True,
        text=True,
        check=True,
    )
    assert Path(idx_path_res.stdout.strip()).is_file()

    idx_show_res = subprocess.run(
        [str(cli_bin), "index", "show", "--store", str(work_store)],
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(idx_show_res.stdout)["items"] == [{"id": "wheel-run"}]

    subprocess.run([str(cli_bin), "delete", "wheel-run", "--store", str(work_store)], check=True)
