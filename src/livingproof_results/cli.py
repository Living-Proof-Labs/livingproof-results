# SPDX-License-Identifier: Apache-2.0
"""CLI entry point for livingproof-results."""

import json
import shlex
from pathlib import Path
from typing import Any

import click

from livingproof_results import __version__, conformance, junit, store
from livingproof_results.run import (
    RunVerificationError,
    schema_text,
    verify_run,
)


def _store_option(*, must_exist: bool = False) -> Any:
    return click.option(
        "--store",
        "store_dir",
        type=click.Path(path_type=Path, file_okay=False, exists=must_exist),
        required=True,
        help="Path to the canonical results folder containing runs/.",
    )


def _pagination_options(func: Any) -> Any:
    func = click.option(
        "--offset",
        type=int,
        default=0,
        show_default=True,
        help="Zero-based starting offset for pagination.",
    )(func)
    func = click.option(
        "--limit",
        type=int,
        default=store.DEFAULT_PAGE_LIMIT,
        show_default=True,
        help=f"Maximum number of items to return (1-{store.MAX_PAGE_LIMIT}).",
    )(func)
    return func


def _fail(exc: Exception) -> click.ClickException:
    if isinstance(exc, RunVerificationError):
        return click.ClickException(
            "\n".join([str(exc.folder) + " failed verification:", *exc.problems])
        )
    return click.ClickException(str(exc))


_ERRORS = (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError)


@click.group(name="results")
@click.version_option(version=__version__, prog_name="livingproof-results")
def results() -> None:
    """Verify, store, load and list whole run folders described by run.json."""


@results.command("init")
@_store_option()
@click.option("--json", "as_json", is_flag=True, help="Output result as JSON.")
def init_command(store_dir: Path, as_json: bool) -> None:
    """Initialize a results folder with runs/ and index.json."""
    try:
        initialized = store.init_store(store_dir)
    except _ERRORS as exc:
        raise _fail(exc) from exc
    if as_json:
        click.echo(
            json.dumps(
                {"store": str(initialized), "index": str(store.index_path(initialized))},
                indent=2,
            )
        )
    else:
        click.echo(str(initialized))


@results.command("schema")
def schema_command() -> None:
    """Print the shipped run.json JSON Schema."""
    click.echo(schema_text(), nl=False)


@results.command("verify")
@click.argument("folder", type=click.Path(path_type=Path, file_okay=False))
@click.option("--json", "as_json", is_flag=True, help="Output result as JSON.")
def verify_command(folder: Path, as_json: bool) -> None:
    """Verify a run folder or a whole results folder against the run.json contract.

    A run folder (it holds run.json) is checked against the shipped schema, safe relative
    paths, every SHA-256 and the observation trial rules. A results folder (runs/ and
    index.json) checks every run that way, plus run ids against their folders, duplicate
    ids and the derived index.json.
    """
    if conformance.is_results_folder(folder):
        problems = conformance.conformance_problems(folder)
        if problems:
            raise click.ClickException("\n".join([f"{folder} failed conformance:", *problems]))
        run_ids = conformance.run_ids(folder)
        if as_json:
            payload = {"folder": str(folder), "ok": True, "runs": run_ids}
            click.echo(json.dumps(payload, indent=2))
        else:
            for run_id in run_ids:
                click.echo(run_id)
        return
    try:
        run = verify_run(folder)
    except _ERRORS as exc:
        raise _fail(exc) from exc
    if as_json:
        click.echo(json.dumps({"id": run.id, "folder": str(folder), "ok": True}, indent=2))
    else:
        click.echo(run.id)


@results.command("list")
@_store_option()
@_pagination_options
@click.option("--json", "as_json", is_flag=True, help="Output paginated JSON.")
def list_command(store_dir: Path, limit: int, offset: int, as_json: bool) -> None:
    """List stored runs from index.json (id, verdict, trial, started_at, manifest)."""
    try:
        page = store.list_runs_page(store_dir, limit=limit, offset=offset)
    except _ERRORS as exc:
        raise _fail(exc) from exc
    if as_json:
        click.echo(json.dumps(page.to_dict(), indent=2))
    else:
        for entry in page.items:
            click.echo(entry["id"])


