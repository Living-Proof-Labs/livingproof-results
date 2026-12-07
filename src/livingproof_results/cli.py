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


@results.command("save-file")
@click.argument("run_id")
@_store_option()
@click.option(
    "--source",
    "-s",
    "source_path",
    type=click.Path(path_type=Path, exists=True, dir_okay=False),
    required=True,
    help="Path to the local source file to copy into the run folder.",
)
@click.option(
    "--dest",
    "-d",
    "dest_path",
    type=str,
    default=None,
    help=(
        "Relative destination file path or folder inside the run folder "
        "(trailing '/' or --dir saves with the source filename)."
    ),
)
@click.option(
    "--dir",
    "dest_is_dir",
    is_flag=True,
    help="Treat --dest as a relative folder inside the run folder.",
)
@click.option("--json", "as_json", is_flag=True, help="Output result as JSON.")
def save_file_command(
    run_id: str,
    store_dir: Path,
    source_path: Path,
    dest_path: str | None,
    dest_is_dir: bool,
    as_json: bool,
) -> None:
    """Save a payload or media file into a run folder at a relative path."""
    try:
        written = store.save_file(
            store_dir,
            run_id,
            source_path,
            dest_path,
            dest_is_dir=dest_is_dir,
        )
    except (FileNotFoundError, OSError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc
    if as_json:
        folder = store.run_dir(store_dir, run_id)
        click.echo(
            json.dumps(
                {
                    "id": run_id,
                    "relative_path": written.relative_to(folder).as_posix(),
                    "path": str(written),
                },
                indent=2,
            )
        )
    else:
        click.echo(str(written))


@results.command("list-files")
@click.argument("run_id")
@_store_option()
@_pagination_options
@click.option("--json", "as_json", is_flag=True, help="Output paginated JSON.")
def list_files_command(
    run_id: str,
    store_dir: Path,
    limit: int,
    offset: int,
    as_json: bool,
) -> None:
    """List relative payload file paths inside a run folder (excluding run.json)."""
    try:
        page = store.list_run_files_page(store_dir, run_id, limit=limit, offset=offset)
    except (FileNotFoundError, ValueError, TypeError) as exc:
        raise click.ClickException(str(exc)) from exc
    if as_json:
        click.echo(json.dumps(page.to_dict(), indent=2))
    else:
        for rel_path in page.items:
            click.echo(rel_path)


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
@click.option(
    "--file",
    "rel_file",
    type=str,
    default=None,
    help="Print the path to a relative payload file inside the run folder.",
)
def path_command(
    run_id: str | None,
    store_dir: Path,
    as_dir: bool,
    rel_file: str | None,
) -> None:
    """Print the path to run.json, a run folder (--dir), a payload file (--file), or the store."""
    if as_dir and rel_file is not None:
        raise click.UsageError("Cannot combine --dir and --file.")
    if run_id is None and (as_dir or rel_file is not None):
        raise click.UsageError("RUN_ID is required when using --dir or --file.")
    try:
        if run_id is None:
            target = store.index_path(store_dir).parent
        elif rel_file is not None:
            target = store.file_path(store_dir, run_id, rel_file, must_exist=True)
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
@click.argument("run_id", required=False)
@_store_option()
def index_path_command(run_id: str | None, store_dir: Path) -> None:
    """Ensure index.json exists (store-wide or for RUN_ID) and print its path."""
    try:
        if run_id is None:
            target = store.ensure_index(store_dir)
        else:
            target = store.ensure_run_index(store_dir, run_id)
    except (FileNotFoundError, ValueError, TypeError, json.JSONDecodeError) as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(str(target))


@index_group.command("rebuild")
@click.argument("run_id", required=False)
@_store_option()
@click.option("--json", "as_json", is_flag=True, help="Output result as JSON.")
def index_rebuild_command(run_id: str | None, store_dir: Path, as_json: bool) -> None:
    """Rebuild index.json (store-wide or for RUN_ID) from files on disk."""
    try:
        if run_id is None:
            target = store.rebuild_index(store_dir)
            data = store.load_index(store_dir, rebuild_if_missing=False)
            count = len(data["runs"])
        else:
            target = store.rebuild_run_index(store_dir, run_id)
            data = store.load_run_index(store_dir, run_id, rebuild_if_missing=False)
            count = len(data["files"])
    except (FileNotFoundError, ValueError, TypeError, json.JSONDecodeError) as exc:
        raise click.ClickException(str(exc)) from exc
    if as_json:
        click.echo(json.dumps({"index": str(target), "count": count}, indent=2))
    else:
        click.echo(str(target))


@index_group.command("show")
@click.argument("run_id", required=False)
@_store_option()
@_pagination_options
@click.option(
    "--rebuild",
    is_flag=True,
    help="Rebuild index.json from disk before reading.",
)
def index_show_command(
    run_id: str | None,
    store_dir: Path,
    limit: int,
    offset: int,
    rebuild: bool,
) -> None:
    """Print index.json (paginated store index, or per-run index for RUN_ID)."""
    try:
        if run_id is None:
            if rebuild:
                store.rebuild_index(store_dir)
            page = store.list_index_page(store_dir, limit=limit, offset=offset)
            click.echo(json.dumps(page.to_dict(), indent=2))
        else:
            if rebuild:
                store.rebuild_run_index(store_dir, run_id)
            data = store.load_run_index(store_dir, run_id)
            click.echo(json.dumps(data, indent=2))
    except (FileNotFoundError, ValueError, TypeError, json.JSONDecodeError) as exc:
        raise click.ClickException(str(exc)) from exc
