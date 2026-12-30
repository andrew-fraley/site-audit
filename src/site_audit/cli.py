"""Command-line entry point (Typer app).

A thin layer: logic lives in site_audit.api and below (architecture rule 7).
Commands are added milestone by milestone (docs/BUILD_GUIDE.md).
"""

from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console

from site_audit import __version__, paths
from site_audit.api import audit_url, export_batch
from site_audit.checks import all_checks
from site_audit.cli_batch import batch, status
from site_audit.cli_common import warn_placeholder_contact
from site_audit.config import ConfigError, load_settings
from site_audit.display import print_audit, print_checks
from site_audit.doctor import run_doctor
from site_audit.inputs import InputError
from site_audit.urls import InvalidUrl

app = typer.Typer(
    help="Audit small-business websites: SQLite results, printable reports, email-ready summaries.",
    no_args_is_help=True,
)


def _show_version(value: bool) -> None:
    # Eager callback: prints and exits before Typer asks for a subcommand.
    if value:
        typer.echo(f"site-audit {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: Annotated[
        bool,
        typer.Option(
            "--version", callback=_show_version, is_eager=True, help="Show the version and exit."
        ),
    ] = False,
) -> None:
    """site-audit: observed facts only, never guesses. A missing finding beats a wrong one."""


@app.command("audit")
def audit(
    url: Annotated[str, typer.Argument(help="Website to audit, e.g. example.com.")],
    name: Annotated[str | None, typer.Option(help="Business name for the report.")] = None,
    refresh: Annotated[
        bool, typer.Option("--refresh", help="Ignore the cache and fetch everything again.")
    ] = False,
    no_links: Annotated[
        bool, typer.Option("--no-links", help="Skip link probes for a faster pass.")
    ] = False,
    no_psi: Annotated[
        bool, typer.Option("--no-psi", help="Skip the PageSpeed Insights call.")
    ] = False,
    out: Annotated[Path | None, typer.Option(help="Folder for report files.")] = None,
) -> None:
    """Audit one website now and save the result (batch `oneoff`)."""
    out = out or paths.OUTPUT_DIR
    warn_placeholder_contact()
    settings = load_settings(paths.ENV_FILE)
    try:
        result = audit_url(
            url,
            paths.CONFIG_DIR,
            paths.DB_PATH,
            name=name,
            refresh=refresh,
            probe_links=not no_links,
            run_psi=not no_psi,
            psi_api_key=settings.psi_api_key,
            out_root=out,
        )
    except (ConfigError, InputError, InvalidUrl) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    print_audit(result, Console())
    for path in result.report_paths:
        typer.echo(f"Wrote {path}")
    if result.audit.run.needs_manual_review:
        raise typer.Exit(code=2)  # SPEC 13: finished, but needs a human look


@app.command("export")
def export(
    batch: Annotated[str, typer.Argument(help="Batch name, e.g. oneoff.")],
    with_input: Annotated[
        Path | None,
        typer.Option(
            "--with-input",
            exists=True,
            dir_okay=False,
            help="Original CSV: also write <input>.audited.csv.",
        ),
    ] = None,
    out: Annotated[Path | None, typer.Option(help="Folder for report files.")] = None,
) -> None:
    """Rebuild a batch's reports and CSV files from the database alone (no network)."""
    out = out or paths.OUTPUT_DIR
    try:
        written = export_batch(batch, paths.CONFIG_DIR, paths.DB_PATH, out, with_input)
    except (ConfigError, InputError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    typer.echo(f"Wrote {len(written)} files under {out / batch}")


@app.command("checks")
def checks() -> None:
    """List every registered check: id, severity, confidence, summary eligibility."""
    print_checks(all_checks(), Console())


@app.command("doctor")
def doctor(
    no_psi_call: Annotated[
        bool, typer.Option("--no-psi-call", help="Don't make the PageSpeed test call.")
    ] = False,
) -> None:
    """Check config, user agent, cache folder and PSI key (one test call)."""
    typer.echo(f"site-audit {__version__}")
    lines = run_doctor(paths.CONFIG_DIR, load_settings(paths.ENV_FILE), psi_call=not no_psi_call)
    marks = {True: "ok  ", False: "FAIL", None: "warn"}
    for line in lines:
        typer.echo(f"  {marks[line.ok]}  {line.name}: {line.detail}")
    if any(line.ok is False for line in lines):
        raise typer.Exit(code=1)


# Batch commands live in cli_batch.py to keep each file small.
app.command("batch")(batch)
app.command("status")(status)