@results.command("save")
@click.argument("folder", type=click.Path(path_type=Path, file_okay=False, exists=True))
@_store_option()
@click.option("--json", "as_json", is_flag=True, help="Output result as JSON.")
def save_command(folder: Path, store_dir: Path, as_json: bool) -> None:
    """Verify a run FOLDER and store it whole under runs/<id>/."""
    try:
        stored = store.save_run(store_dir, folder)
    except _ERRORS as exc:
        raise _fail(exc) from exc
    if as_json:
        click.echo(
            json.dumps(
                {"id": stored.name, "path": str(stored), "index": str(store.index_path(store_dir))},
                indent=2,
            )
        )
    else:
        click.echo(str(stored))


@results.command("load")
@click.argument("run_id")
@_store_option()
@click.option(
    "--dest",
    "dest",
    type=click.Path(path_type=Path),
    required=True,
    help="Where to put the whole run folder (must not exist or be empty).",
)
def load_command(run_id: str, store_dir: Path, dest: Path) -> None:
    """Copy the whole stored run RUN_ID to --dest."""
    try:
        written = store.load_run(store_dir, run_id, dest)
    except _ERRORS as exc:
        raise _fail(exc) from exc
    click.echo(str(written))


@results.command("show")
@click.argument("run_id")
@_store_option()
def show_command(run_id: str, store_dir: Path) -> None:
    """Print one stored run.json by RUN_ID."""
    try:
        run = store.open_stored_run(store_dir, run_id)
    except _ERRORS as exc:
        raise _fail(exc) from exc
    click.echo(json.dumps(run.manifest, indent=2))


@results.command("files")
@click.argument("run_id")
@_store_option()
@click.option("--role", default=None, help="Only artifacts with this role.")
@click.option("--producer", default=None, help="Only artifacts from this producer.")
@click.option("--json", "as_json", is_flag=True, help="Output artifact entries as JSON.")
def files_command(
    run_id: str,
    store_dir: Path,
    role: str | None,
    producer: str | None,
    as_json: bool,
) -> None:
    """List a stored run's artifacts by role or producer, with safe paths."""
    try:
        run = store.open_stored_run(store_dir, run_id)
        found = run.find(role=role, producer=producer)
        rows = [{**artifact.to_dict(), "location": str(run.path(artifact))} for artifact in found]
    except _ERRORS as exc:
        raise _fail(exc) from exc
    if as_json:
        click.echo(json.dumps(rows, indent=2))
    else:
        for row in rows:
            click.echo(row["location"])


@results.command("delete")
@click.argument("run_id")
@_store_option()
@click.option("--json", "as_json", is_flag=True, help="Output result as JSON.")
def delete_command(run_id: str, store_dir: Path, as_json: bool) -> None:
    """Delete one stored run by RUN_ID and update index.json."""
    try:
        store.delete_run(store_dir, run_id)
    except _ERRORS as exc:
        raise _fail(exc) from exc
    if as_json:
        click.echo(json.dumps({"deleted": run_id}, indent=2))
    else:
        click.echo(run_id)


@results.command("path")
@click.argument("run_id", required=False)
@_store_option()
@click.option("--dir", "as_dir", is_flag=True, help="Print the run folder instead of run.json.")
def path_command(run_id: str | None, store_dir: Path, as_dir: bool) -> None:
    """Print the path to a stored run.json, its folder (--dir), or the store."""
    if run_id is None and as_dir:
        raise click.UsageError("RUN_ID is required when using --dir.")
    try:
        if run_id is None:
            target = store.index_path(store_dir).parent
        elif as_dir:
            target = store.run_dir(store_dir, run_id, must_exist=True)
        else:
            target = store.run_path(store_dir, run_id, must_exist=True)
    except _ERRORS as exc:
        raise _fail(exc) from exc
    click.echo(str(target))


@results.group("index")
def index_group() -> None:
    """Locate, rebuild and show the derived top-level index.json."""


@index_group.command("path")
@_store_option()
def index_path_command(store_dir: Path) -> None:
    """Ensure index.json exists and print its path."""
    try:
        target = store.ensure_index(store_dir)
    except _ERRORS as exc:
        raise _fail(exc) from exc
    click.echo(str(target))


