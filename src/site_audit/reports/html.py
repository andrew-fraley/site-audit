"""Render the one-page printable report (SPEC 12.4). All logic is here; the template only loops."""

from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape

from site_audit.checks import all_checks
from site_audit.config import Config
from site_audit.models import CheckResult, Confidence, Status
from site_audit.reports.load import RunView
from site_audit.reports.select import strengths, top_findings
from site_audit.reports.summary_text import UNREAD_REASONS

TOP_LIMIT = 5
STRENGTH_LIMIT = 5
# Contact checks the owner confirms by eye before using: they are strong
# sales angles but too often fooled by pop-ups, iframes and bot walls to be emailed.
WORTH_CHECKING = (
    "contact.phone_visible",
    "contact.click_to_call",
    "contact.form",
    "contact.contact_page",
    "contact.nap_phone_match",
)
# A mismatch is worth a look; "could not compare" (no listing phone, page unread) is not.
_ONLY_PROBLEMS = {"contact.nap_phone_match"}
CATEGORY_NAMES = {
    "reach": "Reachability",
    "security": "Security (HTTPS)",
    "mobile": "Mobile and speed",
    "seo": "Search basics",
    "contact": "Contact options",
    "freshness": "Freshness",
    "tech": "Technology",
}
_RESULT_WORDS = {
    Status.PASS: "OK",
    Status.WARN: "Could be improved",
    Status.FAIL: "Issue found",
    Status.NA: "Not applicable",
    Status.UNKNOWN: "Not verified",
}
# Passing checks whose number is worth showing next to "OK".
_SHOW_VALUE = {"mobile.psi_score", "tech.psi_accessibility"}
_ENV = Environment(
    loader=FileSystemLoader(Path(__file__).parent / "templates"),
    autoescape=select_autoescape(["html", "j2"]),
    trim_blocks=True,
    lstrip_blocks=True,
)


def render_html(view: RunView, config: Config, internal: bool = False) -> str:
    """The deliverable a prospect may see, or (internal) the owner's copy with everything."""
    return _ENV.get_template("report.html.j2").render(**report_context(view, config, internal))


def report_context(view: RunView, config: Config, internal: bool = False) -> dict[str, Any]:
    points = config.scoring.severity_points
    titles = {check.id: check.title for check in all_checks()}
    # The report leads with exactly what the email may say (Tier A), nothing weaker.
    top = top_findings(
        view.results, points, config.summary.min_confidence, TOP_LIMIT, summary_only=True
    )
    return {
        "name": view.name or view.site_key,
        "site": view.site_key,
        "checked_on": view.checked_on,
        "score": _score_text(view),
        "provisional": view.score is not None and view.provisional,
        "coverage": None if view.coverage is None else f"{view.coverage:.0%}",
        "unread_reason": UNREAD_REASONS.get(view.status),
        "status": view.status.value,
        "top": [
            {
                "finding": r.finding,
                "why": r.summary_line if r.summary_line != r.finding else None,
                "verify": r.verify,
            }
            for r in top
        ],
        "internal": internal,
        "screenshot": _screenshot(view.results),
        "screenshot_date": _screenshot_date(view.results),
        # The owner's to-do list and the full check table stay out of the deliverable: to an
        # owner they read as noise and invite questions on a first contact.
        "worth_checking": _worth_checking(view.results) if internal else [],
        "strengths": [r.finding for r in strengths(view.results, points, STRENGTH_LIMIT)],
        "categories": _categories(view.results, titles) if internal else [],
        "report": config.report,
    }


def _screenshot(results: list[CheckResult]) -> str | None:
    for r in results:
        if r.check_id == "mobile.psi_score":
            shot = r.evidence.get("screenshot")
            return shot if isinstance(shot, str) and shot.startswith("data:image/") else None
    return None


def _screenshot_date(results: list[CheckResult]) -> str | None:
    """The PSI date stored with the screenshot; None for runs saved before it was stored."""
    for r in results:
        if r.check_id == "mobile.psi_score":
            date = r.evidence.get("screenshot_date")
            return date if isinstance(date, str) else None
    return None


def _worth_checking(results: list[CheckResult]) -> list[dict[str, str | None]]:
    """Contact items that failed or could not be checked, in WORTH_CHECKING order."""
    by_id = {r.check_id: r for r in results}
    items = []
    for check_id in WORTH_CHECKING:
        r = by_id.get(check_id)
        wanted = (Status.FAIL, Status.WARN)
        if check_id not in _ONLY_PROBLEMS:
            wanted += (Status.UNKNOWN,)
        if r is not None and r.status in wanted:
            items.append({"finding": r.finding, "verify": r.verify})
    return items


def _score_text(view: RunView) -> str:
    if view.score is None:
        return "not scored"
    return f"{view.score}* / 100" if view.provisional else f"{view.score} / 100"


def _categories(results: list[CheckResult], titles: dict[str, str]) -> list[dict[str, Any]]:
    groups: dict[str, list[dict[str, str]]] = {}
    for r in sorted(results, key=lambda r: r.check_id):
        groups.setdefault(r.category, []).append(
            {"title": titles.get(r.check_id, r.check_id), "result": _result_text(r)}
        )
    order = list(CATEGORY_NAMES)
    return [
        {"name": CATEGORY_NAMES.get(name, name.title()), "rows": rows}
        for name, rows in sorted(groups.items(), key=lambda kv: _position(order, kv[0]))
    ]


def _result_text(r: CheckResult) -> str:
    # Low-confidence problems are shown only as "Not verified" (SPEC 12.4).
    if r.status in (Status.FAIL, Status.WARN) and r.confidence is Confidence.LOW:
        return "Not verified"
    if r.status is Status.INFO:
        return r.value or "-"
    if r.status is Status.PASS and r.check_id in _SHOW_VALUE and r.value:
        return f"OK ({r.value})"
    return _RESULT_WORDS[r.status]


def _position(order: list[str], name: str) -> int:
    return order.index(name) if name in order else len(order)
