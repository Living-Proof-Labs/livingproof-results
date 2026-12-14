# SPDX-License-Identifier: Apache-2.0
import json
import os
import re
import subprocess
import sys
import tomllib
import zipfile
from importlib.metadata import entry_points
from pathlib import Path

from packaging.requirements import Requirement
from packaging.version import Version

from conftest import GOLDEN_RUN, GOLDEN_RUN_ID, GOLDEN_STORE, LEGACY_GOLDEN_RUN, ROOT

SCHEMA_MEMBER = "livingproof_results/schema/run.schema.json"
GOLDEN_MEMBER = "livingproof_results/golden"

CLEAN_WHEEL_PROBE = """
import hashlib, json, sys
from importlib.metadata import entry_points
from importlib.resources import files
from jsonschema import Draft202012Validator
import livingproof_results
from livingproof_results import RunSnapshot, select_latest_snapshot, verify_run

schema = json.loads((files("livingproof_results") / "schema" / "run.schema.json").read_text("utf-8"))
golden = sys.argv[1]
legacy = sys.argv[2]
manifest = json.loads(open(golden + "/run.json", encoding="utf-8").read())
with open(legacy + "/run.json", "rb") as f:
    legacy_bytes = f.read()
legacy_manifest = json.loads(legacy_bytes)
snapshot = RunSnapshot.from_manifest(
    legacy_manifest, manifest_sha256=hashlib.sha256(legacy_bytes).hexdigest()
)
print(json.dumps({
    "package": livingproof_results.__file__,
    "schema_errors": [e.message for e in Draft202012Validator(schema).iter_errors(manifest)],
    "verified": verify_run(golden).id,
    "legacy_schema_errors": [
        e.message for e in Draft202012Validator(schema).iter_errors(legacy_manifest)
    ],
    "legacy_verified": verify_run(legacy).id,
    "legacy_selected_revision": select_latest_snapshot(snapshot.run_id, (snapshot,)).revision,
    "legacy_robot": legacy_manifest["provenance"]["robot"],
    "commands": sorted(f"{ep.name}={ep.value}" for ep in entry_points(group="livingproof.commands")),
    "capability": sorted(ep.name for ep in entry_points(group="livingproof.capability.commands")),
}))
"""

# Runs the shipped golden folder and every shipped bad fixture from the installed package.
CONFORMANCE_PROBE = """
import json, sys
from pathlib import Path
import livingproof_results
from livingproof_results import BAD_FIXTURES, conformance_problems, copy_golden, make_bad_fixture

work = Path(sys.argv[1])
golden = copy_golden(work / "golden")
bad = {}
for name, expected in BAD_FIXTURES.items():
    problems = conformance_problems(make_bad_fixture(name, work / name))
    bad[name] = any(expected in problem for problem in problems)
print(json.dumps({
    "package": livingproof_results.__file__,
    "golden": str(golden),
    "golden_problems": conformance_problems(golden),
    "bad": bad,
}))
"""


def _declared_requirements(wheel: Path) -> list[Requirement]:
    """Every Requires-Dist of the wheel that applies here, read from the wheel's own METADATA."""
    with zipfile.ZipFile(wheel) as archive:
        meta = next(n for n in archive.namelist() if n.endswith(".dist-info/METADATA"))
        lines = archive.read(meta).decode("utf-8").splitlines()
    requirements = [
        Requirement(line.split(":", 1)[1].strip())
        for line in lines
        if line.startswith("Requires-Dist:")
    ]
    return [r for r in requirements if r.marker is None or r.marker.evaluate({"extra": ""})]


def _floor(requirement: Requirement) -> Version:
    (spec,) = [s for s in requirement.specifier if s.operator == ">="]
    return Version(spec.version)


def test_entry_point_registered_under_livingproof_commands():
    eps = [ep for ep in entry_points(group="livingproof.commands") if ep.name == "results"]
    assert [ep.value for ep in eps] == ["livingproof_results.cli:results"]
    assert [
        ep
        for ep in entry_points(group="livingproof.capability.commands")
        if ep.value.startswith("livingproof_results")
    ] == []


def test_pyproject_license_files_exist():
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    license_files = pyproject["project"]["license-files"]
    assert license_files
    for rel in license_files:
        path = ROOT / rel
        assert path.is_file(), f"missing declared license file: {rel}"


def test_agents_md_names_no_commit_sha():
    text = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert re.search(r"\b[0-9a-f]{40}\b", text) is None


