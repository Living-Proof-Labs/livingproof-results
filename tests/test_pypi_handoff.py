# SPDX-License-Identifier: Apache-2.0
import hashlib
import importlib.metadata
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "pypi_handoff", Path(__file__).resolve().parents[1] / "tools" / "pypi_handoff.py"
)
assert SPEC is not None and SPEC.loader is not None
handoff = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(handoff)


def test_eligible_tags():
    assert not handoff.eligible("v1.0.0")
    assert handoff.eligible("v1.0.1")
    assert not handoff.eligible("v1.1.0-rc.1")


def test_stage_verifies_checksums_and_digests(tmp_path):
    downloads = tmp_path / "downloads"
    downloads.mkdir()
    wheel = downloads / "livingproof_results-1.0.1-py3-none-any.whl"
    sdist = downloads / "livingproof_results-1.0.1.tar.gz"
    wheel.write_bytes(b"wheel-bytes")
    sdist.write_bytes(b"sdist-bytes")
    w_sha = hashlib.sha256(b"wheel-bytes").hexdigest()
    s_sha = hashlib.sha256(b"sdist-bytes").hexdigest()
    (downloads / "SHA256SUMS").write_text(
        f"{w_sha}  {wheel.name}\n{s_sha}  {sdist.name}\n", encoding="utf-8"
    )
    release_json = tmp_path / "release.json"
    release_json.write_text(
        json.dumps(
            {
                "html_url": "https://github.com/Living-Proof-Labs/livingproof-results/releases/tag/v1.0.1",
                "draft": False,
                "prerelease": False,
                "assets": [
                    {"name": wheel.name, "state": "uploaded", "digest": f"sha256:{w_sha}"},
                    {"name": sdist.name, "state": "uploaded", "digest": f"sha256:{s_sha}"},
                ],
            }
        ),
        encoding="utf-8",
    )
    out = tmp_path / "staged"
    checksums = handoff.stage(release_json, downloads, out, "v1.0.1", "a" * 40)
    assert f"{w_sha}  {wheel.name}\n" in checksums
    assert (out / wheel.name).read_bytes() == b"wheel-bytes"


def test_stage_rejects_mismatch(tmp_path):
    downloads = tmp_path / "downloads"
    downloads.mkdir()
    wheel = downloads / "livingproof_results-1.0.1-py3-none-any.whl"
    sdist = downloads / "livingproof_results-1.0.1.tar.gz"
    wheel.write_bytes(b"wheel-bytes")
    sdist.write_bytes(b"sdist-bytes")
    (downloads / "SHA256SUMS").write_text(f"{'0' * 64}  {wheel.name}\n", encoding="utf-8")
    release_json = tmp_path / "release.json"
    release_json.write_text(
        json.dumps(
            {
                "html_url": "https://github.com/Living-Proof-Labs/livingproof-results/releases/tag/v1.0.1",
                "draft": False,
                "prerelease": False,
                "assets": [],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Checksum mismatch"):
        handoff.stage(release_json, downloads, tmp_path / "staged", "v1.0.1", "a" * 40)


def _installed_entry_points(tmp_path, entry_points_txt):
    dist_info = tmp_path / "livingproof_results-2.0.1.dist-info"
    dist_info.mkdir()
    (dist_info / "METADATA").write_text(
        "Metadata-Version: 2.4\nName: livingproof-results\nVersion: 2.0.1\n", encoding="utf-8"
    )
    (dist_info / "entry_points.txt").write_text(entry_points_txt, encoding="utf-8")
    return importlib.metadata.Distribution.at(dist_info).entry_points


def test_check_entry_points_accepts_root_command_group(tmp_path):
    handoff.check_entry_points(
        _installed_entry_points(
            tmp_path,
            "[console_scripts]\nlivingproof-results = livingproof_results.cli:results\n\n"
            "[livingproof.commands]\nresults = livingproof_results.cli:results\n",
        )
    )


def test_check_entry_points_rejects_only_retired_capability_group(tmp_path):
    with pytest.raises(ValueError, match=r"under livingproof\.commands"):
        handoff.check_entry_points(
            _installed_entry_points(
                tmp_path,
                "[livingproof.capability.commands]\nresults = livingproof_results.cli:results\n",
            )
        )


def test_check_entry_points_rejects_leftover_retired_registration(tmp_path):
    with pytest.raises(ValueError, match="retired group livingproof.capability.commands"):
        handoff.check_entry_points(
            _installed_entry_points(
                tmp_path,
                "[livingproof.commands]\nresults = livingproof_results.cli:results\n\n"
                "[livingproof.capability.commands]\nresults = livingproof_results.cli:results\n",
            )
        )


def test_check_entry_points_rejects_wrong_target(tmp_path):
    with pytest.raises(ValueError, match="found"):
        handoff.check_entry_points(
            _installed_entry_points(
                tmp_path, "[livingproof.commands]\nresults = livingproof_results.other:results\n"
            )
        )


@pytest.mark.parametrize(
    ("entry_points_txt", "ok"),
    [
        ("[livingproof.commands]\nresults = livingproof_results.cli:results\n", True),
        ("[livingproof.capability.commands]\nresults = livingproof_results.cli:results\n", False),
    ],
    ids=["root-group", "retired-group-only"],
)
def test_check_entry_points_command_checks_installed_metadata(tmp_path, entry_points_txt, ok):
    # The shadowing dist-info on PYTHONPATH is what the subcommand's interpreter sees.
    _installed_entry_points(tmp_path, entry_points_txt)
    result = subprocess.run(
        [sys.executable, str(SPEC.origin), "check-entry-points"],
        env={**os.environ, "PYTHONPATH": str(tmp_path)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert (result.returncode == 0) is ok, result.stderr
    if not ok:
        assert "under livingproof.commands, found []" in result.stderr
