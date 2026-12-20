# SPDX-License-Identifier: Apache-2.0
"""The ``run.json`` contract: shipped schema, writer, reader and verify.

``run.json`` lists every file in a run folder (with its role, SHA-256 and media type) and
carries the run-level fields. A folder without ``run.json`` is not a run.
"""

import calendar
import hashlib
import json
import mimetypes
import os
import re
import secrets
import shutil
import stat
import tempfile
import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import cache
from importlib.resources import files
from pathlib import Path, PurePosixPath
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker

RUN_FORMAT = "livingproof-run-result/2.0.0"
RUN_FILE = "run.json"
SCHEMA_RESOURCE = ("schema", "run.schema.json")
ROLE_FILE = "file"
ROLE_EVALUATOR_RESULT = "evaluator-result"
ROLE_EVALUATOR_OUTPUT = "evaluator-output"
ROLE_EVIDENCE_MANIFEST = "evidence-manifest"
ROLE_OBSERVATION = "observation"
ROLE_THRESHOLDS = "thresholds"
ROLE_STOP_RECORD = "stop-record"
ROLE_VIDEO = "video"
ROLE_REVIEW_INSTRUCTIONS = "review-instructions"
ROLE_LIVE_RECORD = "live-record"
# Every named role. The schema's role enum lists the same values; any other role must
# carry the x- prefix.
ROLES = (
    ROLE_FILE,
    ROLE_EVALUATOR_RESULT,
    ROLE_EVALUATOR_OUTPUT,
    ROLE_EVIDENCE_MANIFEST,
    ROLE_OBSERVATION,
    ROLE_THRESHOLDS,
    ROLE_STOP_RECORD,
    ROLE_VIDEO,
    ROLE_REVIEW_INSTRUCTIONS,
    ROLE_LIVE_RECORD,
)
DEFAULT_MEDIA_TYPE = "application/octet-stream"
_EXTRA_MEDIA_TYPES = {
    ".mcap": "application/x-mcap",
    ".jsonl": "application/x-ndjson",
    ".ndjson": "application/x-ndjson",
    ".md": "text/markdown",
    ".yaml": "application/yaml",
    ".yml": "application/yaml",
    ".webm": "video/webm",
    ".log": "text/plain",
}
# Built-in tables only, so the result never depends on the host's /etc/mime.types.
_MIME = mimetypes.MimeTypes(filenames=())

_RFC3339_DATE_TIME = re.compile(
    r"^([0-9]{4})-([0-9]{2})-([0-9]{2})[Tt]"
    r"([0-9]{2}):([0-9]{2}):([0-9]{2})(?:\.[0-9]+)?"
    r"(?:[Zz]|([+\-])([0-9]{2}):([0-9]{2}))$(?!\n)",
    re.ASCII,
)


def _is_rfc3339_datetime(instance: object) -> bool:
    if not isinstance(instance, str):
        return True
    match = _RFC3339_DATE_TIME.match(instance)
    if match is None:
        return False
    year, month, day, hour, minute, second, sign, off_hour, off_minute = match.groups()
    month_num = int(month)
    day_num = int(day)
    if not 1 <= month_num <= 12:
        return False
    if not 1 <= day_num <= calendar.monthrange(int(year), month_num)[1]:
        return False
    if not (0 <= int(hour) <= 23 and 0 <= int(minute) <= 59 and 0 <= int(second) <= 59):
        return False
    if sign is not None:
        return 0 <= int(off_hour) <= 23 and 0 <= int(off_minute) <= 59
    return True


def _build_format_checker() -> FormatChecker:
    checker = FormatChecker(formats=())
    checker.checkers = dict(Draft202012Validator.FORMAT_CHECKER.checkers)
    checker.checks("date-time")(_is_rfc3339_datetime)
    return checker


FORMAT_CHECKER = _build_format_checker()


class RunVerificationError(ValueError):
    """Raised when a run folder does not satisfy the ``run.json`` contract."""

    def __init__(self, folder: Path, problems: list[str]) -> None:
        self.folder = folder
        self.problems = problems
        super().__init__(f"Run folder {folder} failed verification: " + "; ".join(problems))


def schema_text() -> str:
    """Return the shipped ``run.schema.json`` text exactly as packaged."""
    resource = files("livingproof_results")
    for part in SCHEMA_RESOURCE:
        resource = resource / part
    return resource.read_text(encoding="utf-8")


