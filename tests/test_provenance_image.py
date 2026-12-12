# SPDX-License-Identifier: Apache-2.0
"""provenance.image: the livingproof image a run ran in (verifier#64)."""

import json

import pytest
from jsonschema import Draft202012Validator

from conftest import GOLDEN_RUN
from livingproof_results import RunVerificationError, assert_conforms, load_schema, verify_run
from livingproof_results.run import schema_errors

DIGEST = "sha256:" + "0123456789abcdef" * 4
FULL_IMAGE = {
    "version": "6.0.0",
    "ref": f"ghcr.io/living-proof-labs/livingproof:6.0.0@{DIGEST}",
    "digest": DIGEST,
}


def _golden() -> dict:
    return json.loads((GOLDEN_RUN / "run.json").read_text(encoding="utf-8"))


def _with_image(image) -> dict:
    manifest = _golden()
    manifest["provenance"]["image"] = image
    return manifest


def _violations(manifest: dict) -> list[tuple[str, tuple]]:
    validator = Draft202012Validator(load_schema())
    return [
        (error.validator, tuple(error.absolute_path)) for error in validator.iter_errors(manifest)
    ]


def _write_run(tmp_path, manifest: dict):
    import shutil

    run_dir = tmp_path / GOLDEN_RUN.name
    shutil.copytree(GOLDEN_RUN, run_dir)
    (run_dir / "run.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return run_dir


@pytest.mark.parametrize(
    "image",
    [FULL_IMAGE, {"version": "6.0.0"}, {"version": "6.0.0", "ref": FULL_IMAGE["ref"]}],
    ids=["full", "version-only", "version-and-ref"],
)
def test_valid_image_is_accepted_on_every_path(tmp_path, image):
    manifest = _with_image(image)
    assert _violations(manifest) == []
    assert schema_errors(manifest) == []
    run_dir = _write_run(tmp_path, manifest)
    assert verify_run(run_dir).manifest["provenance"]["image"] == image
    assert_conforms(run_dir)


def test_run_without_image_stays_valid():
    manifest = _golden()
    assert "image" not in manifest["provenance"]
    assert _violations(manifest) == []


# (image, schema keyword, path of the offending value)
INVALID = {
    "unknown-key": (
        {**FULL_IMAGE, "bogus": 1},
        "additionalProperties",
        ("provenance", "image"),
    ),
    "missing-version": ({"ref": FULL_IMAGE["ref"]}, "required", ("provenance", "image")),
    "empty-version": ({"version": ""}, "minLength", ("provenance", "image", "version")),
    "non-string-version": ({"version": 6}, "type", ("provenance", "image", "version")),
    "null-version": ({"version": None}, "type", ("provenance", "image", "version")),
    "empty-ref": ({"version": "6.0.0", "ref": ""}, "minLength", ("provenance", "image", "ref")),
    "null-ref": ({"version": "6.0.0", "ref": None}, "type", ("provenance", "image", "ref")),
    "null-digest": (
        {"version": "6.0.0", "digest": None},
        "type",
        ("provenance", "image", "digest"),
    ),
    "short-digest": (
        {"version": "6.0.0", "digest": "sha256:abc"},
        "pattern",
        ("provenance", "image", "digest"),
    ),
    "uppercase-digest": (
        {"version": "6.0.0", "digest": DIGEST.upper()},
        "pattern",
        ("provenance", "image", "digest"),
    ),
    "digest-without-algorithm": (
        {"version": "6.0.0", "digest": DIGEST.removeprefix("sha256:")},
        "pattern",
        ("provenance", "image", "digest"),
    ),
    "digest-with-trailing-newline": (
        {"version": "6.0.0", "digest": DIGEST + "\n"},
        "pattern",
        ("provenance", "image", "digest"),
    ),
    "null-image": (None, "type", ("provenance", "image")),
    "string-image": ("6.0.0", "type", ("provenance", "image")),
}


@pytest.mark.parametrize("case", INVALID)
def test_invalid_image_is_refused(tmp_path, case):
    image, keyword, path = INVALID[case]
    manifest = _with_image(image)
    assert _violations(manifest) == [(keyword, path)]
    with pytest.raises(RunVerificationError) as raised:
        verify_run(_write_run(tmp_path, manifest))
    assert any("provenance/image" in problem for problem in raised.value.problems)
