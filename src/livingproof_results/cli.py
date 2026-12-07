# SPDX-License-Identifier: Apache-2.0
"""CLI entry point for livingproof-results."""

import json
import sys
from pathlib import Path
from typing import Any

import click

from livingproof_results import __version__, store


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


def _read_json_payload(file_path: str | None) -> dict[str, Any]:
    if file_path is None:
        if sys.stdin.isatty():
            raise click.UsageError(
                "No input provided. Pass --file PATH (or --file -) or pipe JSON on stdin."
            )
        raw = sys.stdin.read()
    elif file_path == "-":
        raw = sys.stdin.read()
    else:
        path = Path(file_path)
        if not path.is_file():
            raise click.ClickException(f"Input JSON file does not exist: {path}")
        raw = path.read_text(encoding="utf-8")

    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise click.ClickException(f"Invalid JSON input: {exc}") from exc

    if not isinstance(payload, dict):
        raise click.ClickException("Run payload must be a JSON object.")
    return payload


@click.group(name="results")
@click.version_option(version=__version__, prog_name="livingproof-results")
def results() -> None:
    """Manage and inspect stored verification runs in a results folder."""


@results.command("init")
@_store_option()
@click.option("--json", "as_json", is_flag=True, help="Output result as JSON.")
def init_command(store_dir: Path, as_json: bool) -> None:
    """Initialize a results folder with runs/ and index.json."""
    try:
        initialized = store.init_store(store_dir)
    except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
        raise click.ClickException(str(exc)) from exc
    if as_json:
        click.echo(
            json.dumps(
                {"store": str(initialized), "index": str(store.index_path(initialized))},
                indent=2,
            )
        )
    else:
        click.echo(str(initialized))


@results.command("list")
@_store_option()
@_pagination_options
@click.option("--json", "as_json", is_flag=True, help="Output paginated JSON.")
def list_command(store_dir: Path, limit: int, offset: int, as_json: bool) -> None:
    """List saved run IDs in the results folder."""
    try:
        page = store.list_runs_page(store_dir, limit=limit, offset=offset)
    except (FileNotFoundError, ValueError, TypeError) as exc:
        raise click.ClickException(str(exc)) from exc
    if as_json:
        click.echo(json.dumps(page.to_dict(), indent=2))
    else:
        for run_id in page.items:
            click.echo(run_id)


@results.command("load")
@click.argument("run_id")
@_store_option()
def load_command(run_id: str, store_dir: Path) -> None:
    """Load and print one stored run JSON by RUN_ID."""
    try:
        payload = store.load_run(store_dir, run_id)
    except (FileNotFoundError, ValueError, TypeError, json.JSONDecodeError) as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(json.dumps(payload, indent=2))


@results.command("save")
@click.argument("run_id")
@_store_option()
@click.option(
    "--file",
    "file_path",
    type=str,
    default=None,
    help="Path to a JSON object file to store, or '-' to read from stdin.",
)
@click.option("--json", "as_json", is_flag=True, help="Output result as JSON.")
def save_command(run_id: str, store_dir: Path, file_path: str | None, as_json: bool) -> None:
    """Save a run JSON object under RUN_ID and update index.json."""
    payload = _read_json_payload(file_path)
    try:
        written = store.save_run(store_dir, run_id, payload)
    except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
        raise click.ClickException(str(exc)) from exc
    if as_json:
        click.echo(
            json.dumps(
                {
                    "id": run_id,
                    "path": str(written),
                    "index": str(store.index_path(store_dir)),
                },
                indent=2,
            )
        )
    else:
        click.echo(str(written))


@results.command("delete")
@click.argument("run_id")
@_store_option()
@click.option("--json", "as_json", is_flag=True, help="Output result as JSON.")
def delete_command(run_id: str, store_dir: Path, as_json: bool) -> None:
    """Delete one stored run by RUN_ID and update index.json."""
    try:
        store.delete_run(store_dir, run_id)
    except (FileNotFoundError, ValueError, TypeError, json.JSONDecodeError) as exc:
        raise click.ClickException(str(exc)) from exc
    if as_json:
        click.echo(json.dumps({"deleted": run_id}, indent=2))
    else:
        click.echo(run_id)


@results.command("path")
@click.argument("run_id", required=False)
@_store_option()
@click.option(
    "--dir",
    "as_dir",
    is_flag=True,
    help="Print the run folder (<store>/runs/<id>) instead of run.json.",
)
def path_command(run_id: str | None, store_dir: Path, as_dir: bool) -> None:
    """Print the path to a stored run.json (or folder with --dir), or the store folder."""
    try:
        if run_id is None:
            target = store.index_path(store_dir).parent
        elif as_dir:
            target = store.run_dir(store_dir, run_id, must_exist=True)
        else:
            target = store.run_path(store_dir, run_id, must_exist=True)
    except (FileNotFoundError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(str(target))


@results.group("index")
def index_group() -> None:
    """Locate, build, and inspect the derived index.json file."""


@index_group.command("path")
@_store_option()
def index_path_command(store_dir: Path) -> None:
    """Ensure index.json exists (building it if missing) and print its path."""
    try:
        target = store.ensure_index(store_dir)
    except (FileNotFoundError, ValueError, TypeError, json.JSONDecodeError) as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(str(target))


@index_group.command("rebuild")
@_store_option()
@click.option("--json", "as_json", is_flag=True, help="Output result as JSON.")
def index_rebuild_command(store_dir: Path, as_json: bool) -> None:
    """Rebuild index.json from all runs/<id>/run.json files."""
    try:
        target = store.rebuild_index(store_dir)
        data = store.load_index(store_dir, rebuild_if_missing=False)
    except (FileNotFoundError, ValueError, TypeError, json.JSONDecodeError) as exc:
        raise click.ClickException(str(exc)) from exc
    if as_json:
        click.echo(json.dumps({"index": str(target), "count": len(data["runs"])}, indent=2))
    else:
        click.echo(str(target))


@index_group.command("show")
@_store_option()
@_pagination_options
@click.option(
    "--rebuild",
    is_flag=True,
    help="Rebuild index.json from runs/ before reading.",
)
def index_show_command(store_dir: Path, limit: int, offset: int, rebuild: bool) -> None:
    """Print paginated entries from index.json (building it if missing)."""
    try:
        if rebuild:
            store.rebuild_index(store_dir)
        page = store.list_index_page(store_dir, limit=limit, offset=offset)
    except (FileNotFoundError, ValueError, TypeError, json.JSONDecodeError) as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(json.dumps(page.to_dict(), indent=2))
