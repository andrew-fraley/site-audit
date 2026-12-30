"""Terminal output with Rich (SPEC 12.6). Display only: nothing here decides anything."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from rich.console import Console
from rich.progress import BarColumn, MofNCompleteColumn, TextColumn
from rich.progress import Progress as Bar
from rich.table import Table

from site_audit.api import AuditResult, BatchPlan
from site_audit.batch import BatchResult, Progress
from site_audit.checks import Check
from site_audit.inputs import InputStatus
from site_audit.models import Status
from site_audit.store_batch import BatchStatus


def print_plan(plan: BatchPlan, console: Console, rows: bool = True) -> None:
    """The plan: counts per status, then (for --dry-run) one line per input row."""
    counts = plan.counts()
    summary = Table(title=f"Plan for {plan.source_path.name}", title_justify="left")
    summary.add_column("input_status")
    summary.add_column("rows", justify="right")
    for status in InputStatus:
        summary.add_row(status.value, str(counts.get(status, 0)))
    summary.add_row("total", str(len(plan.rows)), style="bold")
    console.print(summary)
    console.print(f"Sites to audit: {len(plan.to_audit())}\n")
    if not rows:
        return

    listing = Table(show_lines=False)
    for name in ("#", "name", "status", "site", "note"):
        listing.add_column(name, overflow="fold")
    for row in plan.rows:
        listing.add_row(
            str(row.row_number),
            row.name or "",
            row.input_status.value,
            row.site_key or "",
            row.input_note,
        )
    console.print(listing)


def print_checks(checks: list[Check], console: Console) -> None:
    """Every registered check with the attributes that drive scoring and summaries."""
    table = Table(title=f"{len(checks)} registered checks", title_justify="left")
    for name in ("id", "title", "severity", "confidence", "summary"):
        table.add_column(name)
    for check in checks:
        table.add_row(
            check.id,
            check.title,
            check.severity.value,
            check.confidence.value,
            "yes" if check.summary_eligible else "no",
        )
    console.print(table)


_SEVERITY_ORDER = {"critical": 0, "major": 1, "minor": 2, "info": 3}


def print_audit(result: AuditResult, console: Console) -> None:
    """SPEC 12.6: status and score, then one line per check that did not pass."""
    audit = result.audit
    score = audit.score
    if score.score is None:
        shown = "not scored"
    else:
        shown = f"{score.score}{'*' if score.provisional else ''} / 100"
    coverage = f" (coverage {score.coverage:.0%})" if score.coverage is not None else ""
    console.print(
        f"[bold]{result.site_key}[/bold]  status: {audit.run.status.value}  "
        f"score: {shown}{coverage}"
    )
    if score.provisional:
        console.print("* provisional: too few checks could be judged for a reliable score.")
    others = [r for r in audit.results if r.status is not Status.PASS]
    others.sort(key=lambda r: (_SEVERITY_ORDER[r.severity.value], r.check_id))
    table = Table(show_header=True)
    for name in ("check", "result", "severity", "finding"):
        table.add_column(name, overflow="fold")
    for r in others:
        table.add_row(r.check_id, r.status.value, r.severity.value, r.finding)
    console.print(table)
    passed = len(audit.results) - len(others)
    console.print(f"{passed} of {len(audit.results)} checks passed. Saved as run {result.run_id}.")
    for note in audit.snapshot.notes:
        console.print(f"note: {note}")


@contextmanager
def batch_progress(console: Console) -> Iterator[Callable[[Progress], None]]:
    """A progress bar with done/skipped/blocked/failed counts and the current site."""
    bar = Bar(
        TextColumn("Auditing"),
        BarColumn(),
        MofNCompleteColumn(),
        TextColumn("{task.fields[counts]}"),
        TextColumn("[bold]{task.fields[site]}"),
        console=console,
    )
    with bar:
        task = bar.add_task("audit", total=None, counts="", site="")

        def update(p: Progress) -> None:
            counts = f"skipped {p.skipped} · blocked {p.blocked} · failed {p.failed}"
            bar.update(task, total=p.total, completed=p.done, counts=counts, site=p.current or "")

        yield update


def print_batch_result(result: BatchResult, out_root: Path, console: Console) -> None:
    p = result.progress
    console.print(
        f"Batch [bold]{result.name}[/bold]: audited {p.done} this run, {p.skipped} "
        f"already done, {p.blocked} blocked or unreachable, {p.failed} failed."
    )
    if result.interrupted or result.remaining:
        console.print(f"{result.remaining} site(s) left. Rerun the same command to continue.")
    console.print(f"Outputs: {out_root / result.name}/ (batch-summary.md, audits.csv, reports/)")
    if result.needs_review:
        console.print("Some sites need a manual look: see section 2 of batch-summary.md.")


def print_status(statuses: list[BatchStatus], console: Console) -> None:
    table = Table(title="Batches", title_justify="left")
    for name in ("batch", "created", "finished", "input rows", "runs", "left"):
        table.add_column(name, overflow="fold")
    for s in statuses:
        rows = ", ".join(f"{k} {v}" for k, v in sorted(s.rows.items()))
        runs = ", ".join(f"{k} {v}" for k, v in sorted(s.runs.items())) or "-"
        table.add_row(
            s.name, s.created_at[:16], (s.finished_at or "-")[:16], rows, runs, str(s.remaining)
        )
    console.print(table)
