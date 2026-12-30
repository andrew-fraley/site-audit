"""SQLite reads and writes for batches and their input rows (SPEC 6.4, 11).

A batch is identified by its name. Its input rows are saved once, when it starts;
each finished site adds one run. Resuming means: audit the sites with no run yet.
"""

import json
import sqlite3
from collections import Counter
from dataclasses import dataclass, field

from site_audit import __version__
from site_audit.db import utc_now
from site_audit.inputs import InputRow, InputStatus
from site_audit.models import RunStatus
from site_audit.store import get_or_create_site

# SPEC 6.4: --retry-failed re-queues these.
RETRY_STATUSES = (RunStatus.ERROR, RunStatus.PARTIAL, RunStatus.UNREACHABLE, RunStatus.BLOCKED)


class BatchConflict(Exception):
    """A batch with this name exists but was built from a different CSV."""


@dataclass
class BatchInfo:
    id: int
    name: str
    source_path: str | None
    source_sha256: str | None
    created_at: str


def find_batch(conn: sqlite3.Connection, name: str) -> BatchInfo | None:
    row = conn.execute(
        "SELECT id, name, source_path, source_sha256, created_at FROM batches WHERE name = ?",
        (name,),
    ).fetchone()
    return BatchInfo(**dict(row)) if row else None


def start_batch(
    conn: sqlite3.Connection,
    name: str,
    source_path: str,
    sha256: str,
    rows: list[InputRow],
    fresh: bool = False,
) -> BatchInfo:
    """Create the batch and save every input row, or reuse a matching existing batch.

    A batch of the same name from a different CSV is refused unless `fresh`, which
    keeps the old one under a timestamped name: history is never deleted.
    """
    existing = find_batch(conn, name)
    if existing and (fresh or existing.source_sha256 != sha256):
        if not fresh:
            raise BatchConflict(
                f"Batch {name!r} was built from a different file. Use --fresh to start over "
                "(the old batch is kept under a new name) or --name to pick another name."
            )
        archived = f"{name}-{existing.created_at.replace(':', '').replace('+0000', 'Z')}"
        with conn:
            conn.execute("UPDATE batches SET name = ? WHERE id = ?", (archived, existing.id))
        existing = None
    if existing:
        return existing
    with conn:
        cur = conn.execute(
            "INSERT INTO batches (name, source_path, source_sha256, tool_version, created_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (name, source_path, sha256, __version__, utc_now()),
        )
    batch_id = int(cur.lastrowid or 0)
    _save_rows(conn, batch_id, rows)
    info = find_batch(conn, name)
    assert info is not None
    return info


def _save_rows(conn: sqlite3.Connection, batch_id: int, rows: list[InputRow]) -> None:
    # Duplicate rows point at the same site as their first row, so they share its run.
    site_of: dict[str, int] = {}
    for row in rows:
        if row.input_status is InputStatus.AUDIT and row.site_key:
            site_of[row.site_key] = get_or_create_site(conn, row.site_key)
    with conn:
        conn.executemany(
            "INSERT INTO batch_rows (batch_id, row_number, row_key, name, url_raw, url_norm,"
            " site_id, input_status, input_note, extra_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    batch_id,
                    r.row_number,
                    r.row_key,
                    r.name,
                    r.url_raw,
                    r.url_norm,
                    site_of.get(r.site_key or ""),
                    r.input_status.value,
                    r.input_note or None,
                    json.dumps(r.original, ensure_ascii=False),
                )
                for r in rows
            ],
        )


def finished_site_ids(conn: sqlite3.Connection, batch_id: int, retry_failed: bool) -> set[int]:
    """Sites that already have a run in this batch (minus retryable ones with --retry-failed)."""
    rows = conn.execute("SELECT site_id, status FROM audit_runs WHERE batch_id = ?", (batch_id,))
    retry = {s.value for s in RETRY_STATUSES} if retry_failed else set()
    return {row["site_id"] for row in rows if row["status"] not in retry}


def reclassify_site(conn: sqlite3.Connection, batch_id: int, site_id: int, note: str) -> None:
    """SPEC 4.3: a site that redirects into a directory host is not a business website."""
    with conn:
        conn.execute(
            "UPDATE batch_rows SET input_status = ?, input_note = ? WHERE batch_id = ?"
            " AND site_id = ?",
            (InputStatus.NOT_A_WEBSITE.value, note, batch_id, site_id),
        )


def finish_batch(conn: sqlite3.Connection, batch_id: int) -> None:
    with conn:
        conn.execute("UPDATE batches SET finished_at = ? WHERE id = ?", (utc_now(), batch_id))


@dataclass
class BatchStatus:
    name: str
    created_at: str
    finished_at: str | None
    rows: Counter[str] = field(default_factory=Counter)  # input rows by input_status
    runs: Counter[str] = field(default_factory=Counter)  # saved runs by run status
    remaining: int = 0  # sites to audit that have no run yet


def batch_statuses(conn: sqlite3.Connection, name: str | None = None) -> list[BatchStatus]:
    """Counts for one batch, or for every batch when name is None (newest first)."""
    query = "SELECT id, name, created_at, finished_at FROM batches"
    batches = conn.execute(
        query + (" WHERE name = ?" if name else " ORDER BY id DESC"), (name,) if name else ()
    ).fetchall()
    result = []
    for b in batches:
        status = BatchStatus(b["name"], b["created_at"], b["finished_at"])
        for row in conn.execute(
            "SELECT input_status, COUNT(*) AS n FROM batch_rows"
            " WHERE batch_id = ? GROUP BY input_status",
            (b["id"],),
        ):
            status.rows[row["input_status"]] = row["n"]
        for row in conn.execute(
            "SELECT status, COUNT(*) AS n FROM audit_runs WHERE batch_id = ? GROUP BY status",
            (b["id"],),
        ):
            status.runs[row["status"]] = row["n"]
        status.remaining = conn.execute(
            "SELECT COUNT(DISTINCT br.site_id) FROM batch_rows br WHERE br.batch_id = ?"
            " AND br.input_status = 'audit' AND NOT EXISTS (SELECT 1 FROM audit_runs r"
            " WHERE r.batch_id = br.batch_id AND r.site_id = br.site_id)",
            (b["id"],),
        ).fetchone()[0]
        result.append(status)
    return result
