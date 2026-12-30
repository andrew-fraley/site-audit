"""SQLite connection, schema, and numbered migrations (SPEC 11). Reads/writes: store.py.

Migrations are numbered SQL scripts (topic-miner style). The `schema_version`
table remembers the highest one applied, so `init_db` is safe to run any number
of times; later changes append a new number instead of editing old scripts.
connect() requires its path, so a test that forgets one fails loudly instead of
touching the real database.
"""

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

MIGRATIONS: dict[int, str] = {
    # Version 1: the full v1 schema from SPEC section 11.
    1: """
        CREATE TABLE batches (
            id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL,
            source_path TEXT, source_sha256 TEXT, tool_version TEXT, config_json TEXT,
            created_at TEXT NOT NULL, finished_at TEXT);

        CREATE TABLE sites (
            id INTEGER PRIMARY KEY, host TEXT UNIQUE NOT NULL, first_seen TEXT NOT NULL);

        CREATE TABLE batch_rows (
            id INTEGER PRIMARY KEY,
            batch_id INTEGER NOT NULL REFERENCES batches(id),
            row_number INTEGER NOT NULL, row_key TEXT NOT NULL,
            name TEXT, url_raw TEXT, url_norm TEXT,
            site_id INTEGER REFERENCES sites(id),
            input_status TEXT NOT NULL, input_note TEXT, extra_json TEXT,
            UNIQUE (batch_id, row_number));

        CREATE TABLE audit_runs (
            id INTEGER PRIMARY KEY,
            site_id INTEGER NOT NULL REFERENCES sites(id),
            batch_id INTEGER NOT NULL REFERENCES batches(id),
            started_at TEXT NOT NULL, finished_at TEXT,
            status TEXT NOT NULL,
            score REAL, coverage REAL, score_version INTEGER NOT NULL, tool_version TEXT NOT NULL,
            final_url TEXT, platform TEXT,
            needs_manual_review INTEGER NOT NULL DEFAULT 0, note TEXT,
            UNIQUE (batch_id, site_id));

        CREATE TABLE check_results (
            id INTEGER PRIMARY KEY,
            run_id INTEGER NOT NULL REFERENCES audit_runs(id) ON DELETE CASCADE,
            check_id TEXT NOT NULL, category TEXT NOT NULL,
            status TEXT NOT NULL, severity TEXT NOT NULL, confidence TEXT NOT NULL,
            value TEXT, finding TEXT NOT NULL, summary_line TEXT, verify_hint TEXT,
            evidence_json TEXT,
            points REAL NOT NULL, points_possible REAL NOT NULL,
            summary_eligible INTEGER NOT NULL,
            UNIQUE (run_id, check_id));

        CREATE TABLE fetch_log (
            id INTEGER PRIMARY KEY,
            run_id INTEGER REFERENCES audit_runs(id) ON DELETE CASCADE,
            url TEXT NOT NULL, via TEXT NOT NULL,
            status_code INTEGER, error TEXT, elapsed_ms INTEGER,
            from_cache INTEGER NOT NULL, fetched_at TEXT NOT NULL);

        CREATE VIEW latest_runs AS
            SELECT r.* FROM audit_runs r
            WHERE r.id = (SELECT MAX(id) FROM audit_runs
                          WHERE site_id = r.site_id AND status <> 'error');
    """,
}


def utc_now() -> str:
    """Current time as an ISO-8601 UTC string, the format every timestamp uses."""
    return datetime.now(UTC).isoformat(timespec="seconds")


def connect(path: Path) -> sqlite3.Connection:
    """Open the database, creating its folder if needed. Rows behave like dicts."""
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def current_version(conn: sqlite3.Connection) -> int:
    """Return the applied schema version, or 0 for a brand-new database."""
    conn.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL)")
    row = conn.execute("SELECT MAX(version) FROM schema_version").fetchone()
    return row[0] or 0


def init_db(conn: sqlite3.Connection) -> int:
    """Apply any migrations not yet applied and return the resulting schema version."""
    version = current_version(conn)
    for number in sorted(MIGRATIONS):
        if number <= version:
            continue
        # `with conn` wraps each migration in a transaction: all of it or none.
        with conn:
            conn.executescript(f"BEGIN; {MIGRATIONS[number]}")
            conn.execute("INSERT INTO schema_version (version) VALUES (?)", (number,))
        version = number
    return version
