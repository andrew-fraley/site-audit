"""batch-summary.md and batch-summary.csv (SPEC 12.2): who to contact first, and what's left."""

import csv
from pathlib import Path

from site_audit.config import Config
from site_audit.models import RunStatus
from site_audit.reports.batch_files import BatchRow
from site_audit.reports.load import RunView
from site_audit.reports.select import top_findings

SUMMARY_COLUMNS = [
    "rank",
    "name",
    "site",
    "score",
    "provisional",
    "status",
    "top_findings",
    "report",
]
_REVIEW_REASONS = {
    RunStatus.BLOCKED: "automated requests were blocked or not answered (Google could still "
    "load it, or could not be asked)",
    RunStatus.ROBOTS_DISALLOWED: "robots.txt asks automated tools not to read the site",
    RunStatus.NEEDS_RENDER: "the homepage is built by JavaScript; absence checks were not judged",
    RunStatus.UNREACHABLE: "no answer (also from Google's PageSpeed test), or an error page"
    " on every address",
    RunStatus.PARTIAL: "PageSpeed Insights failed; its checks are unknown",
    RunStatus.ERROR: "the audit stopped with an error",
}
_NOT_AUDITED = ("not_a_website", "skipped_not_target", "invalid_url", "duplicate")


def ranked(rows: list[BatchRow]) -> list[BatchRow]:
    """Scored sites, worst first; provisional scores after all clean ones (SPEC 10, 12.2)."""
    scored = [r for r in rows if r.input_status == "audit" and r.view and r.view.score is not None]
    return sorted(scored, key=lambda r: (_view(r).provisional, _view(r).score, r.name or ""))


def write_summary_md(
    rows: list[BatchRow], config: Config, batch: str, source: str, path: Path
) -> None:
    lines = [
        f"# Batch summary: {batch}",
        "",
        f"Source: `{source}` · {len(rows)} input rows. Scores marked * are provisional "
        "(too few checks could be judged) and are listed last.",
        "",
        "## 1. Ranked audits (worst score first)",
        "",
        "| Rank | Name | Site | Score | Status | Top findings | Report |",
        "|---:|---|---|---:|---|---|---|",
    ]
    for rank, row in enumerate(ranked(rows), start=1):
        view = _view(row)
        lines.append(
            f"| {rank} | {_cell(row.name or '')} | {row.site_key} | {_score(view)} | "
            f"{view.status.value} | {_cell(_findings(view, config))} | "
            f"[report](reports/{view.slug}.internal.html) |"
        )

    review = [
        r for r in rows if r.input_status == "audit" and r.view and r.view.needs_manual_review
    ]
    lines += ["", f"## 2. Needs manual review ({len(review)})", ""]
    lines += [
        f"- {r.name or r.site_key} ({r.site_key}): {_view(r).status.value}. "
        f"{_REVIEW_REASONS.get(_view(r).status, '')}"
        for r in review
    ] or ["- None."]

    no_site = [r for r in rows if r.input_status == "no_website"]
    lines += ["", f"## 3. No website ({len(no_site)})", ""]
    lines += [f"- {r.name or r.row_key}" for r in no_site] or ["- None."]

    skipped = [r for r in rows if r.input_status in _NOT_AUDITED]
    lines += ["", f"## 4. Not audited ({len(skipped)})", ""]
    lines += [
        f"- Row {r.row_number}, {r.name or r.row_key} ({r.url_raw.strip() or 'no URL'}): "
        f"{r.input_status}{'; ' + r.input_note if r.input_note else ''}"
        for r in skipped
    ] or ["- None."]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_summary_csv(rows: list[BatchRow], config: Config, path: Path) -> None:
    """Section 1 of the Markdown summary, for sorting in a spreadsheet."""
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=SUMMARY_COLUMNS)
        writer.writeheader()
        for rank, row in enumerate(ranked(rows), start=1):
            view = _view(row)
            writer.writerow(
                {
                    "rank": rank,
                    "name": row.name or "",
                    "site": row.site_key,
                    "score": view.score,
                    "provisional": "yes" if view.provisional else "no",
                    "status": view.status.value,
                    "top_findings": _findings(view, config),
                    "report": f"reports/{view.slug}.html",
                }
            )


def _findings(view: RunView, config: Config) -> str:
    top = top_findings(
        view.results, config.scoring.severity_points, config.summary.min_confidence, 3
    )
    return "; ".join(r.summary_line or r.finding for r in top)


def _score(view: RunView) -> str:
    return f"{view.score}*" if view.provisional else str(view.score)


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def _view(row: BatchRow) -> RunView:
    assert row.view is not None
    return row.view
