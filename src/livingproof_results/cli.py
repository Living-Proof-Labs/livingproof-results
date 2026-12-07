# SPDX-License-Identifier: Apache-2.0
"""CLI entry point for livingproof-results."""

import json
from pathlib import Path

import click

from livingproof_results import __version__, store


@click.group(name="results")
@click.version_option(version=__version__, prog_name="livingproof-results")
def results() -> None:
    """List and load stored verification runs from a results folder."""


@results.command("list")
@click.option(
    "--store",
    "store_dir",
    type=click.Path(path_type=Path, file_okay=False),
    required=True,
    help="Path to the canonical results folder containing runs/.",
)
def list_command(store_dir: Path) -> None:
    """List saved run IDs in the results folder."""
    try:
        run_ids = store.list_runs(store_dir)
    except FileNotFoundError as exc:
        raise click.ClickException(str(exc)) from exc
    for run_id in run_ids:
        click.echo(run_id)


@results.command("load")
@click.argument("run_id")
@click.option(
    "--store",
    "store_dir",
    type=click.Path(path_type=Path, file_okay=False),
    required=True,
    help="Path to the canonical results folder containing runs/.",
)
def load_command(run_id: str, store_dir: Path) -> None:
    """Load and print one stored run JSON by RUN_ID."""
    try:
        payload = store.load_run(store_dir, run_id)
    except (FileNotFoundError, ValueError, json.JSONDecodeError) as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(json.dumps(payload, indent=2))
