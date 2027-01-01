# SPDX-License-Identifier: Apache-2.0
"""Platform-neutral JUnit XML exporter for verified Living Proof run folders.

Reads verified run folders from the current execution (never the rolling ``index.json``
History index) and maps recorded verdicts, preconditions, execution stop records, and
verification failures to JUnit XML without regrading or modifying saved evidence.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit, urlunsplit
from xml.etree import ElementTree as ET

from livingproof_results.run import (
    ROLE_STOP_RECORD,
    RUN_FILE,
    Run,
    RunVerificationError,
    verify_run,
)
from livingproof_results.store import _atomic_write_text

DEFAULT_SUITE_NAME = "livingproof-scenarios"
MAX_MESSAGE_CHARS = 500
MAX_DETAIL_CHARS = 2000
MAX_REASONS = 10
MAX_PROPERTY_VALUE_CHARS = 256
MAX_URL_CHARS = 2048
MAX_STOP_RECORD_BYTES = 65_536

# Characters prohibited in XML 1.0 (keeping tab \x09, LF \x0a, and CR \x0d).
_INVALID_XML_CHARS = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufdd0-\ufdef\ufffe\uffff]"
)
_ANSI_OSC_ESCAPE = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
_ANSI_CSI_ESCAPE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_UUIDV7_PATTERN = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
)
_PLANNED_KEYS = frozenset(
    {
        "trial",
        "run_id",
        "scenario",
        "robot",
        "simulator",
        "execution_mode",
        "variant",
        "replicate",
        "report_url",
    }
)
_VALID_EXECUTION_MODES = frozenset({"hardware", "simulation"})
_STORE_RUNS_DIR = "runs"


def _sanitize_text(value: object, *, max_chars: int = MAX_DETAIL_CHARS) -> str:
    """Strip ANSI escapes and invalid XML 1.0 characters and bound text length."""
    text = str(value)
    text = _ANSI_OSC_ESCAPE.sub("", text)
    text = _ANSI_CSI_ESCAPE.sub("", text)
    text = _INVALID_XML_CHARS.sub("", text)
    text = text.strip()
    if len(text) > max_chars:
        if max_chars <= 1:
            return text[:max_chars]
        return text[: max_chars - 1].rstrip() + "…"
    return text


def _one_line(value: object, *, max_chars: int = MAX_MESSAGE_CHARS) -> str:
    cleaned = _sanitize_text(value, max_chars=max_chars * 2)
    collapsed = " ".join(cleaned.split())
    return _sanitize_text(collapsed, max_chars=max_chars)


def _validate_http_url(url: str, *, field_name: str = "report_url") -> str:
    if not isinstance(url, str) or not url.strip():
        raise ValueError(f"{field_name} must be a non-empty http:// or https:// URL.")
    cleaned = url.strip()
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in cleaned):
        raise ValueError(f"{field_name} must not contain control characters.")
    if len(cleaned) > MAX_URL_CHARS:
        raise ValueError(f"{field_name} exceeds maximum length of {MAX_URL_CHARS} characters.")
    parsed = urlsplit(cleaned)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"{field_name} must be an http:// or https:// URL, got {url!r}.")
    if parsed.username or parsed.password:
        raise ValueError(f"{field_name} must not include embedded credentials.")
    return cleaned


def _safe_http_url(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        return _validate_http_url(value)
    except ValueError:
        return None


def _run_report_url(base_url: str | None, run_id: str | None) -> str | None:
    if base_url is None or not run_id:
        return None
    validated = _validate_http_url(base_url, field_name="report_base_url")
    parsed = urlsplit(validated)
    path = parsed.path
    if not path.endswith(".html") and not path.endswith("/"):
        path = f"{path}/"
    encoded = quote(run_id, safe="")
    return urlunsplit((parsed.scheme, parsed.netloc, path, parsed.query, f"run={encoded}"))


def _non_blank_str(value: object, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be a non-empty string, got {value!r}.")
    return value.strip()


def _parse_replicate(value: object) -> str:
    if isinstance(value, bool):
        raise TypeError(f"replicate must be a positive integer or non-empty string, got {value!r}.")
    if isinstance(value, int):
        if value < 1:
            raise ValueError(f"replicate integer must be >= 1, got {value!r}.")
        return str(value)
    if isinstance(value, str) and value.strip():
        return value.strip()
    raise ValueError(f"replicate must be a positive integer or non-empty string, got {value!r}.")


@dataclass(frozen=True)
class PlannedTrial:
    """Identity of one planned scenario trial used to detect missing results and correlate runs.

    Correlation keys exclude run UUIDs, scenario or world versions and hashes, commits,
    image digests, and package versions so repeated CI executions align on the same
    ``(classname, name)`` testcase identity.
    """

    trial: str | None = None
    run_id: str | None = None
    scenario: str | None = None
    robot: str | None = None
    simulator: str | None = None
    execution_mode: str | None = None
    variant: str | None = None
    replicate: str | int | None = None
    report_url: str | None = None

    def __post_init__(self) -> None:
        if self.trial is not None:
            object.__setattr__(self, "trial", _non_blank_str(self.trial, "trial"))
        if self.run_id is not None and (
            not isinstance(self.run_id, str) or not _UUIDV7_PATTERN.fullmatch(self.run_id)
        ):
            raise ValueError(f"run_id must be a lowercase UUIDv7 string, got {self.run_id!r}.")
        if self.scenario is not None:
            object.__setattr__(self, "scenario", _non_blank_str(self.scenario, "scenario"))
        if self.robot is not None:
            object.__setattr__(self, "robot", _non_blank_str(self.robot, "robot"))
        if self.simulator is not None:
            object.__setattr__(self, "simulator", _non_blank_str(self.simulator, "simulator"))
        if self.execution_mode is not None:
            mode = _non_blank_str(self.execution_mode, "execution_mode").lower()
            if mode not in _VALID_EXECUTION_MODES:
                allowed = ", ".join(sorted(_VALID_EXECUTION_MODES))
                raise ValueError(
                    f"execution_mode must be one of {allowed}, got {self.execution_mode!r}."
                )
            object.__setattr__(self, "execution_mode", mode)
        if self.variant is not None:
            object.__setattr__(self, "variant", _non_blank_str(self.variant, "variant"))
        if self.replicate is not None:
            object.__setattr__(self, "replicate", _parse_replicate(self.replicate))
        if self.report_url is not None:
            object.__setattr__(self, "report_url", _validate_http_url(self.report_url))
        if self.trial is None and self.run_id is None and self.scenario is None:
            raise ValueError(
                "PlannedTrial requires at least one of 'trial', 'run_id', or 'scenario'."
            )

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> PlannedTrial:
        """Construct a :class:`PlannedTrial` from a mapping, rejecting unknown keys."""
        if not isinstance(data, Mapping):
            raise TypeError(f"Planned trial entry must be an object, got {type(data).__name__}.")
        unknown = sorted(set(data.keys()) - _PLANNED_KEYS)
        if unknown:
            allowed = ", ".join(sorted(_PLANNED_KEYS))
            raise ValueError(
                f"Unknown planned trial field(s): {', '.join(unknown)}. Allowed fields: {allowed}."
            )
        return cls(
            trial=data.get("trial"),
            run_id=data.get("run_id"),
            scenario=data.get("scenario"),
            robot=data.get("robot"),
            simulator=data.get("simulator"),
            execution_mode=data.get("execution_mode"),
            variant=data.get("variant"),
            replicate=data.get("replicate"),
            report_url=data.get("report_url"),
        )


@dataclass(frozen=True)
class JUnitTestCase:
    """One exported JUnit testcase representing a planned or recorded scenario trial."""

    classname: str
    name: str
    outcome: str
    time_s: float
    message: str = ""
    detail: str = ""
    outcome_type: str = ""
    properties: tuple[tuple[str, str], ...] = ()
    system_out: str = ""

    @property
    def identity(self) -> tuple[str, str]:
        return (self.classname, self.name)


@dataclass(frozen=True)
class JUnitReport:
    """Rendered JUnit XML document and summary counts for one execution."""

    suite_name: str
    xml: str
    testcases: tuple[JUnitTestCase, ...]

    @property
    def tests(self) -> int:
        return len(self.testcases)

    @property
    def passed(self) -> int:
        return sum(1 for case in self.testcases if case.outcome == "passed")

    @property
    def failures(self) -> int:
        return sum(1 for case in self.testcases if case.outcome == "failure")

    @property
    def errors(self) -> int:
        return sum(1 for case in self.testcases if case.outcome == "error")

    @property
    def skipped(self) -> int:
        return sum(1 for case in self.testcases if case.outcome == "skipped")

    @property
    def time_s(self) -> float:
        return round(sum(case.time_s for case in self.testcases), 3)

    def summary_dict(self, *, output: Path | None = None) -> dict[str, Any]:
        """Return a JSON-serializable summary of exported testcase counts."""
        payload: dict[str, Any] = {
            "suite_name": self.suite_name,
            "tests": self.tests,
            "passed": self.passed,
            "failures": self.failures,
            "errors": self.errors,
            "skipped": self.skipped,
            "time_s": self.time_s,
        }
        if output is not None:
            payload["output"] = str(output)
        return payload


def load_planned_trials(path: Path) -> list[PlannedTrial]:
    """Load planned scenario trials from a JSON array file."""
    target = Path(path)
    raw = json.loads(target.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise TypeError(
            f"Planned trials file {target} must contain a JSON array of objects, "
            'for example [{"trial": "walk-hallway", "scenario": "walk-hallway", "robot": "g1"}].'
        )
    return [PlannedTrial.from_mapping(item) for item in raw]


def collect_run_folders(runs_dir: Path) -> list[Path]:
    """Return sorted immediate child directories of ``runs_dir`` without reading ``index.json``."""
    root = Path(runs_dir)
    if root.is_symlink():
        raise ValueError(
            f"Runs directory must not be a symlink: {root}. "
            "Pass the real runs/ directory with --runs-dir."
        )
    if not root.is_dir():
        raise FileNotFoundError(
            f"Runs directory does not exist: {root}. "
            "Pass an existing runs/ directory with --runs-dir or individual folders with --run."
        )
    if _is_store_root(root):
        raise ValueError(
            f"{root} looks like a results store root rather than a runs/ directory. "
            f"Pass {root / _STORE_RUNS_DIR} with --runs-dir or individual folders with --run."
        )
    return sorted(entry for entry in root.iterdir() if entry.is_dir() or entry.is_symlink())


def _robot_name(manifest: Mapping[str, Any]) -> str | None:
    robot = (manifest.get("provenance") or {}).get("robot")
    if isinstance(robot, Mapping):
        name = robot.get("name")
        return name if isinstance(name, str) and name.strip() else None
    if isinstance(robot, str) and robot.strip():
        return robot.strip()
    return None


def _simulator_name(manifest: Mapping[str, Any]) -> str | None:
    sim = (manifest.get("provenance") or {}).get("simulator")
    if isinstance(sim, Mapping):
        name = sim.get("name")
        return name if isinstance(name, str) and name.strip() else None
    return None


def _scenario_id(manifest: Mapping[str, Any]) -> str | None:
    scenario = manifest.get("scenario")
    if isinstance(scenario, Mapping):
        value = scenario.get("id")
        return value if isinstance(value, str) and value.strip() else None
    return None


def _elapsed_seconds(manifest: Mapping[str, Any]) -> float:
    started_raw = manifest.get("started_at")
    completed_raw = (manifest.get("provenance") or {}).get("completed_at")
    if not isinstance(started_raw, str) or not isinstance(completed_raw, str):
        return 0.0
    try:
        started = datetime.fromisoformat(started_raw)
        completed = datetime.fromisoformat(completed_raw)
    except ValueError:
        return 0.0
    if started.tzinfo is None or completed.tzinfo is None:
        return 0.0
    delta = (completed - started).total_seconds()
    if delta < 0:
        return 0.0
    return round(delta, 3)


def _identity_for(
    *,
    scenario: str | None,
    trial_name: str | None,
    robot: str | None,
    simulator: str | None,
    execution_mode: str | None,
    variant: str | None,
    replicate: str | None,
) -> tuple[str, str]:
    sanitized_scenario = _sanitize_text(scenario, max_chars=120) if scenario else ""
    classname = f"livingproof.{sanitized_scenario}" if sanitized_scenario else "livingproof.trial"
    if execution_mode is None and simulator is not None:
        execution_mode = "simulation"
    attrs: list[str] = []
    if execution_mode:
        attrs.append(f"mode={_sanitize_text(execution_mode, max_chars=32)}")
    if replicate is not None:
        attrs.append(f"replicate={_sanitize_text(replicate, max_chars=64)}")
    if robot:
        attrs.append(f"robot={_sanitize_text(robot, max_chars=64)}")
    if simulator:
        attrs.append(f"simulator={_sanitize_text(simulator, max_chars=64)}")
    if variant:
        attrs.append(f"variant={_sanitize_text(variant, max_chars=64)}")
    label = ""
    for candidate in (variant, trial_name, scenario):
        if candidate is not None:
            cleaned = _sanitize_text(candidate, max_chars=120)
            if cleaned:
                label = cleaned
                break
    if not label:
        label = "unknown"
    if attrs:
        name = f"{label} [{' '.join(attrs)}]"
    else:
        name = label
    return classname, name


def _read_bounded_utf8_nofollow(path: Path, limit: int) -> bytes:
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    with os.fdopen(os.open(path, flags), "rb") as handle:
        return handle.read(limit + 1)


def _read_stop_record(run: Run) -> tuple[str, str] | None:
    """Return ``(message, detail)`` if the run records a ``stop-record`` artifact."""
    stops = run.find(role=ROLE_STOP_RECORD)
    if not stops:
        return None
    artifact = stops[0]
    try:
        target = run.path(artifact)
        if artifact.size_bytes > MAX_STOP_RECORD_BYTES:
            return (
                "Execution error recorded (stop record exceeded size limit).",
                (
                    f"stop-record artifact {artifact.path!r} is {artifact.size_bytes} bytes "
                    f"(limit {MAX_STOP_RECORD_BYTES}); omitted from JUnit output."
                ),
            )
        raw_bytes = _read_bounded_utf8_nofollow(target, MAX_STOP_RECORD_BYTES)
        if len(raw_bytes) > MAX_STOP_RECORD_BYTES:
            return (
                "Execution error recorded (stop record exceeded size limit).",
                (
                    f"stop-record artifact {artifact.path!r} exceeded "
                    f"{MAX_STOP_RECORD_BYTES} bytes; omitted from JUnit output."
                ),
            )
        payload = json.loads(raw_bytes.decode("utf-8"))
    except (OSError, ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return (
            "Execution error recorded (stop record could not be parsed).",
            _sanitize_text(f"stop-record {artifact.path!r}: {exc}"),
        )
    if not isinstance(payload, dict):
        return (
            "Execution error recorded (stop record is not a JSON object).",
            f"stop-record artifact {artifact.path!r} must be a JSON object.",
        )
    outcome = payload.get("outcome") or "execution-error"
    error_text = payload.get("error")
    if isinstance(error_text, str) and error_text.strip():
        message = _one_line(error_text)
    else:
        message = _one_line(f"Trial stopped with outcome {outcome}.")
    parts = [f"outcome: {_one_line(outcome, max_chars=64)}"]
    if len(stops) > 1:
        parts.append(f"stop_records: {len(stops)} (showing first)")
    if isinstance(payload.get("planned_steps"), int) and not isinstance(
        payload.get("planned_steps"), bool
    ):
        parts.append(f"planned_steps: {payload['planned_steps']}")
    if isinstance(payload.get("control_calls"), int) and not isinstance(
        payload.get("control_calls"), bool
    ):
        parts.append(f"control_calls: {payload['control_calls']}")
    end = payload.get("end")
    if isinstance(end, Mapping):
        reason = end.get("reason")
        tick = end.get("tick")
        detail = end.get("detail")
        end_bits = [
            str(bit) for bit in (reason, f"tick={tick}" if tick is not None else None) if bit
        ]
        if detail:
            end_bits.append(_one_line(detail, max_chars=200))
        if end_bits:
            parts.append("end: " + ", ".join(end_bits))
    if isinstance(error_text, str) and error_text.strip():
        parts.append("error: " + _sanitize_text(error_text, max_chars=1200))
    return message, _sanitize_text("\n".join(parts))


def _evaluator_reasons(
    manifest: Mapping[str, Any], *, target_verdict: str, revised: bool
) -> list[str]:
    """Collect bounded evaluator reasons without naming or special-casing any evaluator."""
    collected: list[str] = []
    for entry in manifest.get("evaluators") or []:
        if not isinstance(entry, Mapping):
            continue
        participation = entry.get("participation")
        if participation in ("advisory", "instructional"):
            continue
        ev_verdict = entry.get("verdict")
        if revised and ev_verdict != target_verdict:
            continue
        if not revised and ev_verdict not in (None, target_verdict):
            continue
        reasons = entry.get("reasons") or []
        if not isinstance(reasons, list):
            continue
        ev_id = _one_line(entry.get("id") or "evaluator", max_chars=64)
        for reason in reasons:
            if isinstance(reason, str) and reason.strip():
                label = f"{ev_id} ({ev_verdict})" if ev_verdict else ev_id
                collected.append(f"[{label}] {_one_line(reason, max_chars=240)}")
                if len(collected) >= MAX_REASONS:
                    return collected
    return collected


def _precondition_reasons(manifest: Mapping[str, Any]) -> list[str]:
    collected: list[str] = []
    for item in manifest.get("preconditions") or []:
        if not isinstance(item, Mapping):
            continue
        if item.get("met") is False and item.get("required", True) is not False:
            name = _one_line(item.get("name") or "precondition", max_chars=80)
            detail = item.get("detail")
            if isinstance(detail, str) and detail.strip():
                collected.append(f"{name}: {_one_line(detail, max_chars=240)}")
            else:
                collected.append(f"{name}: unmet required precondition")
            if len(collected) >= MAX_REASONS:
                break
    return collected


def _add_prop(
    props: list[tuple[str, str]],
    name: str,
    value: object,
    *,
    max_chars: int = MAX_PROPERTY_VALUE_CHARS,
) -> None:
    if value is None:
        return
    cleaned = _sanitize_text(value, max_chars=max_chars)
    if cleaned:
        props.append((name, cleaned))


def _properties_for_run(
    manifest: Mapping[str, Any],
    *,
    effective_verdict: str,
    planned: PlannedTrial | None,
    report_url: str | None,
) -> tuple[tuple[str, str], ...]:
    props: list[tuple[str, str]] = []
    provenance = manifest.get("provenance") or {}
    scenario = manifest.get("scenario") or {}
    world = manifest.get("world") or {}
    robot = provenance.get("robot")
    simulator = provenance.get("simulator")
    image = provenance.get("image")

    _add_prop(props, "run_id", manifest.get("id"))
    _add_prop(props, "revision", manifest.get("revision", 1))
    _add_prop(props, "verdict", manifest.get("verdict"))
    if manifest.get("automated_verdict") is not None:
        _add_prop(props, "automated_verdict", effective_verdict)
    _add_prop(props, "trial", (manifest.get("trial") or {}).get("name"))
    _add_prop(props, "scenario_id", scenario.get("id") or (planned.scenario if planned else None))
    _add_prop(props, "scenario_version", scenario.get("version"))
    _add_prop(props, "scenario_sha256", scenario.get("sha256"))
    _add_prop(props, "world_id", world.get("id"))
    _add_prop(props, "world_version", world.get("version"))
    _add_prop(props, "world_sha256", world.get("sha256"))
    _add_prop(props, "robot", _robot_name(manifest) or (planned.robot if planned else None))
    if isinstance(robot, Mapping):
        _add_prop(props, "robot_version", robot.get("version"))
    sim_name = _simulator_name(manifest) or (planned.simulator if planned else None)
    _add_prop(props, "simulator", sim_name)
    if isinstance(simulator, Mapping):
        _add_prop(props, "simulator_version", simulator.get("version"))
    execution_mode = (planned.execution_mode if planned else None) or (
        "simulation" if sim_name else None
    )
    _add_prop(props, "execution_mode", execution_mode)
    if planned is not None:
        _add_prop(props, "variant", planned.variant)
        _add_prop(props, "replicate", planned.replicate)
    _add_prop(props, "commit", provenance.get("commit"))
    _add_prop(props, "verifier_version", provenance.get("verifier_version"))
    if isinstance(image, Mapping):
        _add_prop(props, "image_version", image.get("version"))
    _add_prop(props, "started_at", manifest.get("started_at"))
    _add_prop(props, "completed_at", provenance.get("completed_at"))
    ci_url = _safe_http_url(provenance.get("ci_run_url"))
    _add_prop(props, "ci_run_url", ci_url, max_chars=MAX_URL_CHARS)
    _add_prop(props, "report_url", report_url, max_chars=MAX_URL_CHARS)
    return tuple(props)


def _format_system_out(properties: tuple[tuple[str, str], ...]) -> str:
    keys = (
        "run_id",
        "automated_verdict",
        "verdict",
        "revision",
        "scenario_version",
        "world_version",
        "robot_version",
        "simulator_version",
        "commit",
        "verifier_version",
        "report_url",
        "ci_run_url",
    )
    mapping = dict(properties)
    lines = [f"{key}: {mapping[key]}" for key in keys if key in mapping]
    return _sanitize_text("\n".join(lines))


def _folder_label(folder: Path) -> str:
    try:
        rel = folder.resolve().relative_to(Path.cwd().resolve())
        return rel.as_posix()
    except (OSError, ValueError):
        return folder.name or str(folder)


def _is_store_root(folder: Path) -> bool:
    if not folder.is_dir() or (folder / RUN_FILE).exists():
        return False
    runs_dir = folder / _STORE_RUNS_DIR
    if not runs_dir.is_dir():
        return False
    if (folder / "index.json").is_file():
        return True
    try:
        return any((child / RUN_FILE).exists() for child in runs_dir.iterdir() if child.is_dir())
    except OSError:
        return False


def _testcase_from_run(
    run: Run,
    *,
    planned: PlannedTrial | None,
    report_base_url: str | None,
) -> JUnitTestCase:
    manifest = run.manifest
    manifest_trial_name = (manifest.get("trial") or {}).get("name")
    if planned is not None:
        # Match invalid/missing planned testcase labels when variant is omitted.
        trial_name = planned.trial or (
            planned.scenario if planned.scenario else manifest_trial_name
        )
    else:
        trial_name = manifest_trial_name
    scenario = (planned.scenario if planned and planned.scenario else None) or _scenario_id(
        manifest
    )
    robot = (planned.robot if planned and planned.robot else None) or _robot_name(manifest)
    simulator = (planned.simulator if planned and planned.simulator else None) or _simulator_name(
        manifest
    )
    execution_mode = planned.execution_mode if planned else None
    variant = planned.variant if planned else None
    replicate = str(planned.replicate) if planned and planned.replicate is not None else None

    classname, name = _identity_for(
        scenario=scenario,
        trial_name=trial_name,
        robot=robot,
        simulator=simulator,
        execution_mode=execution_mode,
        variant=variant,
        replicate=replicate,
    )
    time_s = _elapsed_seconds(manifest)

    # Preserve the original automated verdict when a later human review revises the run.
    automated = manifest.get("automated_verdict")
    revised = isinstance(automated, str)
    effective_verdict = automated if revised else manifest["verdict"]
    report_url = (
        planned.report_url if planned and planned.report_url else None
    ) or _run_report_url(report_base_url, run.id)
    properties = _properties_for_run(
        manifest,
        effective_verdict=effective_verdict,
        planned=planned,
        report_url=report_url,
    )
    system_out = _format_system_out(properties)
    revision_note = ""
    if revised:
        revision_note = (
            f"Automated verdict: {effective_verdict} "
            f"(revised run verdict: {manifest['verdict']} at revision {manifest.get('revision', 1)})."
        )

    stop = _read_stop_record(run)
    if stop is not None:
        message, detail = stop
        if revision_note:
            detail = _sanitize_text(f"{revision_note}\n{detail}")
        return JUnitTestCase(
            classname=classname,
            name=name,
            outcome="error",
            outcome_type="execution-error",
            time_s=time_s,
            message=message,
            detail=detail,
            properties=properties,
            system_out=system_out,
        )

    if effective_verdict == "PASS":
        return JUnitTestCase(
            classname=classname,
            name=name,
            outcome="passed",
            time_s=time_s,
            properties=properties,
            system_out=system_out,
        )

    if effective_verdict == "FAIL":
        reasons = _evaluator_reasons(manifest, target_verdict="FAIL", revised=revised)
        detail_lines = ([revision_note] if revision_note else []) + reasons
        if reasons:
            message = _one_line(reasons[0])
        elif revision_note:
            message = _one_line(revision_note)
        else:
            message = "Scenario verdict was FAIL."
        return JUnitTestCase(
            classname=classname,
            name=name,
            outcome="failure",
            outcome_type="scenario-failure",
            time_s=time_s,
            message=message,
            detail=_sanitize_text("\n".join(detail_lines)),
            properties=properties,
            system_out=system_out,
        )

    if effective_verdict == "UNSUPPORTED":
        reasons = _precondition_reasons(manifest) or _evaluator_reasons(
            manifest, target_verdict="UNSUPPORTED", revised=revised
        )
        detail_lines = ([revision_note] if revision_note else []) + reasons
        message = _one_line(reasons[0]) if reasons else "Trial is unsupported."
        return JUnitTestCase(
            classname=classname,
            name=name,
            outcome="skipped",
            outcome_type="unsupported",
            time_s=time_s,
            message=message,
            detail=_sanitize_text("\n".join(detail_lines)),
            properties=properties,
            system_out=system_out,
        )

    if effective_verdict == "INCONCLUSIVE":
        reasons = _evaluator_reasons(manifest, target_verdict="INCONCLUSIVE", revised=revised)
        detail_lines = ([revision_note] if revision_note else []) + reasons
        message = (
            _one_line(reasons[0])
            if reasons
            else _one_line(revision_note or "Trial verdict was INCONCLUSIVE.")
        )
        return JUnitTestCase(
            classname=classname,
            name=name,
            outcome="skipped",
            outcome_type="inconclusive",
            time_s=time_s,
            message=message,
            detail=_sanitize_text("\n".join(detail_lines)),
            properties=properties,
            system_out=system_out,
        )

    # Top-level verdict "NONE" (legacy/ungraded).
    reasons = _evaluator_reasons(manifest, target_verdict="NONE", revised=revised)
    detail_lines = ([revision_note] if revision_note else []) + reasons
    message = _one_line(reasons[0]) if reasons else "No verdict was recorded."
    return JUnitTestCase(
        classname=classname,
        name=name,
        outcome="skipped",
        outcome_type="no-verdict",
        time_s=time_s,
        message=message,
        detail=_sanitize_text("\n".join(detail_lines)),
        properties=properties,
        system_out=system_out,
    )


def _testcase_for_invalid_folder(
    folder: Path, error: Exception, *, planned: PlannedTrial | None = None
) -> JUnitTestCase:
    label = folder.name or str(folder) if folder.is_symlink() else _folder_label(folder)
    if folder.is_symlink():
        outcome_type = "invalid-evidence"
        message = _one_line(f"Run folder must not be a symlink: {label}")
        detail = message
    elif not folder.exists():
        outcome_type = "missing-result"
        message = _one_line(f"Run folder does not exist: {label}")
        detail = message
    elif isinstance(error, RunVerificationError):
        outcome_type = "invalid-evidence"
        problems = [_one_line(problem, max_chars=240) for problem in error.problems[:MAX_REASONS]]
        fallback = f"Run folder failed verification: {label}"
        message = _one_line(
            f"Run folder failed verification: {problems[0]}" if problems else fallback
        )
        detail = _sanitize_text("\n".join(problems) or fallback)
    elif isinstance(error, OSError):
        outcome_type = "invalid-evidence"
        reason = _one_line(error.strerror or type(error).__name__, max_chars=200)
        message = _one_line(f"Cannot read run folder {label}: {reason}")
        detail = message
    else:
        outcome_type = "invalid-evidence"
        message = _one_line(f"Cannot read run folder {label}: {error}")
        detail = _sanitize_text(str(error))
    if planned is not None:
        classname, name = _identity_for(
            scenario=planned.scenario,
            trial_name=planned.trial,
            robot=planned.robot,
            simulator=planned.simulator,
            execution_mode=planned.execution_mode,
            variant=planned.variant,
            replicate=str(planned.replicate) if planned.replicate is not None else None,
        )
    else:
        classname, name = _identity_for(
            scenario=None,
            trial_name=folder.name or label,
            robot=None,
            simulator=None,
            execution_mode=None,
            variant=None,
            replicate=None,
        )
    props: list[tuple[str, str]] = []
    _add_prop(props, "run_folder", label)
    if planned is not None:
        _add_prop(props, "expected_run_id", planned.run_id)
        _add_prop(props, "scenario_id", planned.scenario)
        _add_prop(props, "robot", planned.robot)
        _add_prop(props, "simulator", planned.simulator)
        _add_prop(props, "execution_mode", planned.execution_mode)
        _add_prop(props, "variant", planned.variant)
        _add_prop(props, "replicate", planned.replicate)
        _add_prop(props, "report_url", planned.report_url, max_chars=MAX_URL_CHARS)
    return JUnitTestCase(
        classname=classname,
        name=name,
        outcome="error",
        outcome_type=outcome_type,
        time_s=0.0,
        message=message,
        detail=detail,
        properties=tuple(props),
        system_out=f"run_folder: {_sanitize_text(label, max_chars=MAX_PROPERTY_VALUE_CHARS)}",
    )


def _testcase_for_missing_planned(planned: PlannedTrial) -> JUnitTestCase:
    classname, name = _identity_for(
        scenario=planned.scenario,
        trial_name=planned.trial,
        robot=planned.robot,
        simulator=planned.simulator,
        execution_mode=planned.execution_mode,
        variant=planned.variant,
        replicate=str(planned.replicate) if planned.replicate is not None else None,
    )
    props: list[tuple[str, str]] = []
    _add_prop(props, "expected_run_id", planned.run_id)
    _add_prop(props, "scenario_id", planned.scenario)
    _add_prop(props, "robot", planned.robot)
    _add_prop(props, "simulator", planned.simulator)
    _add_prop(props, "execution_mode", planned.execution_mode)
    _add_prop(props, "variant", planned.variant)
    _add_prop(props, "replicate", planned.replicate)
    _add_prop(props, "report_url", planned.report_url, max_chars=MAX_URL_CHARS)
    message = "Planned trial did not produce a result."
    return JUnitTestCase(
        classname=classname,
        name=name,
        outcome="error",
        outcome_type="missing-result",
        time_s=0.0,
        message=message,
        detail=message,
        properties=tuple(props),
        system_out=_format_system_out(tuple(props)),
    )


def _check_planned_compatible(run: Run, planned: PlannedTrial) -> None:
    manifest = run.manifest
    scenario = _scenario_id(manifest)
    robot = _robot_name(manifest)
    simulator = _simulator_name(manifest)
    conflicts: list[str] = []
    if planned.scenario is not None and scenario is not None and planned.scenario != scenario:
        conflicts.append(f"scenario {planned.scenario!r} != manifest {scenario!r}")
    if planned.robot is not None and robot is not None and planned.robot != robot:
        conflicts.append(f"robot {planned.robot!r} != manifest {robot!r}")
    if planned.simulator is not None and simulator is not None and planned.simulator != simulator:
        conflicts.append(f"simulator {planned.simulator!r} != manifest {simulator!r}")
    if planned.execution_mode == "hardware" and simulator is not None:
        conflicts.append(
            f"execution_mode 'hardware' conflicts with manifest simulator {simulator!r}"
        )
    if conflicts:
        raise ValueError(
            f"Run {run.id} conflicts with matched planned trial metadata: "
            + "; ".join(conflicts)
            + "."
        )


def _match_planned_trial(
    run: Run,
    remaining: list[PlannedTrial],
) -> PlannedTrial | None:
    manifest = run.manifest
    trial_name = (manifest.get("trial") or {}).get("name")
    scenario = _scenario_id(manifest)
    robot = _robot_name(manifest)
    simulator = _simulator_name(manifest)

    # 1. Exact run_id match.
    by_id = [idx for idx, item in enumerate(remaining) if item.run_id == run.id]
    if len(by_id) > 1:
        raise ValueError(
            f"Multiple planned trials declare run_id {run.id!r}. "
            "Each planned trial must use a distinct 'run_id'."
        )
    if len(by_id) == 1:
        matched = remaining.pop(by_id[0])
        _check_planned_compatible(run, matched)
        return matched

    # 2. Exact trial name match.
    by_trial = [
        idx
        for idx, item in enumerate(remaining)
        if item.run_id is None and item.trial is not None and item.trial == trial_name
    ]
    if len(by_trial) > 1:
        raise ValueError(
            f"Run {run.id} (trial {trial_name!r}) matches multiple planned trials. "
            "Add distinct 'run_id' values to planned entries to disambiguate them."
        )
    if len(by_trial) == 1:
        matched = remaining.pop(by_trial[0])
        _check_planned_compatible(run, matched)
        return matched

    # 3. Structural identity match on specified scenario/robot/simulator fields.
    by_fields = []
    for idx, item in enumerate(remaining):
        if item.run_id is not None or item.trial is not None:
            continue
        if item.scenario is not None and item.scenario != scenario:
            continue
        if item.robot is not None and item.robot != robot:
            continue
        if item.simulator is not None and item.simulator != simulator:
            continue
        if item.execution_mode == "simulation" and simulator is None:
            continue
        if item.execution_mode == "hardware" and simulator is not None:
            continue
        by_fields.append(idx)
    if len(by_fields) > 1:
        raise ValueError(
            f"Run {run.id} matches multiple planned trials for scenario {scenario!r}. "
            "Add 'run_id' or 'trial' to planned entries to disambiguate them."
        )
    if len(by_fields) == 1:
        return remaining.pop(by_fields[0])
    return None


def _render_xml(suite_name: str, testcases: tuple[JUnitTestCase, ...]) -> str:
    root = ET.Element("testsuites")
    total_time = round(sum(case.time_s for case in testcases), 3)
    failures = sum(1 for case in testcases if case.outcome == "failure")
    errors = sum(1 for case in testcases if case.outcome == "error")
    skipped = sum(1 for case in testcases if case.outcome == "skipped")

    suite = ET.SubElement(
        root,
        "testsuite",
        {
            "name": _sanitize_text(suite_name, max_chars=128),
            "tests": str(len(testcases)),
            "failures": str(failures),
            "errors": str(errors),
            "skipped": str(skipped),
            "time": f"{total_time:.3f}",
        },
    )
    for case in testcases:
        elem = ET.SubElement(
            suite,
            "testcase",
            {
                "classname": case.classname,
                "name": case.name,
                "time": f"{case.time_s:.3f}",
            },
        )
        if case.properties:
            props_elem = ET.SubElement(elem, "properties")
            for prop_name, prop_value in case.properties:
                ET.SubElement(props_elem, "property", {"name": prop_name, "value": prop_value})
        if case.outcome == "failure":
            child = ET.SubElement(
                elem,
                "failure",
                {"type": case.outcome_type or "scenario-failure", "message": case.message},
            )
            if case.detail:
                child.text = case.detail
        elif case.outcome == "error":
            child = ET.SubElement(
                elem,
                "error",
                {"type": case.outcome_type or "infrastructure-error", "message": case.message},
            )
            if case.detail:
                child.text = case.detail
        elif case.outcome == "skipped":
            child = ET.SubElement(
                elem,
                "skipped",
                {"type": case.outcome_type or "skipped", "message": case.message},
            )
            if case.detail:
                child.text = case.detail
        if case.system_out:
            sys_out = ET.SubElement(elem, "system-out")
            sys_out.text = case.system_out
    ET.indent(root, space="  ")
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n"


def export_junit(
    run_folders: Iterable[Path | str] = (),
    *,
    planned: Iterable[PlannedTrial | Mapping[str, Any]] | None = None,
    suite_name: str = DEFAULT_SUITE_NAME,
    report_base_url: str | None = None,
) -> JUnitReport:
    """Export verified run folders from one execution as a JUnit XML report.

    Each folder in ``run_folders`` is verified with :func:`livingproof_results.verify_run`
    without reading ``index.json`` or modifying saved evidence. Symlinked, invalid, or
    missing run folders, recorded ``stop-record`` execution errors, and planned trials
    without a matching run folder are emitted as ``<error>`` testcases. Duplicate run IDs
    (in inputs or planned trials), conflicting planned metadata, and colliding
    ``(classname, name)`` correlation keys raise :class:`ValueError`.
    """
    if not isinstance(suite_name, str) or not suite_name.strip():
        raise ValueError("suite_name must be a non-empty string.")
    if report_base_url is not None:
        report_base_url = _validate_http_url(report_base_url, field_name="report_base_url")

    remaining_planned: list[PlannedTrial] = []
    seen_planned_ids: set[str] = set()
    if planned is not None:
        for item in planned:
            entry = item if isinstance(item, PlannedTrial) else PlannedTrial.from_mapping(item)
            if entry.run_id is not None:
                if entry.run_id in seen_planned_ids:
                    raise ValueError(
                        f"Multiple planned trials declare run_id {entry.run_id!r}. "
                        "Each planned trial must use a distinct 'run_id'."
                    )
                seen_planned_ids.add(entry.run_id)
            remaining_planned.append(entry)

    folders = [Path(folder) for folder in run_folders]
    if not folders and not remaining_planned:
        raise ValueError(
            "Provide at least one run folder or planned trial to export JUnit XML. "
            "Example: livingproof-results junit --run path/to/run --out artifacts/scenarios.xml"
        )

    # First pass: verify non-symlink folders and match valid runs before matching invalid folders.
    parsed_entries: list[tuple[str, Any]] = []
    seen_run_ids: set[str] = set()
    for folder in folders:
        if folder.is_symlink():
            parsed_entries.append(
                ("invalid", (folder, ValueError("Run folder must not be a symlink.")))
            )
            continue
        if _is_store_root(folder):
            raise ValueError(
                f"{folder} looks like a results store containing runs/. "
                "Pass individual run folders with --run or the runs/ directory with --runs-dir."
            )
        try:
            run = verify_run(folder)
        except (RunVerificationError, OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
            parsed_entries.append(("invalid", (folder, exc)))
            continue
        if run.id in seen_run_ids:
            raise ValueError(
                f"Duplicate run ID {run.id!r} passed to export_junit. "
                "Pass each run folder from this execution only once."
            )
        seen_run_ids.add(run.id)
        parsed_entries.append(("valid", run))

    matched_valid: dict[str, PlannedTrial | None] = {}
    for kind, payload in parsed_entries:
        if kind == "valid":
            matched_valid[payload.id] = _match_planned_trial(payload, remaining_planned)

    testcases: list[JUnitTestCase] = []
    for kind, payload in parsed_entries:
        if kind == "valid":
            testcases.append(
                _testcase_from_run(
                    payload, planned=matched_valid[payload.id], report_base_url=report_base_url
                )
            )
        else:
            folder, exc = payload
            matched_invalid = None
            for idx, item in enumerate(remaining_planned):
                if item.run_id is not None and item.run_id == folder.name:
                    matched_invalid = remaining_planned.pop(idx)
                    break
            testcases.append(_testcase_for_invalid_folder(folder, exc, planned=matched_invalid))

    for missing in remaining_planned:
        testcases.append(_testcase_for_missing_planned(missing))

    seen_identities: set[tuple[str, str]] = set()
    for case in testcases:
        if case.identity in seen_identities:
            raise ValueError(
                f"Duplicate testcase identity {case.classname}::{case.name}. "
                "Provide distinct 'variant', 'replicate', or 'trial' values via planned trials."
            )
        seen_identities.add(case.identity)

    ordered = tuple(testcases)
    xml = _render_xml(suite_name.strip(), ordered)
    return JUnitReport(suite_name=suite_name.strip(), xml=xml, testcases=ordered)


def write_junit(
    output: Path | str,
    run_folders: Iterable[Path | str] = (),
    *,
    planned: Iterable[PlannedTrial | Mapping[str, Any]] | None = None,
    suite_name: str = DEFAULT_SUITE_NAME,
    report_base_url: str | None = None,
) -> JUnitReport:
    """Build a JUnit XML report with :func:`export_junit` and write it atomically to ``output``."""
    report = export_junit(
        run_folders,
        planned=planned,
        suite_name=suite_name,
        report_base_url=report_base_url,
    )
    target = Path(output)
    _atomic_write_text(target, report.xml)
    return report
