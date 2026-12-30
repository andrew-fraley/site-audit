"""Run a whole batch: resume, stop between sites, write every output (SPEC 6.4, 12).

The unit of work is one site. Each finished site is saved in one transaction, so a
batch can be stopped at any point and resumed later without refetching or
duplicating anything that was already saved.
"""

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from site_audit.config import Config
from site_audit.fetch.http import PoliteClient
from site_audit.fetch.psi import PsiClient
from site_audit.inputs import InputRow
from site_audit.models import RunStatus, TlsInfo
from site_audit.pipeline import audit_site
from site_audit.reports.write import write_batch_outputs
from site_audit.scoring import Score
from site_audit.snapshot import SiteTarget
from site_audit.store import RunRecord, get_or_create_site, save_run
from site_audit.store_batch import finish_batch, finished_site_ids, reclassify_site, start_batch
from site_audit.urls import matches_entry

_BLOCKED_KINDS = {RunStatus.BLOCKED, RunStatus.ROBOTS_DISALLOWED, RunStatus.UNREACHABLE}


@dataclass
class BatchOptions:
    name: str
    limit: int | None = None  # audit at most this many sites in this run
    fresh: bool = False
    retry_failed: bool = False
    probe_links: bool = True
    with_input: bool = False  # also write <input-stem>.audited.csv


@dataclass
class Progress:
    """What the progress bar shows (SPEC 12.6)."""

    total: int  # sites to audit in this run
    done: int = 0
    skipped: int = 0  # already finished in an earlier run
    blocked: int = 0
    failed: int = 0
    current: str | None = None


@dataclass
class BatchResult:
    name: str
    progress: Progress
    remaining: int  # sites still without a run
    interrupted: bool
    needs_review: bool
    files: list[Path] = field(default_factory=list)


@dataclass
class Tools:
    """Everything with side effects, passed in so tests can replace it."""

    client: PoliteClient
    psi: PsiClient | None
    now: Callable[[], datetime]
    tls_check: Callable[[str, datetime], TlsInfo]
    sleep: Callable[[float], None]


def run_batch(
    plan_rows: list[InputRow],
    source_path: Path,
    source_sha256: str,
    config: Config,
    conn: sqlite3.Connection,
    out_root: Path,
    options: BatchOptions,
    tools: Tools,
    directory: list[str],
    should_stop: Callable[[], bool] = lambda: False,
    on_progress: Callable[[Progress], None] = lambda progress: None,
) -> BatchResult:
    info = start_batch(
        conn, options.name, str(source_path), source_sha256, plan_rows, options.fresh
    )
    finished = finished_site_ids(conn, info.id, options.retry_failed)
    queue = [
        (row, get_or_create_site(conn, row.site_key or ""))
        for row in plan_rows
        if row.input_status.value == "audit"
    ]
    todo = [(row, site_id) for row, site_id in queue if site_id not in finished]
    progress = Progress(
        total=len(todo[: options.limit] if options.limit else todo), skipped=len(queue) - len(todo)
    )
    interrupted = False
    try:
        for row, site_id in todo[: progress.total]:
            if should_stop():
                interrupted = True
                break
            progress.current = row.site_key
            on_progress(progress)
            status = _audit_one(row, site_id, info.id, config, conn, options, tools, directory)
            progress.done += 1
            progress.blocked += status in _BLOCKED_KINDS
            progress.failed += status is RunStatus.ERROR
        progress.current = None
        on_progress(progress)
    finally:
        # Even after an interrupt, every output reflects what is saved so far.
        source = source_path if options.with_input else None
        files = write_batch_outputs(conn, info.name, config, out_root, source)
    remaining = len(queue) - len(finished_site_ids(conn, info.id, retry_failed=False))
    if remaining == 0 and not interrupted:
        finish_batch(conn, info.id)
    review = conn.execute(
        "SELECT COUNT(*) FROM audit_runs WHERE batch_id = ? AND needs_manual_review = 1",
        (info.id,),
    ).fetchone()[0]
    return BatchResult(info.name, progress, remaining, interrupted, review > 0, files)


def _audit_one(
    row: InputRow,
    site_id: int,
    batch_id: int,
    config: Config,
    conn: sqlite3.Connection,
    options: BatchOptions,
    tools: Tools,
    directory: list[str],
) -> RunStatus:
    target = SiteTarget(
        site_key=row.site_key or "",
        host=urlsplit(row.homepage).hostname or "",
        name=row.name,
        row_key=row.row_key,
        maps_phone=row.phone,
    )
    started = tools.now()
    final_url = None
    try:
        audit = audit_site(
            target,
            tools.client,
            config,
            tools.now,
            tools.tls_check,
            tools.sleep,
            options.probe_links,
            tools.psi,
        )
        run, results, score = audit.run, audit.results, audit.score
        final_url = audit.snapshot.final_url
    except Exception as exc:  # one broken site must not stop the batch
        stamp = started.isoformat(timespec="seconds")
        run = RunRecord(
            RunStatus.ERROR,
            stamp,
            tools.now().isoformat(timespec="seconds"),
            needs_manual_review=True,
            note=f"{type(exc).__name__}: {exc}"[:300],
        )
        results, score = [], Score(score=None, coverage=None, provisional=True)
    log = tools.client.log + (tools.psi.log if tools.psi else [])
    save_run(conn, batch_id, site_id, run, results, score, config.scoring.severity_points, log)
    tools.client.log.clear()
    if tools.psi:
        tools.psi.log.clear()
    if final_url and (entry := _directory_entry(final_url, directory)):
        reclassify_site(conn, batch_id, site_id, f"redirects to a directory host ({entry})")
    return run.status


def _directory_entry(url: str, directory: list[str]) -> str | None:
    parts = urlsplit(url)
    host, path = parts.hostname or "", parts.path or "/"
    return next((e for e in directory if matches_entry(host, path, e)), None)
