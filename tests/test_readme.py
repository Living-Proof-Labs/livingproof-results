# SPDX-License-Identifier: Apache-2.0
from conftest import ROOT


def test_readme_marks_the_legacy_robot_string_deprecated():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "A string `robot` is deprecated." in text
    assert "Writers emit the object form" in text
    assert "no longer accepted" not in text


def test_readme_describes_shipped_github_actions_store_adapter():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "https://github.com/Living-Proof-Labs/livingproof-results-github-actions" in text
    for term in ("`stage`", "`list`", "`load`", "`action.yml`", "`actions/upload-artifact`"):
        assert term in text, f"README.md missing shipped store adapter term {term}"
    for stale in (
        "Store adapter** (to own)",
        "will be the first adapter",
        "Adapters will push and pull",
    ):
        assert stale not in text, f"README.md still contains stale planned wording: {stale}"
    for line in text.splitlines():
        if "livingproof-results-github-actions" in line:
            lower = line.lower()
            assert "planned" not in lower, line
            assert "will be" not in lower, line


def test_readme_documents_provenance_simulator_next_to_robot():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    lines = text.splitlines()
    robot = next(i for i, line in enumerate(lines) if "`provenance.robot` is optional" in line)
    simulator = next(
        i for i, line in enumerate(lines) if "`provenance.simulator` is optional" in line
    )
    assert simulator == robot + 1
    for term in ("`name`", "`distribution`", "`version`", "`entry_point`", "`module:attr`"):
        assert term in lines[simulator], term
    assert "^[a-z][a-z0-9\\-]*$(?!\\n)" in lines[simulator]
