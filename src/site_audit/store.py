"""Read and write audit results in SQLite (SPEC 11). The schema lives in db.py."""

import json
import sqlite3
from dataclasses import dataclass

from site_audit import __version__
from site_audit.db import utc_now
from site_audit.fetch.response import FetchLogEntry
from site_audit.models import CheckResult, Confidence, RunStatus, Severity, Status
from site_audit.scoring import SCORE_VERSION, Score, points


@dataclass
class RunRecord:
    """The run-level facts saved alongside a site's check results."""

    status: RunStatus
    started_at: str
    finished_at: str
    final_url: str | None = None
    platform: str | None = None
    needs_manual_review: bool = False
    note: str | None = None


def get_or_create_batch(conn: sqlite3.Connection, name: str, **fields: str | None) -> int:
    """Id of the batch with this name, creating it (with optional source fields) if new."""
    row = conn.execute("SELECT id FROM batches WHERE name = ?", (name,)).fetchone()
    if row:
        return row["id"]
    with conn:
        cur = conn.execute(
            "INSERT INTO batches (name, source_path, source_sha256, config_json, tool_version,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (
                name,
                fields.get("source_path"),
                fields.get("source_sha256"),
                fields.get("config_json"),
                __version__,
                utc_now(),
            ),
        )
    return int(cur.lastrowid or 0)


def get_or_create_site(conn: sqlite3.Connection, host: str) -> int:
    with conn:
        conn.execute(
            "INSERT OR IGNORE INTO sites (host, first_seen) VALUES (?, ?)", (host, utc_now())
        )
    return conn.execute("SELECT id FROM sites WHERE host = ?", (host,)).fetchone()["id"]


def save_run(
    conn: sqlite3.Connection,
    batch_id: int,
    site_id: int,
    run: RunRecord,
    results: list[CheckResult],
    score: Score,
    severity_points: dict[str, int],
    fetch_log: list[FetchLogEntry] | None = None,
) -> int:
    """Write one finished site audit, its results and its fetch log in one transaction.

    One transaction per site is what makes batches resumable (SPEC 6.4): a site is
    either fully saved or not saved at all.
    """
    with conn:
        # One run per site per batch (SPEC 11): re-auditing replaces the earlier run, and
        # ON DELETE CASCADE removes its results and fetch log with it.
        conn.execute(
            "DELETE FROM audit_runs WHERE batch_id = ? AND site_id = ?", (batch_id, site_id)
        )
        cur = conn.execute(
            "INSERT INTO audit_runs (site_id, batch_id, started_at, finished_at, status, score,"
            " coverage, score_version, tool_version, final_url, platform, needs_manual_review,"
            " note) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                site_id,
                batch_id,
                run.started_at,
                run.finished_at,
                run.status.value,
                score.score,
                score.coverage,
                SCORE_VERSION,
                __version__,
                run.final_url,
                run.platform,
                int(run.needs_manual_review),
                run.note,
            ),
        )
        run_id = int(cur.lastrowid or 0)
        conn.executemany(
            "INSERT INTO check_results (run_id, check_id, category, status, severity, confidence,"
            " value, finding, summary_line, verify_hint, evidence_json, points, points_possible,"
            " summary_eligible) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [_result_row(run_id, r, severity_points) for r in results],
        )
        conn.executemany(
            "INSERT INTO fetch_log (run_id, url, via, status_code, error, elapsed_ms, from_cache,"
            " fetched_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    run_id,
                    e.url,
                    e.via,
                    e.status_code,
                    e.error,
                    e.elapsed_ms,
                    int(e.from_cache),
                    e.fetched_at,
                )
                for e in fetch_log or []
            ],
        )
    return run_id


def load_results(conn: sqlite3.Connection, run_id: int) -> list[CheckResult]:
    """Read a run's check results back, ordered by check id."""
    rows = conn.execute(
        "SELECT * FROM check_results WHERE run_id = ? ORDER BY check_id", (run_id,)
    ).fetchall()
    return [
        CheckResult(
            check_id=row["check_id"],
            category=row["category"],
            status=Status(row["status"]),
            severity=Severity(row["severity"]),
            confidence=Confidence(row["confidence"]),
            summary_eligible=bool(row["summary_eligible"]),
            finding=row["finding"],
            value=row["value"],
            summary_line=row["summary_line"],
            verify=row["verify_hint"],
            evidence=json.loads(row["evidence_json"] or "{}"),
        )
        for row in rows
    ]


def _result_row(run_id: int, r: CheckResult, severity_points: dict[str, int]) -> tuple:
    earned, possible = points(r, severity_points)
    return (
        run_id,
        r.check_id,
        r.category,
        r.status.value,
        r.severity.value,
        r.confidence.value,
        r.value,
        r.finding,
        r.summary_line,
        r.verify,
        json.dumps(r.evidence, sort_keys=True, default=str),
        earned,
        possible,
        int(r.summary_eligible),
    )


def save_oneoff_row(
    conn: sqlite3.Connection,
    batch_id: int,
    site_id: int,
    site_key: str,
    name: str | None,
    url_raw: str,
    url_norm: str,
) -> None:
    """Record the input for a one-off audit, so reports can read the name from SQLite.

    One row per site in the batch: auditing the same site again updates it.
    """
    with conn:
        row = conn.execute(
            "SELECT id FROM batch_rows WHERE batch_id = ? AND site_id = ?", (batch_id, site_id)
        ).fetchone()
        if row:
            conn.execute(
                "UPDATE batch_rows SET name = ?, url_raw = ?, url_norm = ? WHERE id = ?",
                (name, url_raw, url_norm, row["id"]),
            )
            return
        next_number = conn.execute(
            "SELECT COALESCE(MAX(row_number), 0) + 1 FROM batch_rows WHERE batch_id = ?",
            (batch_id,),
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO batch_rows (batch_id, row_number, row_key, name, url_raw, url_norm,"
            " site_id, input_status) VALUES (?, ?, ?, ?, ?, ?, ?, 'audit')",
            (batch_id, next_number, site_key, name, url_raw, url_norm, site_id),
        )