def test_clean_wheel_install_at_every_floor_ships_schema_entry_point_and_cli(tmp_path):
    dist_dir = tmp_path / "dist"
    subprocess.run(
        [sys.executable, "-m", "build", "--wheel", "--no-isolation", "--outdir", str(dist_dir)],
        cwd=ROOT,
        check=True,
    )
    (wheel,) = dist_dir.glob("livingproof_results-*.whl")
    with zipfile.ZipFile(wheel) as archive:
        shipped = archive.read(SCHEMA_MEMBER)
        meta = next(n for n in archive.namelist() if n.endswith(".dist-info/METADATA"))
        meta_text = archive.read(meta).decode("utf-8")
        assert "License-Expression: Apache-2.0" in meta_text.splitlines()
        license_member = next(
            (n for n in archive.namelist() if n.endswith(".dist-info/licenses/LICENSE")),
            None,
        )
        assert license_member is not None, "wheel missing dist-info/licenses/LICENSE"
        license_text = archive.read(license_member).decode("utf-8")
        assert "Apache License" in license_text
        assert "Version 2.0, January 2004" in license_text
        assert archive.read(license_member) == (ROOT / "LICENSE").read_bytes()
    assert shipped == (ROOT / "src" / SCHEMA_MEMBER).read_bytes()
    json.loads(shipped)
    golden_source = ROOT / "src" / GOLDEN_MEMBER
    golden_files = sorted(p for p in golden_source.rglob("*") if p.is_file())
    assert golden_files
    assert any(path.name == "observations.mcap" for path in golden_files)
    with zipfile.ZipFile(wheel) as archive:
        for path in golden_files:
            member = f"{GOLDEN_MEMBER}/{path.relative_to(golden_source).as_posix()}"
            assert archive.read(member) == path.read_bytes(), member

    venv_dir = tmp_path / "venv"
    subprocess.run(["uv", "venv", "--python", sys.executable, str(venv_dir)], check=True)
    bin_dir = venv_dir / ("Scripts" if os.name == "nt" else "bin")
    python = bin_dir / "python"
    cli_bin = bin_dir / "livingproof-results"
    # The wheel's own Requires-Dist lines are passed as direct requirements and the whole tree
    # resolves to its lowest versions, so every declared floor, and every floor those
    # dependencies declare in turn, has to install, import and work on this interpreter.
    requirements = _declared_requirements(wheel)
    assert {r.name for r in requirements} == {"click", "jsonschema"}
    subprocess.run(
        [
            "uv",
            "pip",
            "install",
            "--python",
            str(python),
            "--no-cache",
            "--resolution",
            "lowest",
            str(wheel),
            *(str(r) for r in requirements),
        ],
        check=True,
    )
    for requirement in requirements:
        installed = subprocess.run(
            [
                str(python),
                "-I",
                "-c",
                f"from importlib.metadata import version; print(version({requirement.name!r}))",
            ],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        assert Version(installed) == _floor(requirement), requirement.name

    probe = subprocess.run(
        [str(python), "-I", "-c", CLEAN_WHEEL_PROBE, str(GOLDEN_RUN), str(LEGACY_GOLDEN_RUN)],
        capture_output=True,
        text=True,
        check=False,
        cwd=tmp_path,
    )
    assert probe.returncode == 0, probe.stderr
    report = json.loads(probe.stdout)
    assert Path(report["package"]).is_relative_to(venv_dir)
    assert report["schema_errors"] == []
    assert report["verified"] == GOLDEN_RUN_ID
    assert report["legacy_schema_errors"] == []
    assert report["legacy_verified"] == GOLDEN_RUN_ID
    assert report["legacy_selected_revision"] == 1
    assert report["legacy_robot"] == "fixture-bot"
    assert report["commands"] == ["results=livingproof_results.cli:results"]
    assert report["capability"] == []
    # The PyPI prepare job runs this exact command against each staged distribution.
    subprocess.run(
        [str(python), "-I", str(ROOT / "tools" / "pypi_handoff.py"), "check-entry-points"],
        check=True,
        cwd=tmp_path,
    )

    def cli(*args):
        return subprocess.run(
            [str(cli_bin), *args], capture_output=True, text=True, check=True
        ).stdout

    assert cli("list", "--store", str(GOLDEN_STORE)).splitlines() == [GOLDEN_RUN_ID]
    work_store = tmp_path / "wheel-store"
    cli("init", "--store", str(work_store))
    cli("save", str(GOLDEN_RUN), "--store", str(work_store))
    loaded = tmp_path / "loaded"
    cli("load", GOLDEN_RUN_ID, "--store", str(work_store), "--dest", str(loaded))
    assert (loaded / "run.json").read_bytes() == (GOLDEN_RUN / "run.json").read_bytes()
    assert json.loads(cli("schema")) == json.loads(shipped)

    conformance_work = tmp_path / "conformance"
    conformance_work.mkdir()
    probe = subprocess.run(
        [str(python), "-I", "-c", CONFORMANCE_PROBE, str(conformance_work)],
        capture_output=True,
        text=True,
        check=False,
        cwd=tmp_path,
    )
    assert probe.returncode == 0, probe.stderr
    report = json.loads(probe.stdout)
    assert Path(report["package"]).is_relative_to(venv_dir)
    assert report["golden_problems"] == []
    assert report["bad"] and all(report["bad"].values()), report["bad"]
    golden_copy = report["golden"]
    assert cli("verify", golden_copy).splitlines() == [GOLDEN_RUN_ID]
    tampered = subprocess.run(
        [str(cli_bin), "verify", str(conformance_work / "tampered-hash")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert tampered.returncode == 1
    assert "sha256 mismatch" in tampered.stderr
