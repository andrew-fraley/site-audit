"""The `batch` and `status` commands (registered in cli.py). A thin layer over api."""

import signal
import threading
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console

from site_audit import paths
from site_audit.api import batch_status, plan_batch, run_batch_csv
from site_audit.batch import BatchOptions
from site_audit.cli_common import warn_placeholder_contact
from site_audit.config import ConfigError, load_settings
from site_audit.display import batch_progress, print_batch_result, print_plan, print_status
from site_audit.inputs import InputError
from site_audit.store_batch import BatchConflict

EXIT_REVIEW, EXIT_INTERRUPTED = 2, 130  # SPEC 13


def batch(
    csv_path: Annotated[
        Path, typer.Argument(exists=True, dir_okay=False, readable=True, help="Input CSV.")
    ],
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Print the classification plan and write nothing.")
    ] = False,
    name: Annotated[
        str | None, typer.Option(help="Batch name (default: the CSV file name).")
    ] = None,
    url_column: Annotated[str | None, typer.Option(help="Column with the website URL.")] = None,
    name_column: Annotated[str | None, typer.Option(help="Column with the business name.")] = None,
    id_column: Annotated[str | None, typer.Option(help="Column with the row ID.")] = None,
    phone_column: Annotated[str | None, typer.Option(help="Column with the phone.")] = None,
    limit: Annotated[int | None, typer.Option(help="Audit at most N sites this run.")] = None,
    fresh: Annotated[
        bool, typer.Option("--fresh", help="Start over (the old batch is kept, renamed).")
    ] = False,
    refresh: Annotated[bool, typer.Option("--refresh", help="Ignore the cache.")] = False,
    retry_failed: Annotated[
        bool, typer.Option("--retry-failed", help="Re-run error, partial, unreachable, blocked.")
    ] = False,
    include_skipped: Annotated[
        bool, typer.Option("--include-skipped", help="Also audit hosts on the skip list.")
    ] = False,
    no_links: Annotated[bool, typer.Option("--no-links", help="Skip link probes.")] = False,
    with_input: Annotated[
        bool, typer.Option("--with-input", help="Also write <input>.audited.csv.")
    ] = False,
    out: Annotated[Path | None, typer.Option(help="Folder for output files.")] = None,
) -> None:
    """Audit every website in a CSV (resumable). The input file is never modified."""
    out = out or paths.OUTPUT_DIR
    columns = {"url": url_column, "name": name_column, "id": id_column, "phone": phone_column}
    console = Console()
    try:
        plan = plan_batch(
            csv_path,
            paths.CONFIG_DIR,
            url_column=url_column,
            name_column=name_column,
            id_column=id_column,
            phone_column=phone_column,
            include_skipped=include_skipped,
        )
    except (ConfigError, InputError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    print_plan(plan, console, rows=dry_run)
    if dry_run:
        return
    warn_placeholder_contact()
    options = BatchOptions(
        name=name or csv_path.stem,
        limit=limit,
        fresh=fresh,
        retry_failed=retry_failed,
        probe_links=not no_links,
        with_input=with_input,
    )
    stop = _stop_on_ctrl_c()
    try:
        with batch_progress(console) as update:
            result = run_batch_csv(
                csv_path,
                paths.CONFIG_DIR,
                paths.DB_PATH,
                options,
                columns=columns,
                include_skipped=include_skipped,
                refresh=refresh,
                psi_api_key=load_settings(paths.ENV_FILE).psi_api_key,
                out_root=out,
                should_stop=stop.is_set,
                on_progress=update,
            )
    except (BatchConflict, ConfigError, InputError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    except KeyboardInterrupt as exc:  # a second Ctrl+C: stop at once
        typer.echo("Stopped. Saved sites are kept; rerun the same command to resume.", err=True)
        raise typer.Exit(code=EXIT_INTERRUPTED) from exc
    finally:
        signal.signal(signal.SIGINT, signal.default_int_handler)
    print_batch_result(result, out, console)
    if result.interrupted:
        raise typer.Exit(code=EXIT_INTERRUPTED)
    if result.needs_review:
        raise typer.Exit(code=EXIT_REVIEW)


def status(
    batch_name: Annotated[str | None, typer.Argument(metavar="BATCH", help="Batch name.")] = None,
) -> None:
    """Counts by status, and how many sites are left to audit."""
    statuses = batch_status(paths.DB_PATH, batch_name)
    if not statuses:
        typer.echo(f"No batch named {batch_name!r}." if batch_name else "No batches yet.")
        raise typer.Exit(code=1 if batch_name else 0)
    print_status(statuses, Console())


def _stop_on_ctrl_c() -> threading.Event:
    """First Ctrl+C: finish the current site, then stop (SPEC 6.4). Second: stop now."""
    stop = threading.Event()

    def handler(signum: int, frame: object) -> None:
        if stop.is_set():
            raise KeyboardInterrupt
        stop.set()
        typer.echo("\nStopping after the current site (Ctrl+C again to stop now)...", err=True)

    signal.signal(signal.SIGINT, handler)
    return stop
