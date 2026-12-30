"""Batch outputs from SQLite (SPEC 12.1, 12.2): audits.csv, <stem>.audited.csv, batch-summary.

Every file is rebuilt from the database, so `export` produces the same files a
batch run does, with no network.
"""

import csv
import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from site_audit.config import Config
from site_audit.models import CheckResult, Status
from site_audit.reports.load import RunView, load_run
from site_audit.reports.select import top_findings
from site_audit.reports.summary_text import render_summary
from site_audit.urls import InvalidUrl, normalize_url

SA_COLUMNS = [
    "sa_status",
    "sa_score",
    "sa_coverage",
    "sa_provisional",
    "sa_critical_count",
    "sa_major_count",
    "sa_top_findings",
    "sa_summary_text",
    "sa_report_path",
    "sa_platform",
    "sa_psi_mobile",
    "sa_https_ok",
    "sa_viewport",
    "sa_phone_visible",
    "sa_click_to_call",
    "sa_contact_form",
    "sa_copyright_year",
    "sa_needs_manual_review",
    "sa_audited_at",
    "sa_tool_version",
    "sa_score_version",
]
AUDITS_COLUMNS = ["row_key", "name", "url_raw", "site_key", "input_status", *SA_COLUMNS]
# Yes/no columns: which check answers each one.
_YES_NO = {
    "sa_https_ok": "security.https_works",
    "sa_viewport": "mobile.viewport",
    "sa_phone_visible": "contact.phone_visible",
    "sa_click_to_call": "contact.click_to_call",
    "sa_contact_form": "contact.form",
}
_VALUE_OF = {"sa_psi_mobile": "mobile.psi_score", "sa_copyright_year": "freshness.copyright_year"}


@dataclass
class BatchRow:
    row_number: int
    row_key: str
    name: str | None
    url_raw: str
    site_key: str
    input_status: str
    input_note: str
    original: dict[str, str]
    view: RunView | None  # the site's run in this batch (shared by duplicate rows)


def load_batch_rows(conn: sqlite3.Connection, batch: str) -> list[BatchRow]:
    rows = conn.execute(
        "SELECT br.*, s.host, (SELECT r.id FROM audit_runs r WHERE r.batch_id = br.batch_id"
        " AND r.site_id = br.site_id) AS run_id FROM batch_rows br"
        " JOIN batches b ON b.id = br.batch_id LEFT JOIN sites s ON s.id = br.site_id"
        " WHERE b.name = ? ORDER BY br.row_number",
        (batch,),
    ).fetchall()
    views: dict[int, RunView] = {}
    result = []
    for row in rows:
        run_id = row["run_id"]
        if run_id is not None and run_id not in views:
            views[run_id] = load_run(conn, run_id)
        result.append(
            BatchRow(
                row_number=row["row_number"],
                row_key=row["row_key"],
                name=row["name"],
                url_raw=row["url_raw"] or "",
                site_key=row["host"] or _site_key(row["url_norm"]),
                input_status=row["input_status"],
                input_note=row["input_note"] or "",
                original=json.loads(row["extra_json"] or "{}"),
                view=views.get(run_id) if row["input_status"] in ("audit", "duplicate") else None,
            )
        )
    return result


def sa_values(view: RunView | None, config: Config) -> dict[str, str]:
    """The sa_ columns for one row; blank for rows that were not audited (SPEC 12.1)."""
    if view is None:
        return dict.fromkeys(SA_COLUMNS, "")
    by_id = {r.check_id: r for r in view.results}
    reportable = top_findings(
        view.results,
        config.scoring.severity_points,
        config.summary.min_confidence,
        limit=len(view.results),
    )
    email = top_findings(
        view.results,
        config.scoring.severity_points,
        config.summary.min_confidence,
        3,
        summary_only=True,
    )
    values = {
        "sa_status": view.status.value,
        "sa_score": "" if view.score is None else str(view.score),
        "sa_coverage": "" if view.coverage is None else f"{view.coverage:.2f}",
        "sa_provisional": _yes_no(view.score is not None and view.provisional),
        "sa_critical_count": str(sum(r.severity.value == "critical" for r in reportable)),
        "sa_major_count": str(sum(r.severity.value == "major" for r in reportable)),
        "sa_top_findings": " | ".join(r.summary_line or r.finding for r in email),
        "sa_summary_text": render_summary(view, config).strip().replace("\n", "\\n"),
        "sa_report_path": f"reports/{view.slug}.html",
        "sa_platform": _value(by_id, "tech.platform"),
        "sa_needs_manual_review": _yes_no(view.needs_manual_review),
        "sa_audited_at": view.checked_at.isoformat(timespec="seconds"),
        "sa_tool_version": view.tool_version,
        "sa_score_version": str(view.score_version),
    }
    for column, check_id in _YES_NO.items():
        result = by_id.get(check_id)
        known = result is not None and result.status in (Status.PASS, Status.WARN, Status.FAIL)
        values[column] = _yes_no(result.status is Status.PASS) if known and result else ""
    for column, check_id in _VALUE_OF.items():
        values[column] = _value(by_id, check_id)
    return {column: values[column] for column in SA_COLUMNS}


def write_audits_csv(rows: list[BatchRow], config: Config, path: Path) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=AUDITS_COLUMNS)
        writer.writeheader()
        for row in rows:
            writer.writerow(
                {
                    "row_key": row.row_key,
                    "name": row.name or "",
                    "url_raw": row.url_raw,
                    "site_key": row.site_key,
                    "input_status": row.input_status,
                    **sa_values(row.view, config),
                }
            )


def write_audited_csv(
    rows: list[BatchRow],
    config: Config,
    header: list[str],
    originals: list[dict[str, str]],
    path: Path,
) -> None:
    """Every original column and value, unchanged and in order, then the sa_ columns."""
    by_number = {row.row_number: row for row in rows}
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow([*header, *SA_COLUMNS])
        for n, original in enumerate(originals, start=1):
            sa = sa_values(by_number[n].view if n in by_number else None, config)
            writer.writerow([*(original.get(c, "") for c in header), *sa.values()])


def _value(by_id: dict[str, CheckResult], check_id: str) -> str:
    """A check's value, or blank when the check is missing or could not tell."""
    result = by_id.get(check_id)
    if result is None or result.status is Status.UNKNOWN:
        return ""
    return result.value or ""


def _yes_no(flag: bool) -> str:
    return "yes" if flag else "no"


def _site_key(url_norm: str | None) -> str:
    try:
        return normalize_url(url_norm).site_key if url_norm else ""
    except InvalidUrl:
        return ""