@index_group.command("rebuild")
@_store_option()
@click.option(
    "--limit",
    type=click.IntRange(min=1),
    default=None,
    help="List only the newest LIMIT runs and record whether older runs were left out.",
)
@click.option(
    "--more-available",
    is_flag=True,
    help=(
        "Record more_available: true when older runs exist beyond --limit without storing an "
        "extra run (requires --limit and at least LIMIT readable runs)."
    ),
)
@click.option("--json", "as_json", is_flag=True, help="Output result as JSON.")
def index_rebuild_command(
    store_dir: Path, limit: int | None, more_available: bool, as_json: bool
) -> None:
    """Rebuild index.json from the runs/<id>/run.json files alone."""
    if more_available and limit is None:
        quoted = shlex.quote(str(store_dir))
        raise click.UsageError(
            "--more-available requires --limit. Example: "
            f"livingproof-results index rebuild --store {quoted} --limit 20 --more-available"
        )
    try:
        target = store.rebuild_index(
            store_dir,
            limit=limit,
            more_available=True if more_available else None,
        )
        index = store.load_index(store_dir, rebuild_if_missing=False)
    except _ERRORS as exc:
        raise _fail(exc) from exc
    if as_json:
        payload = {
            "index": str(target),
            "count": len(index["runs"]),
            "limit": index["limit"],
            "more_available": index["more_available"],
        }
        click.echo(json.dumps(payload, indent=2))
    else:
        click.echo(str(target))


@index_group.command("show")
@_store_option()
@_pagination_options
@click.option("--rebuild", is_flag=True, help="Rebuild index.json from runs/ before reading.")
def index_show_command(store_dir: Path, limit: int, offset: int, rebuild: bool) -> None:
    """Print a paginated slice of index.json."""
    try:
        if rebuild:
            store.rebuild_index(store_dir)
        page = store.list_runs_page(store_dir, limit=limit, offset=offset)
    except _ERRORS as exc:
        raise _fail(exc) from exc
    click.echo(json.dumps(page.to_dict(), indent=2))


@results.command("junit")
@click.option(
    "--run",
    "run_folders",
    multiple=True,
    type=click.Path(path_type=Path),
    help="Verified run folder from this execution (repeatable). Never reads index.json.",
)
@click.option(
    "--runs-dir",
    "runs_dir",
    type=click.Path(path_type=Path, file_okay=False),
    default=None,
    help="Directory holding run folders from this execution (scans immediate child folders only).",
)
@click.option(
    "--planned",
    "planned_path",
    type=click.Path(path_type=Path, dir_okay=False, exists=True),
    default=None,
    help="JSON file listing planned trials so missing results appear as infrastructure errors.",
)
@click.option(
    "--out",
    "output_path",
    type=click.Path(path_type=Path, dir_okay=False),
    required=True,
    help="Where to write the JUnit XML report.",
)
@click.option(
    "--suite-name",
    default=junit.DEFAULT_SUITE_NAME,
    show_default=True,
    help="Name of the <testsuite> element in the JUnit XML output.",
)
@click.option(
    "--report-base-url",
    default=None,
    help="Optional http(s) customer report base URL used to build per-run #run=<id> links.",
)
@click.option("--json", "as_json", is_flag=True, help="Output summary counts as JSON.")
def junit_command(
    run_folders: tuple[Path, ...],
    runs_dir: Path | None,
    planned_path: Path | None,
    output_path: Path,
    suite_name: str,
    report_base_url: str | None,
    as_json: bool,
) -> None:
    """Export verified run folders from this execution as JUnit XML.

    Reads each run folder directly (never the rolling index.json History index), keeps
    original automated verdicts on revised runs, and records invalid/missing folders,
    stop-record execution errors, and missing planned trials as infrastructure errors.
    """
    if not run_folders and runs_dir is None and planned_path is None:
        raise click.UsageError(
            "Provide at least one of --run, --runs-dir, or --planned. "
            "Example: livingproof-results junit --run path/to/run --out artifacts/scenarios.xml"
        )
    try:
        folders: list[Path] = list(run_folders)
        if runs_dir is not None:
            folders.extend(junit.collect_run_folders(runs_dir))
        planned_trials = junit.load_planned_trials(planned_path) if planned_path else None
        report = junit.write_junit(
            output_path,
            folders,
            planned=planned_trials,
            suite_name=suite_name,
            report_base_url=report_base_url,
        )
    except _ERRORS as exc:
        raise _fail(exc) from exc
    if as_json:
        click.echo(json.dumps(report.summary_dict(output=output_path), indent=2))
    else:
        click.echo(str(output_path))