@cache
def _schema() -> dict[str, Any]:
    return json.loads(schema_text())


def load_schema() -> dict[str, Any]:
    """Return a copy of the shipped ``run.json`` JSON Schema."""
    return json.loads(schema_text())


def schema_errors(manifest: Any) -> list[str]:
    """Return schema violations of ``manifest`` against the shipped schema (empty if valid)."""
    validator = Draft202012Validator(_schema(), format_checker=FORMAT_CHECKER)
    errors = sorted(validator.iter_errors(manifest), key=lambda e: list(e.absolute_path))
    messages = [
        f"schema: {'/'.join(str(p) for p in error.absolute_path) or '<root>'}: {error.message}"
        for error in errors
    ]
    if (
        not messages
        and isinstance(manifest, dict)
        and "revision" in manifest
        and type(manifest["revision"]) is not int
    ):
        messages.append("schema: revision: expected a positive integer revision")
    return messages


def is_valid_role(role: Any) -> bool:
    """Return whether role is a named role or an x- prefixed one, per the schema."""
    return Draft202012Validator(_schema()["$defs"]["role"]).is_valid(role)


def uuid7() -> str:
    """Return a new lowercase UUIDv7 string (time-ordered)."""
    millis = time.time_ns() // 1_000_000
    value = (millis & ((1 << 48) - 1)) << 80
    value |= 0x7 << 76
    value |= secrets.randbits(12) << 64
    value |= 0b10 << 62
    value |= secrets.randbits(62)
    hexed = f"{value:032x}"
    return f"{hexed[:8]}-{hexed[8:12]}-{hexed[12:16]}-{hexed[16:20]}-{hexed[20:]}"


def media_type_for(path: str | Path) -> str:
    """Return the media type for a file name, deterministic across hosts."""
    name = str(path)
    suffix = PurePosixPath(name).suffix.lower()
    if suffix in _EXTRA_MEDIA_TYPES:
        return _EXTRA_MEDIA_TYPES[suffix]
    guessed, _ = _MIME.guess_type(name, strict=False)
    return guessed or DEFAULT_MEDIA_TYPE


