# SPDX-License-Identifier: Apache-2.0
"""Select the current revision from already verified run snapshots."""

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from uuid import UUID


class SnapshotConflictError(ValueError):
    """Two verified manifests claim the same run ID and revision with different bytes."""


def _check_run_id(run_id: str) -> None:
    if not isinstance(run_id, str):
        raise TypeError(f"Expected a lowercase UUIDv7 run ID, got {run_id!r}.")
    try:
        parsed = UUID(run_id)
    except ValueError as exc:
        raise ValueError(f"Expected a lowercase UUIDv7 run ID, got {run_id!r}.") from exc
    if parsed.version != 7 or str(parsed) != run_id:
        raise ValueError(f"Expected a lowercase UUIDv7 run ID, got {run_id!r}.")


@dataclass(frozen=True)
class RunSnapshot:
    """Identity of a verified run snapshot, independent of its storage location.

    The digest is SHA-256 of the exact validated manifest bytes, not of a transport
    archive. A manifest binds its files by digest, so callers must verify those files
    before treating the snapshot as an accepted candidate.
    """

    run_id: str
    manifest_sha256: str
    revision: int = 1

    def __post_init__(self) -> None:
        _check_run_id(self.run_id)
        if type(self.revision) is not int or self.revision < 1:
            raise ValueError(f"Expected a positive integer revision, got {self.revision!r}.")
        if not isinstance(self.manifest_sha256, str) or not re.fullmatch(
            r"[0-9a-f]{64}", self.manifest_sha256
        ):
            raise ValueError("Expected a lowercase manifest SHA-256 digest.")

    @classmethod
    def from_manifest(
        cls, manifest: Mapping[str, object], *, manifest_sha256: str
    ) -> "RunSnapshot":
        """Read snapshot identity from a verified manifest without changing it.

        Only the identity fields are checked here. Full manifest and evidence validation
        belongs to the caller. A legacy manifest with no revision is revision 1.
        """
        run_id = manifest.get("id")
        if not isinstance(run_id, str):
            raise TypeError("Expected a run ID in the verified manifest.")
        revision = manifest.get("revision", 1)
        if type(revision) is not int:
            raise ValueError(f"Expected a positive integer revision, got {revision!r}.")
        return cls(run_id=run_id, manifest_sha256=manifest_sha256, revision=revision)


def select_latest_snapshot(run_id: str, candidates: Iterable[RunSnapshot]) -> RunSnapshot:
    """Return the highest revision for a run from a complete set of accepted candidates.

    Other run IDs are ignored. Identical copies collapse, but different digests claiming
    the same revision are a conflict, even if a higher revision is present. Raise
    LookupError when there are no candidates for the run. If the source is unavailable
    or incomplete, the caller must raise instead of silently omitting candidates.
    """
    _check_run_id(run_id)
    by_revision: dict[int, RunSnapshot] = {}
    for candidate in candidates:
        if candidate.run_id != run_id:
            continue
        previous = by_revision.setdefault(candidate.revision, candidate)
        if previous.manifest_sha256 != candidate.manifest_sha256:
            raise SnapshotConflictError(
                f"Run {run_id} revision {candidate.revision} has conflicting manifest digests."
            )
    if not by_revision:
        raise LookupError(f"No accepted snapshots found for run {run_id}.")
    return by_revision[max(by_revision)]
