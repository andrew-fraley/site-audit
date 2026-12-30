"""Read one saved run back from SQLite for the reports (rule 3: reports never fetch)."""

import sqlite3
from dataclasses import dataclass
from datetime import datetime

from site_audit.models import CheckResult, RunStatus
from site_audit.scoring import PROVISIONAL_BELOW
from site_audit.store import load_results


@dataclass
class RunView:
    run_id: int
    batch: str
    site_key: str
    name: str | None
    checked_at: datetime
    status: RunStatus
    score: int | None
    coverage: float | None
    score_version: int
    tool_version: str
    needs_manual_review: bool
    note: str | None
    results: list[CheckResult]

    @property
    def provisional(self) -> bool:
        return self.coverage is None or self.coverage < PROVISIONAL_BELOW

    @property
    def checked_on(self) -> str:
        return self.checked_at.strftime("%b %d, %Y").replace(" 0", " ")

    @property
    def slug(self) -> str:
        return self.site_key.replace(".", "-")  # SPEC 12: dots become dashes


def load_run(conn: sqlite3.Connection, run_id: int) -> RunView:
    row = conn.execute(
        "SELECT r.*, s.host, b.name AS batch_name,"
        " (SELECT name FROM batch_rows WHERE batch_id = r.batch_id AND site_id = r.site_id"
        "  AND name IS NOT NULL ORDER BY row_number LIMIT 1) AS business_name"
        " FROM audit_runs r JOIN sites s ON s.id = r.site_id JOIN batches b ON b.id = r.batch_id"
        " WHERE r.id = ?",
        (run_id,),
    ).fetchone()
    if row is None:
        raise KeyError(f"No audit run with id {run_id}")
    return RunView(
        run_id=run_id,
        batch=row["batch_name"],
        site_key=row["host"],
        name=row["business_name"],
        checked_at=datetime.fromisoformat(row["started_at"]),
        status=RunStatus(row["status"]),
        score=None if row["score"] is None else int(row["score"]),
        coverage=row["coverage"],
        score_version=row["score_version"],
        tool_version=row["tool_version"],
        needs_manual_review=bool(row["needs_manual_review"]),
        note=row["note"],
        results=load_results(conn, run_id),
    )
