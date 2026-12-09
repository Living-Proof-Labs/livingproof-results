# SPDX-License-Identifier: Apache-2.0
"""Protect the PR candidate and tagged release packaging contract."""

import json
import re
from pathlib import Path

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github/workflows"
ACTION_PATH = "Living-Proof-Labs/pypi-action/.github/actions/package-python"


def _job(workflow: str, job: str) -> str:
    source = (WORKFLOWS / workflow).read_text()
    match = re.search(rf"^  {job}:\n((?:[^\n]*\n)*?)(?=^  \S|\Z)", source, re.MULTILINE)
    assert match, f"{workflow} does not define {job}"
    return match[1]


def _package(job: str) -> tuple[str, str]:
    use = re.findall(rf"^        uses: {re.escape(ACTION_PATH)}@(\S+)", job, re.MULTILINE)
    assert len(use) == 1 and re.fullmatch(r"[0-9a-f]{40}", use[0])
    step = re.search(r"^        id: package\n((?:[^\n]*\n)*?)(?=^      - |\Z)", job, re.MULTILINE)
    assert step and f"{ACTION_PATH}@{use[0]}" in step[1]
    assert "out-dir: dist" in step[1]
    assert "smoke-import: livingproof_results" in step[1]
    return use[0], step[1]


def test_candidate_and_tagged_release_share_one_immutable_pin():
    candidate = _job("verify.yml", "package-candidate")
    release = _job("release.yml", "package")
    candidate_pin, candidate_step = _package(candidate)
    release_pin, release_step = _package(release)
    assert candidate_pin == release_pin
    assert "version: ${{ needs.release-candidate.outputs.pep440-version }}" in candidate_step
    assert "version:" not in release_step
    assert "ref: ${{ github.event.pull_request.head.sha || github.sha }}" in candidate
    assert "ref: ${{ needs.release.outputs.git-tag }}" in release
    assert 'test "$(git rev-parse HEAD)" = "$GITHUB_SHA"' in release
    assert 'test "$PACKAGE_VERSION" = "$RELEASE_VERSION"' in release


def test_candidate_artifact_is_required_on_pr_and_merge_group():
    candidate = _job("verify.yml", "package-candidate")
    gate = _job("verify.yml", "verification-gate")
    assert "needs: release-candidate" in candidate
    assert "!cancelled()" in candidate
    assert "github.event_name == 'pull_request' || github.event_name == 'merge_group'" in candidate
    assert "needs.release-candidate.result == 'skipped'" in candidate
    assert "needs.release-candidate.result == 'success'" in candidate
    for output in ("version", "wheel-name", "wheel-sha256"):
        assert f"{output}: ${{{{ steps.package.outputs.{output} }}}}" in candidate
    assert "artifact-id: ${{ steps.assets.outputs.artifact-id }}" in candidate
    assert "artifact-name: ${{ env.CANDIDATE_ARTIFACT }}" in candidate
    assert "path: dist/" in candidate
    needs = re.search(r"^    needs: \[([^\n]+)\]", gate, re.MULTILINE)
    required = re.search(r"^          required-jobs: ([^\n]+)", gate, re.MULTILINE)
    assert needs and required
    assert "package-candidate" in needs[1].split(", ")
    assert "package-candidate" in required[1].split(", ")
    skips = re.search(r"^          allowed-skips: '([^\n]+)'", gate, re.MULTILINE)
    assert skips
    assert json.loads(skips[1]) == {
        "push": ["release-candidate", "package-candidate"],
        "workflow_dispatch": ["release-candidate", "package-candidate"],
        "merge_group": ["release-candidate"],
    }


def test_system_test_is_non_required_and_uses_pinned_shared_workflow():
    system = _job("verify.yml", "system-test")
    gate = _job("verify.yml", "verification-gate")
    assert "name: system-test (not required)" in system
    assert "needs: [package-candidate]" in system
    assert "candidate-artifact: ${{ needs.package-candidate.outputs.artifact-name }}" in system
    assert "image-ref:" not in system
    use = re.search(
        r"^    uses: Living-Proof-Labs/livingproof/\.github/workflows/system-test\.yml@([0-9a-f]{40}) # v\d+\.\d+\.\d+$",
        system,
        re.MULTILINE,
    )
    assert use, (
        "system-test must pin Living-Proof-Labs/livingproof/.github/workflows/system-test.yml to a 40-hex SHA and tag comment"
    )
    needs = re.search(r"^    needs: \[([^\n]+)\]", gate, re.MULTILINE)
    required = re.search(r"^          required-jobs: ([^\n]+)", gate, re.MULTILINE)
    assert needs and required
    assert "system-test" not in needs[1].split(", ")
    assert "system-test" not in required[1].split(", ")
