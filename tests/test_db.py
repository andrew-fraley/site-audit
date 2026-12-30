"""Schema creation, migrations, and a CheckResult round trip (SPEC 11)."""

import sqlite3
from pathlib import Path

from site_audit import __version__
from site_audit.db import MIGRATIONS, connect, init_db
from site_audit.fetch.response import FetchLogEntry
from site_audit.models import CheckResult, Confidence, RunStatus, Severity, Status
from site_audit.scoring import SCORE_VERSION, score_run
from site_audit.store import (
    RunRecord,
    get_or_create_batch,
    get_or_create_site,
    load_results,
    save_run,
)

POINTS = {"critical": 10, "major": 6, "minor": 3, "info": 0}


def names(conn: sqlite3.Connection, kind: str) -> set[str]:
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type = ?", (kind,)).fetchall()
    return {row["name"] for row in rows}


def test_init_db_creates_schema_and_is_repeatable(tmp_path: Path) -> None:
    conn = connect(tmp_path / "sub" / "t.db")  # folder created on demand
    assert init_db(conn) == max(MIGRATIONS)
    assert {
        "batches",
        "sites",
        "batch_rows",
        "audit_runs",
        "check_results",
        "fetch_log",
        "schema_version",
    } <= names(conn, "table")
    assert "latest_runs" in names(conn, "view")
    # Re-opening and re-running applies nothing and records no duplicate versions.
    conn.close()
    conn = connect(tmp_path / "sub" / "t.db")
    assert init_db(conn) == max(MIGRATIONS)
    assert conn.execute("SELECT COUNT(*) FROM schema_version").fetchone()[0] == len(MIGRATIONS)


def test_check_result_round_trip(tmp_path: Path) -> None:
    conn = connect(tmp_path / "t.db")
    init_db(conn)
    original = CheckResult(
        check_id="seo.title",
        category="seo",
        status=Status.WARN,
        severity=Severity.MAJOR,
        confidence=Confidence.MEDIUM,
        summary_eligible=True,
        finding="The homepage title is 80 characters.",
        value="A long title",
        summary_line="The homepage title is 80 characters long.",
        verify="View the source.",
        evidence={"length": 80, "nested": {"a": [1, 2]}},
    )
    score = score_run([original], RunStatus.COMPLETE, POINTS)
    run = RunRecord(
        RunStatus.COMPLETE,
        "2026-11-18T12:00:00+00:00",
        "2026-11-18T12:01:00+00:00",
        final_url="https://example-accounting.com/",
    )
    batch_id = get_or_create_batch(conn, "oneoff")
    site_id = get_or_create_site(conn, "example-accounting.com")
    run_id = save_run(conn, batch_id, site_id, run, [original], score, POINTS)

    assert load_results(conn, run_id) == [original]
    row = conn.execute("SELECT * FROM audit_runs WHERE id = ?", (run_id,)).fetchone()
    assert (row["score"], row["score_version"], row["tool_version"]) == (
        50,
        SCORE_VERSION,
        __version__,
    )
    points = conn.execute("SELECT points, points_possible FROM check_results").fetchone()
    assert tuple(points) == (3.0, 6.0)


def test_get_or_create_is_idempotent(tmp_path: Path) -> None:
    conn = connect(tmp_path / "t.db")
    init_db(conn)
    assert get_or_create_batch(conn, "b1") == get_or_create_batch(conn, "b1")
    assert get_or_create_site(conn, "a.com") == get_or_create_site(conn, "a.com")
    assert get_or_create_site(conn, "b.com") != get_or_create_site(conn, "a.com")


def test_save_run_writes_fetch_log_in_the_same_transaction(tmp_path: Path) -> None:
    conn = connect(tmp_path / "t.db")
    init_db(conn)
    run = RunRecord(RunStatus.COMPLETE, "2026-11-18T12:00:00+00:00", "2026-11-18T12:01:00+00:00")
    log = [
        FetchLogEntry("https://a.com/robots.txt", 404, None, 120, False, "2026-11-18T12:00:01"),
        FetchLogEntry("https://a.com/", None, "timeout", 20000, False, "2026-11-18T12:00:03"),
    ]
    score = score_run([], RunStatus.COMPLETE, POINTS)
    run_id = save_run(
        conn,
        get_or_create_batch(conn, "b"),
        get_or_create_site(conn, "a.com"),
        run,
        [],
        score,
        POINTS,
        fetch_log=log,
    )
    rows = conn.execute(
        "SELECT url, via, status_code, error, from_cache FROM fetch_log"
        " WHERE run_id = ? ORDER BY id",
        (run_id,),
    ).fetchall()
    assert [tuple(r) for r in rows] == [
        ("https://a.com/robots.txt", "http", 404, None, 0),
        ("https://a.com/", "http", None, "timeout", 0),
    ]


def test_re_audit_in_same_batch_replaces_the_run(tmp_path: Path) -> None:
    conn = connect(tmp_path / "t.db")
    init_db(conn)
    batch, site = get_or_create_batch(conn, "oneoff"), get_or_create_site(conn, "a.com")
    run = RunRecord(RunStatus.COMPLETE, "2026-11-18T12:00:00+00:00", "2026-11-18T12:01:00+00:00")
    score = score_run([], RunStatus.COMPLETE, POINTS)
    save_run(conn, batch, site, run, [], score, POINTS)
    later = RunRecord(RunStatus.BLOCKED, "2026-11-19T12:00:00+00:00", "2026-11-19T12:01:00+00:00")
    save_run(conn, batch, site, later, [], score, POINTS)
    rows = conn.execute("SELECT status, started_at FROM audit_runs").fetchall()
    assert [tuple(r) for r in rows] == [("blocked", "2026-11-19T12:00:00+00:00")]
