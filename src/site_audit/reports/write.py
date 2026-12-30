"""Write report files to output/<batch>/ (SPEC 12). Everything comes from SQLite."""

import hashlib
import sqlite3
from pathlib import Path

from site_audit.config import Config
from site_audit.inputs import InputError, read_csv
from site_audit.reports.batch_files import load_batch_rows, write_audited_csv, write_audits_csv
from site_audit.reports.batch_summary import write_summary_csv, write_summary_md
from site_audit.reports.html import render_html
from site_audit.reports.load import RunView, load_run
from site_audit.reports.summary_text import render_summary


def write_site_reports(view: RunView, config: Config, out_root: Path) -> list[Path]:
    """One site's reports in out_root/<batch>/reports/: the deliverable <slug>.html,
    the owner's <slug>.internal.html, and the email block <slug>.summary.txt."""
    folder = out_root / view.batch / "reports"
    folder.mkdir(parents=True, exist_ok=True)
    html_path = folder / f"{view.slug}.html"
    internal_path = folder / f"{view.slug}.internal.html"
    text_path = folder / f"{view.slug}.summary.txt"
    html_path.write_text(render_html(view, config), encoding="utf-8")
    internal_path.write_text(render_html(view, config, internal=True), encoding="utf-8")
    text_path.write_text(render_summary(view, config), encoding="utf-8")
    return [html_path, internal_path, text_path]


def write_run_reports(
    conn: sqlite3.Connection, run_id: int, config: Config, out_root: Path
) -> list[Path]:
    return write_site_reports(load_run(conn, run_id), config, out_root)


def write_batch_outputs(
    conn: sqlite3.Connection,
    batch: str,
    config: Config,
    out_root: Path,
    source_csv: Path | None = None,
) -> list[Path]:
    """Every file for a batch: per-site reports, audits.csv, batch summaries, and (with
    source_csv) <input-stem>.audited.csv. The input CSV is only ever read."""
    rows = load_batch_rows(conn, batch)
    if not rows:
        raise InputError(f"No input rows found for batch {batch!r}.")
    folder = out_root / batch
    folder.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    seen: set[int] = set()
    for row in rows:
        if row.view is not None and row.view.run_id not in seen:
            seen.add(row.view.run_id)
            written += write_site_reports(row.view, config, out_root)
    audits = folder / "audits.csv"
    write_audits_csv(rows, config, audits)
    summary_md, summary_csv = folder / "batch-summary.md", folder / "batch-summary.csv"
    source = conn.execute("SELECT source_path FROM batches WHERE name = ?", (batch,)).fetchone()
    write_summary_md(rows, config, batch, (source and source[0]) or "single audits", summary_md)
    write_summary_csv(rows, config, summary_csv)
    written += [audits, summary_md, summary_csv]
    if source_csv is not None:
        written.append(_write_with_input(conn, batch, rows, config, source_csv, folder))
    return written


def _write_with_input(
    conn: sqlite3.Connection, batch: str, rows: list, config: Config, source_csv: Path, folder: Path
) -> Path:
    data = source_csv.read_bytes()
    expected = conn.execute("SELECT source_sha256 FROM batches WHERE name = ?", (batch,)).fetchone()
    if expected and expected[0] and hashlib.sha256(data).hexdigest() != expected[0]:
        raise InputError(f"{source_csv} has changed since batch {batch!r} ran; pass the original.")
    header, originals = read_csv(data)
    path = folder / f"{source_csv.stem}.audited.csv"
    write_audited_csv(rows, config, header, originals, path)
    return path
