# SPDX-License-Identifier: Apache-2.0
"""provenance.installed_packages: wheels explicitly installed before a run (verify-action#34)."""

import json
import shutil

import pytest
from jsonschema import Draft202012Validator

from conftest import GOLDEN_RUN
from livingproof_results import (
    RunVerificationError,
    RunWriter,
    assert_conforms,
    load_schema,
    verify_run,
)
from livingproof_results.run import schema_errors

DIGEST_A = "0123456789abcdef" * 4
DIGEST_B = "fedcba9876543210" * 4
PACKAGE_A = {
    "name": "livingproof-verifier",
    "version": "20.8.1",
    "wheel": "livingproof_verifier-20.8.1-py3-none-any.whl",
    "sha256": DIGEST_A,
}
PACKAGE_B = {
    "name": "torch",
    "version": "2.15.0+cpu",
    "wheel": "torch-2.15.0+cpu-cp312-cp312-manylinux_2_17_x86_64.whl",
    "sha256": DIGEST_B,
}


def _golden() -> dict:
    return json.loads((GOLDEN_RUN / "run.json").read_text(encoding="utf-8"))


def _with_packages(installed_packages) -> dict:
    manifest = _golden()
    manifest["provenance"]["installed_packages"] = installed_packages
    return manifest


def _violations(manifest: dict) -> list[tuple[str, tuple]]:
    validator = Draft202012Validator(load_schema())
    return [
        (error.validator, tuple(error.absolute_path)) for error in validator.iter_errors(manifest)
    ]


def _write_run(tmp_path, manifest: dict):
    run_dir = tmp_path / GOLDEN_RUN.name
    shutil.copytree(GOLDEN_RUN, run_dir)
    (run_dir / "run.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return run_dir


@pytest.mark.parametrize(
    "packages",
    [[PACKAGE_A], [PACKAGE_A, PACKAGE_B]],
    ids=["single", "multiple"],
)
def test_valid_installed_packages_are_accepted_on_every_path(tmp_path, packages):
    manifest = _with_packages(packages)
    assert _violations(manifest) == []
    assert schema_errors(manifest) == []
    run_dir = _write_run(tmp_path, manifest)
    assert verify_run(run_dir).manifest["provenance"]["installed_packages"] == packages
    assert_conforms(run_dir)

    writer_dir = tmp_path / "writer"
    RunWriter(writer_dir).finish(
        trial="t",
        verdict="PASS",
        started_at="2026-12-17T00:00:00Z",
        provenance={"installed_packages": packages},
    )
    assert verify_run(writer_dir).manifest["provenance"]["installed_packages"] == packages


def test_run_without_installed_packages_stays_valid():
    manifest = _golden()
    assert "installed_packages" not in manifest["provenance"]
    assert _violations(manifest) == []


INVALID = {
    "empty-list": ([], [("minItems", ("provenance", "installed_packages"))]),
    "null": (None, [("type", ("provenance", "installed_packages"))]),
    "object-not-array": (PACKAGE_A, [("type", ("provenance", "installed_packages"))]),
    "non-object-item": (
        ["livingproof-verifier"],
        [("type", ("provenance", "installed_packages", 0))],
    ),
    "unknown-key": (
        [{**PACKAGE_A, "bogus": 1}],
        [("additionalProperties", ("provenance", "installed_packages", 0))],
    ),
    "missing-name": (
        [{k: v for k, v in PACKAGE_A.items() if k != "name"}],
        [("required", ("provenance", "installed_packages", 0))],
    ),
    "missing-version": (
        [{k: v for k, v in PACKAGE_A.items() if k != "version"}],
        [("required", ("provenance", "installed_packages", 0))],
    ),
    "missing-wheel": (
        [{k: v for k, v in PACKAGE_A.items() if k != "wheel"}],
        [("required", ("provenance", "installed_packages", 0))],
    ),
    "missing-sha256": (
        [{k: v for k, v in PACKAGE_A.items() if k != "sha256"}],
        [("required", ("provenance", "installed_packages", 0))],
    ),
    "empty-name": (
        [{**PACKAGE_A, "name": ""}],
        [
            ("minLength", ("provenance", "installed_packages", 0, "name")),
            ("pattern", ("provenance", "installed_packages", 0, "name")),
        ],
    ),
    "blank-name": (
        [{**PACKAGE_A, "name": "   "}],
        [("pattern", ("provenance", "installed_packages", 0, "name"))],
    ),
    "empty-version": (
        [{**PACKAGE_A, "version": ""}],
        [
            ("minLength", ("provenance", "installed_packages", 0, "version")),
            ("pattern", ("provenance", "installed_packages", 0, "version")),
        ],
    ),
    "blank-version": (
        [{**PACKAGE_A, "version": " \t "}],
        [("pattern", ("provenance", "installed_packages", 0, "version"))],
    ),
    "empty-wheel": (
        [{**PACKAGE_A, "wheel": ""}],
        [
            ("minLength", ("provenance", "installed_packages", 0, "wheel")),
            ("pattern", ("provenance", "installed_packages", 0, "wheel")),
        ],
    ),
    "wheel-with-slash": (
        [{**PACKAGE_A, "wheel": "dist/pkg-1.0-py3-none-any.whl"}],
        [("pattern", ("provenance", "installed_packages", 0, "wheel"))],
    ),
    "wheel-with-backslash": (
        [{**PACKAGE_A, "wheel": "dist\\pkg-1.0-py3-none-any.whl"}],
        [("pattern", ("provenance", "installed_packages", 0, "wheel"))],
    ),
    "wheel-dotdot": (
        [{**PACKAGE_A, "wheel": "../pkg-1.0-py3-none-any.whl"}],
        [("pattern", ("provenance", "installed_packages", 0, "wheel"))],
    ),
    "wheel-not-whl": (
        [{**PACKAGE_A, "wheel": "pkg-1.0.tar.gz"}],
        [("pattern", ("provenance", "installed_packages", 0, "wheel"))],
    ),
    "wheel-trailing-newline": (
        [{**PACKAGE_A, "wheel": PACKAGE_A["wheel"] + "\n"}],
        [("pattern", ("provenance", "installed_packages", 0, "wheel"))],
    ),
    "uppercase-sha256": (
        [{**PACKAGE_A, "sha256": DIGEST_A.upper()}],
        [("pattern", ("provenance", "installed_packages", 0, "sha256"))],
    ),
    "short-sha256": (
        [{**PACKAGE_A, "sha256": "abc"}],
        [("pattern", ("provenance", "installed_packages", 0, "sha256"))],
    ),
    "prefixed-sha256": (
        [{**PACKAGE_A, "sha256": f"sha256:{DIGEST_A}"}],
        [("pattern", ("provenance", "installed_packages", 0, "sha256"))],
    ),
    "sha256-trailing-newline": (
        [{**PACKAGE_A, "sha256": f"{DIGEST_A}\n"}],
        [("pattern", ("provenance", "installed_packages", 0, "sha256"))],
    ),
}


@pytest.mark.parametrize("case", INVALID)
def test_invalid_installed_packages_are_refused(tmp_path, case):
    packages, expected = INVALID[case]
    manifest = _with_packages(packages)
    assert _violations(manifest) == expected
    with pytest.raises(RunVerificationError) as raised:
        verify_run(_write_run(tmp_path, manifest))
    assert any("provenance/installed_packages" in problem for problem in raised.value.problems)