def sha256_file(path: Path, *, follow_symlinks: bool = True) -> str:
    """Return the hex SHA-256 of a file's bytes.

    With ``follow_symlinks=False`` the final path component is opened with ``O_NOFOLLOW``
    where the platform has it, so a file swapped for a link after checking is refused.
    """
    digest = hashlib.sha256()
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0)
    if not follow_symlinks:
        flags |= getattr(os, "O_NOFOLLOW", 0)
    with os.fdopen(os.open(path, flags), "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def check_relative_path(relative: str) -> PurePosixPath:
    """Validate a canonical run-relative path and return it.

    Refuses non-strings, empty paths, absolute paths, backslashes, ``.``/``..``/empty
    segments and ``run.json`` itself.
    """
    if not isinstance(relative, str) or relative == "":
        raise ValueError(f"Run path must be a non-empty string, got {relative!r}.")
    if "\\" in relative:
        raise ValueError(f"Run path must use forward slashes, got {relative!r}.")
    if "\x00" in relative:
        raise ValueError(f"Run path must not contain NUL, got {relative!r}.")
    if relative.startswith("/") or PurePosixPath(relative).is_absolute():
        raise ValueError(f"Run path must be relative, got {relative!r}.")
    if len(relative) >= 2 and relative[1] == ":":
        raise ValueError(f"Run path must not carry a drive, got {relative!r}.")
    segments = relative.split("/")
    if any(segment == ".." for segment in segments):
        raise ValueError(f"Run path must not contain '..', got {relative!r}.")
    if any(segment in ("", ".") for segment in segments):
        raise ValueError(
            f"Run path must be canonical (no '.' or empty segments), got {relative!r}."
        )
    if relative == RUN_FILE:
        raise ValueError("run.json cannot be an artifact path.")
    return PurePosixPath(relative)


def resolve_in_folder(folder: Path, relative: str) -> Path:
    """Return ``folder/relative`` after refusing unsafe paths, symlink escapes and symlinks.

    A symlink anywhere on the path (the file or any of its parent folders inside the run
    folder) is refused even when it points inside the run folder, so copying, uploading
    or serving a listed path never follows a link.
    """
    rel = check_relative_path(relative)
    target = folder.joinpath(*rel.parts)
    root = folder.resolve()
    try:
        target.resolve().relative_to(root)
    except ValueError as exc:
        raise ValueError(f"Run path {relative!r} escapes the run folder.") from exc
    current = folder
    for part in rel.parts:
        current = current / part
        if current.is_symlink():
            linked = current.relative_to(folder).as_posix()
            raise ValueError(f"Run path {relative!r} is a symlink at {linked!r}.")
    return target


def _check_segment(value: str, label: str) -> str:
    if not isinstance(value, str) or not value or "/" in value or "\\" in value:
        raise ValueError(f"{label} {value!r} cannot be used in the default layout; pass dest.")
    if value in (".", ".."):
        raise ValueError(f"{label} {value!r} cannot be used in the default layout; pass dest.")
    return value


def default_layout(
    source_name: str,
    role: str,
    *,
    producer: str | None = None,
) -> str:
    """Return the default run-relative path for a file.

    - ``evaluator-result`` with evaluator producer: ``evaluators/<producer>/result<suffix>``
    - otherwise ``[evaluators/<producer>/][<role>/]<name>``, where the role folder is
      omitted for role ``file``.
    """
    name = _check_segment(source_name, "File name")
    evaluator = producer if producer is not None and producer != "verifier" else None
    if role == ROLE_EVALUATOR_RESULT and evaluator:
        suffix = "".join(PurePosixPath(name).suffixes)
        return f"evaluators/{_check_segment(evaluator, 'Producer')}/result{suffix}"
    parts: list[str] = []
    if evaluator is not None:
        parts += ["evaluators", _check_segment(evaluator, "Producer")]
    if role != ROLE_FILE:
        parts.append(_check_segment(role, "Role"))
    parts.append(name)
    return "/".join(parts)


def _utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _copy_file(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as dst, source.open("rb") as src:
            shutil.copyfileobj(src, dst)
        os.replace(tmp_name, target)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def write_json_atomic(path: Path, payload: Any) -> None:
    """Write ``payload`` as indented JSON to ``path`` atomically."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, indent=2) + "\n")
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


@dataclass(frozen=True)
class Artifact:
    """One file listed in ``run.json``."""

    path: str
    sha256: str
    media_type: str
    size_bytes: int
    title: str
    description: str
    role: str
    producer: str

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Artifact":
        return cls(
            path=data["path"],
            sha256=data["sha256"],
            media_type=data["media_type"],
            size_bytes=data["size_bytes"],
            title=data["title"],
            description=data["description"],
            role=data["role"],
            producer=data["producer"],
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "sha256": self.sha256,
            "media_type": self.media_type,
            "size_bytes": self.size_bytes,
            "title": self.title,
            "description": self.description,
            "role": self.role,
            "producer": self.producer,
        }


class RunWriter:
    """Build a run folder: add files by role, then ``finish()`` writes ``run.json`` last.

    Results computes each file's relative path, SHA-256 and media type. To write a
    large file in place, call :meth:`target_path`, write to that path, then
    :meth:`add_file` to register it without a copy.
    """

    def __init__(self, folder: Path, *, run_id: str | None = None) -> None:
        self.folder = Path(folder)
        if (self.folder / RUN_FILE).exists():
            raise FileExistsError(f"{self.folder / RUN_FILE} already exists; a run is immutable.")
        self.folder.mkdir(parents=True, exist_ok=True)
        self.id = run_id if run_id is not None else uuid7()
        self._artifacts: dict[str, Artifact] = {}
        self._paths: set[str] = set()
        self._evaluators: list[dict[str, Any]] = []
        self._finished = False

    @property
    def artifacts(self) -> list[Artifact]:
        return list(self._artifacts.values())

    def _require_open(self) -> None:
        if self._finished:
            raise RuntimeError("This run has been finished; run.json is already written.")

    def _prepare_destination(
        self,
        name: str,
        role: str,
        *,
        producer: str = "verifier",
        dest: str | None = None,
        source: Path | None = None,
    ) -> tuple[str, Path]:
        """Validate a placement and return ``(relative path, path inside the run folder)``.

        Shared by :meth:`add_file` and :meth:`target_path` so the checks and the default
        layout cannot drift. Creates nothing and registers nothing. ``source``, when
        given, must be a file; that check stays between the role rules and path
        resolution, so a missing source still raises before an unsafe path does.
        """
        self._require_open()
        if not isinstance(role, str) or not role:
            raise ValueError("role must be a non-empty string.")
        if not is_valid_role(role):
            raise ValueError(f"role {role!r} is not a named role; use the x- prefix for others.")
        if not isinstance(producer, str) or not producer.strip():
            raise ValueError("producer must be a non-empty string.")
        if source is not None and not source.is_file():
            raise FileNotFoundError(f"Source file does not exist: {source}")
        relative = dest if dest is not None else default_layout(name, role, producer=producer)
        target = resolve_in_folder(self.folder, relative)
        if relative in self._paths:
            raise ValueError(f"Path {relative!r} is already registered in this run.")
        return relative, target

    def target_path(
        self,
        name: str,
        role: str,
        *,
        producer: str = "verifier",
    ) -> Path:
        """Return the absolute path where :meth:`add_file` would place ``name``.

        The path is the one :meth:`add_file` uses with no ``dest`` for the same
        ``name``, ``role``, and ``producer``. The parent folder is created. No file
        is written and nothing is registered.

        Write the file at the returned path, then pass that path to :meth:`add_file`
        to record it in place (no copy).
        """
        _relative, target = self._prepare_destination(
            name,
            role,
            producer=producer,
        )
        target.parent.mkdir(parents=True, exist_ok=True)
        return target.absolute()

    def add_file(
        self,
        source: Path,
        role: str,
        *,
        title: str,
        description: str,
        producer: str = "verifier",
        dest: str | None = None,
    ) -> Artifact:
        """Copy ``source`` into the run folder and register it with ``role``.

        Without ``dest`` the default layout picks the path. ``source`` may already be
        the file at that path (the path :meth:`target_path` returned, or ``dest``),
        in which case it is registered in place and not copied.
        """
        if not isinstance(title, str) or not title.strip():
            raise ValueError("title must be a non-empty string.")
        if not isinstance(description, str) or not description.strip():
            raise ValueError("description must be a non-empty string.")
        source = Path(source)
        relative, target = self._prepare_destination(
            source.name,
            role,
            producer=producer,
            dest=dest,
            source=source,
        )
        if not (target.exists() and target.resolve() == source.resolve()):
            _copy_file(source, target)
        artifact = Artifact(
            path=relative,
            sha256=sha256_file(target),
            media_type=media_type_for(relative),
            size_bytes=target.stat().st_size,
            title=title,
            description=description,
            role=role,
            producer=producer,
        )
        self._artifacts[relative] = artifact
        self._paths.add(relative)
        return artifact

    def save_file(
        self,
        source: Path,
        *,
        title: str,
        description: str,
        producer: str = "verifier",
        dest: str | None = None,
    ) -> Artifact:
        """Thin alias of :meth:`add_file` that registers role ``file``."""
        return self.add_file(
            source,
            ROLE_FILE,
            title=title,
            description=description,
            producer=producer,
            dest=dest,
        )

    def add_evaluator(
        self,
        evaluator_id: str,
        *,
        title: str,
        version: str,
        verdict: str | None = None,
        description: str | None = None,
        grading: str | None = None,
        participation: str | None = None,
        result_format: str | None = None,
        reasons: Iterable[str] | None = None,
    ) -> dict[str, Any]:
        """Record one evaluator's verdict and metadata.

        ``verdict`` may be omitted for an instructional entry. ``participation`` ("grading",
        "advisory" or "instructional") is written only when given.
        """
        self._require_open()
        if not isinstance(title, str) or not title.strip():
            raise ValueError("title must be a non-empty string.")
        entry: dict[str, Any] = {
            "id": evaluator_id,
            "title": title,
            "version": version,
        }
        if description is not None:
            entry["description"] = description
        if grading is not None:
            entry["grading"] = grading
        if participation is not None:
            entry["participation"] = participation
        if verdict is not None:
            entry["verdict"] = verdict
        if result_format is not None:
            entry["result_format"] = result_format
        if reasons is not None:
            entry["reasons"] = list(reasons)
        self._evaluators.append(entry)
        return entry

    def manifest(
        self,
        *,
        trial: str | Mapping[str, Any],
        verdict: str,
        started_at: str | None = None,
        provenance: Mapping[str, Any] | None = None,
        scenario: Mapping[str, Any] | None = None,
        world: Mapping[str, Any] | None = None,
        preconditions: Iterable[Mapping[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Return the ``run.json`` object for the current state.

        ``scenario`` and ``world`` (each ``{"id", "version", "sha256"}``) and ``preconditions``
        (a list of ``{"name", "met", ...}`` entries) are written only when given.
        """
        trial_obj = {"name": trial} if isinstance(trial, str) else dict(trial)
        manifest: dict[str, Any] = {
            "format": RUN_FORMAT,
            "id": self.id,
            "trial": trial_obj,
        }
        if scenario is not None:
            manifest["scenario"] = dict(scenario)
        if world is not None:
            manifest["world"] = dict(world)
        if preconditions is not None:
            if isinstance(preconditions, (str, bytes, bytearray, memoryview, Mapping)) or not (
                isinstance(preconditions, Iterable)
            ):
                manifest["preconditions"] = preconditions
            else:
                manifest["preconditions"] = [
                    dict(item) if isinstance(item, Mapping) else item for item in preconditions
                ]
        manifest.update(
            {
                "verdict": verdict,
                "started_at": started_at if started_at is not None else _utc_now(),
                "provenance": dict(provenance or {}),
                "evaluators": [dict(e) for e in self._evaluators],
                "artifacts": [a.to_dict() for a in self._artifacts.values()],
            }
        )
        return manifest

    def finish(
        self,
        *,
        trial: str | Mapping[str, Any],
        verdict: str,
        started_at: str | None = None,
        provenance: Mapping[str, Any] | None = None,
        scenario: Mapping[str, Any] | None = None,
        world: Mapping[str, Any] | None = None,
        preconditions: Iterable[Mapping[str, Any]] | None = None,
    ) -> Path:
        """Verify the folder and write ``run.json`` last. Returns its path."""
        self._require_open()
        manifest = self.manifest(
            trial=trial,
            verdict=verdict,
            started_at=started_at,
            provenance=provenance,
            scenario=scenario,
            world=world,
            preconditions=preconditions,
        )
        problems = verify_manifest(self.folder, manifest)
        if problems:
            raise RunVerificationError(self.folder, problems)
        target = self.folder / RUN_FILE
        write_json_atomic(target, manifest)
        self._finished = True
        return target


def _listed_files(folder: Path) -> set[str]:
    found: set[str] = set()
    for path in folder.rglob("*"):
        if path.is_symlink() or not path.is_dir():
            relative = path.relative_to(folder).as_posix()
            if relative != RUN_FILE:
                found.add(relative)
    return found


def verify_manifest(folder: Path, manifest: Any) -> list[str]:
    """Return every contract problem of ``manifest`` against the files in ``folder``."""
    problems = schema_errors(manifest)
    if not isinstance(manifest, dict):
        return problems or ["run.json must be a JSON object."]
    artifacts = manifest.get("artifacts")
    if not isinstance(artifacts, list):
        return problems
    evaluator_ids = {
        e["id"]
        for e in (manifest.get("evaluators") or [])
        if isinstance(e, dict) and isinstance(e.get("id"), str)
    }
    seen_paths: set[str] = set()
    for index, entry in enumerate(artifacts):
        if not isinstance(entry, dict):
            continue
        producer = entry.get("producer")
        if isinstance(producer, str) and producer != "verifier" and producer not in evaluator_ids:
            problems.append(
                f"artifacts/{index}: unknown producer {producer!r} "
                "(must be 'verifier' or an evaluator id in this run)"
            )
        relative = entry.get("path")
        if not isinstance(relative, str):
            continue
        if relative in seen_paths:
            problems.append(f"artifacts/{index}: duplicate path {relative!r}")
        seen_paths.add(relative)
        try:
            target = resolve_in_folder(folder, relative)
        except ValueError as exc:
            problems.append(f"artifacts/{index}: unsafe path: {exc}")
            continue
        if not target.is_file():
            problems.append(f"artifacts/{index}: missing file {relative!r}")
            continue
        expected = entry.get("sha256")
        try:
            actual = sha256_file(target, follow_symlinks=False)
            actual_size = target.lstat().st_size
        except OSError as exc:
            problems.append(f"artifacts/{index}: cannot read {relative!r}: {exc}")
            continue
        if expected != actual:
            problems.append(
                f"artifacts/{index}: sha256 mismatch for {relative!r}: "
                f"run.json says {expected}, file is {actual}"
            )
        expected_size = entry.get("size_bytes")
        if (
            isinstance(expected_size, int)
            and not isinstance(expected_size, bool)
            and expected_size != actual_size
        ):
            problems.append(
                f"artifacts/{index}: size_bytes mismatch for {relative!r}: "
                f"run.json says {expected_size}, file is {actual_size}"
            )
    if folder.is_dir():
        for extra in sorted(_listed_files(folder) - seen_paths):
            problems.append(f"unlisted file {extra!r} is not in run.json")
    return problems


class Run:
    """Read access to a run folder through its ``run.json``. No caller builds paths."""

    def __init__(self, folder: Path, manifest: dict[str, Any]) -> None:
        self.folder = folder
        self.manifest = manifest

    @property
    def id(self) -> str:
        return self.manifest["id"]

    @property
    def artifacts(self) -> list[Artifact]:
        return [Artifact.from_dict(entry) for entry in self.manifest.get("artifacts", [])]

    def find(
        self,
        *,
        role: str | None = None,
        producer: str | None = None,
    ) -> list[Artifact]:
        """Return artifacts matching every given filter, in ``run.json`` order."""
        return [
            artifact
            for artifact in self.artifacts
            if (role is None or artifact.role == role)
            and (producer is None or artifact.producer == producer)
        ]

    def artifact(self, path: str) -> Artifact:
        for artifact in self.artifacts:
            if artifact.path == path:
                return artifact
        raise KeyError(f"No artifact {path!r} in run {self.id!r}.")

    def path(self, artifact: Artifact | str) -> Path:
        """Return the safe absolute location of an artifact (object or path)."""
        item = self.artifact(artifact) if isinstance(artifact, str) else artifact
        return resolve_in_folder(self.folder, item.path)

    def problems(self) -> list[str]:
        return verify_manifest(self.folder, self.manifest)

    def verify(self) -> "Run":
        """Raise :class:`RunVerificationError` unless the run folder meets the contract."""
        problems = self.problems()
        if problems:
            raise RunVerificationError(self.folder, problems)
        return self


def read_manifest(folder: Path) -> dict[str, Any]:
    """Load ``<folder>/run.json`` as a JSON object."""
    return _read_manifest(folder)


def _read_manifest(folder: Path, *, reject_duplicate_keys: bool = False) -> dict[str, Any]:
    target = Path(folder) / RUN_FILE
    try:
        mode = target.lstat().st_mode
    except FileNotFoundError:
        raise FileNotFoundError(f"{folder} is not a run folder: {RUN_FILE} is missing.") from None
    if not stat.S_ISREG(mode):
        kind = "a symlink" if stat.S_ISLNK(mode) else "a special file"
        raise RunVerificationError(
            Path(folder), [f"run.json must be a regular file, it is {kind}."]
        )

    def unique_object(items: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in items:
            if key in result:
                raise RunVerificationError(folder, [f"run.json repeats JSON key {key!r}."])
            result[key] = value
        return result

    payload = json.loads(
        target.read_text(encoding="utf-8"),
        object_pairs_hook=unique_object if reject_duplicate_keys else None,
    )
    if not isinstance(payload, dict):
        raise RunVerificationError(Path(folder), ["run.json must be a JSON object."])
    return payload


def open_run(folder: Path) -> Run:
    """Open a run folder for reading (does not verify; call ``.verify()``)."""
    folder = Path(folder)
    return Run(folder, read_manifest(folder))


def verify_run(folder: Path) -> Run:
    """Open and verify a run folder; raise :class:`RunVerificationError` on any problem."""
    return _open_run_for_verification(Path(folder)).verify()


def _open_run_for_verification(folder: Path, *, reject_duplicate_keys: bool = False) -> Run:
    try:
        return Run(folder, _read_manifest(folder, reject_duplicate_keys=reject_duplicate_keys))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise RunVerificationError(folder, [f"run.json is not valid JSON: {exc}"]) from exc
    except FileNotFoundError as exc:
        raise RunVerificationError(folder, [str(exc)]) from exc
