"""Reports: golden files, selection rules, the summary block, and self-containment."""

import os
import re
from html import unescape
from pathlib import Path

import pytest
from conftest import FIXED_NOW
from report_fixture import CONFIG, NAME, build_db, example_snapshot
from snap_helpers import healthy

from site_audit.api import export_batch
from site_audit.models import CheckResult, Confidence, RunStatus, Severity, Status
from site_audit.reports.html import _screenshot, _screenshot_date, _worth_checking, render_html
from site_audit.reports.load import load_run
from site_audit.reports.select import strengths, top_findings
from site_audit.reports.summary_text import NOTHING_STOOD_OUT, UNREAD_REASONS, render_summary
from site_audit.reports.write import write_run_reports

GOLDEN = Path(__file__).parent / "golden"
EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
POINTS = CONFIG.scoring.severity_points


def check_golden(name: str, actual: str) -> None:
    """Compare with tests/golden/<name>; UPDATE_GOLDEN=1 rewrites the file instead."""
    path = GOLDEN / name
    if os.environ.get("UPDATE_GOLDEN"):
        path.parent.mkdir(exist_ok=True)
        path.write_text(actual, encoding="utf-8")
    assert actual == path.read_text(encoding="utf-8"), f"{name} changed; rerun with UPDATE_GOLDEN=1"


def test_golden_html_and_summary(tmp_path: Path) -> None:
    conn, run_id = build_db(tmp_path / "t.db")
    view = load_run(conn, run_id)
    check_golden("example-accounting-com.html", render_html(view, CONFIG))
    check_golden("example-accounting-com.internal.html", render_html(view, CONFIG, internal=True))
    check_golden("example-accounting-com.summary.txt", render_summary(view, CONFIG))


EXAMPLE_FILES = (
    "example-accounting-com.html",
    "example-accounting-com.internal.html",
    "example-accounting-com.summary.txt",
)


def test_examples_folder_matches_golden() -> None:
    for name in EXAMPLE_FILES:
        assert (EXAMPLES / name).read_text() == (GOLDEN / name).read_text(), name


def test_readme_example_matches_the_tool() -> None:
    # The README shows the example summary; it must be what the tool really writes.
    readme = (EXAMPLES.parent / "README.md").read_text()
    summary = (GOLDEN / "example-accounting-com.summary.txt").read_text().strip()
    assert f"```\n{summary}\n```" in readme


def test_summary_block_shape(tmp_path: Path) -> None:
    conn, run_id = build_db(tmp_path / "t.db")
    lines = render_summary(load_run(conn, run_id), CONFIG).strip().splitlines()
    assert 3 <= len(lines) <= 5
    assert (
        lines[0]
        == f"Quick website snapshot for {NAME} (example-accounting.com), checked Nov 18, 2026:"
    )
    assert any("49/100" in line and "vary" in line for line in lines)  # PSI line, with the note
    assert lines[-1].startswith("Working well: ")


def test_nothing_stood_out_block(tmp_path: Path) -> None:
    conn, run_id = build_db(tmp_path / "t.db", healthy("full_seo.html"), name=None)
    text = render_summary(load_run(conn, run_id), CONFIG)
    assert NOTHING_STOOD_OUT in text
    assert text.startswith("Quick website snapshot for example-accounting.com, checked")


@pytest.mark.parametrize(
    "status", [RunStatus.BLOCKED, RunStatus.ROBOTS_DISALLOWED, RunStatus.NEEDS_RENDER]
)
def test_unread_sites_say_so_instead_of_nothing_stood_out(tmp_path: Path, status) -> None:
    conn, run_id = build_db(tmp_path / "t.db", healthy(homepage=None, run_status=status))
    text = render_summary(load_run(conn, run_id), CONFIG)
    reason = UNREAD_REASONS[status]
    assert text.endswith(f": {reason}, so there is nothing to report from it.\n")
    assert NOTHING_STOOD_OUT not in text and text.count("automated check") <= 1
    page = unescape(render_html(load_run(conn, run_id), CONFIG))
    assert f"{reason[:1].upper()}{reason[1:]}. The results below" in page


@pytest.mark.parametrize("internal", [False, True])
def test_html_is_self_contained(tmp_path: Path, internal: bool) -> None:
    conn, run_id = build_db(tmp_path / "t.db")
    html = render_html(load_run(conn, run_id), CONFIG, internal=internal)
    assert "<script" not in html.lower()
    assert not re.search(r'(src|href)="https?://', html)  # no external requests
    assert "@page" in html and "break-inside: avoid" in html


def test_deliverable_leaves_out_the_owner_list_and_the_check_table(tmp_path: Path) -> None:
    conn, run_id = build_db(tmp_path / "t.db")
    view = load_run(conn, run_id)
    deliverable = render_html(view, CONFIG)
    internal = render_html(view, CONFIG, internal=True)
    for section in ("Worth checking", "All checks", "Not verified", "[Internal]"):
        assert section not in deliverable, section
    assert "All checks" in internal and "[Internal]" in internal

    def key(html: str) -> str:
        return html.split("<h2>Key findings</h2>")[1].split("<h2")[0].strip()

    assert key(deliverable) == key(internal)


def test_unknown_and_low_confidence_only_in_details(tmp_path: Path) -> None:
    conn, run_id = build_db(tmp_path / "t.db")
    view = load_run(conn, run_id)
    html = render_html(view, CONFIG, internal=True)
    top = html.split("<h2>Key findings</h2>")[1].split("<h2")[0]
    for r in view.results:
        if r.status is Status.UNKNOWN or r.confidence is not Confidence.HIGH:
            assert r.finding not in top, r.check_id
    assert "Not verified" in html.split("All checks")[1]


def contact(check_id: str, status: Status) -> CheckResult:
    return CheckResult(
        check_id,
        "contact",
        status,
        Severity.MAJOR,
        Confidence.MEDIUM,
        False,
        finding=f"{check_id} {status} finding",
        verify=f"look at {check_id}",
    )


def test_worth_checking_lists_contact_problems_and_unknowns_only() -> None:
    results = [
        contact("contact.phone_visible", Status.PASS),
        contact("contact.click_to_call", Status.FAIL),
        contact("contact.form", Status.UNKNOWN),
        contact("contact.contact_page", Status.NA),
        contact("contact.nap_phone_match", Status.UNKNOWN),  # "could not compare": skipped
        contact("contact.email_visible", Status.FAIL),  # not on the list at all
    ]
    got = [item["finding"] for item in _worth_checking(results)]
    assert got == ["contact.click_to_call fail finding", "contact.form unknown finding"]
    mismatch = [contact("contact.nap_phone_match", Status.FAIL)]
    assert _worth_checking(mismatch)[0]["verify"] == "look at contact.nap_phone_match"


def test_screenshot_only_from_a_data_image_uri() -> None:
    shot = CheckResult(
        "mobile.psi_score",
        "mobile",
        Status.WARN,
        Severity.MAJOR,
        Confidence.HIGH,
        True,
        finding="x",
        evidence={"screenshot": "data:image/jpeg;base64,AAAA"},
    )
    assert _screenshot([shot]) == "data:image/jpeg;base64,AAAA"
    shot.evidence = {"screenshot": "javascript:alert(1)"}
    assert _screenshot([shot]) is None
    assert _screenshot([]) is None


def test_screenshot_date_is_the_psi_date_or_nothing() -> None:
    shot = CheckResult(
        check_id="mobile.psi_score",
        category="mobile",
        status=Status.PASS,
        severity=Severity.MAJOR,
        confidence=Confidence.HIGH,
        summary_eligible=True,
        finding="x",
        evidence={"screenshot": "data:image/jpeg;base64,AAAA", "screenshot_date": "Nov 17, 2026"},
    )
    assert _screenshot_date([shot]) == "Nov 17, 2026"
    shot.evidence = {"screenshot": "data:image/jpeg;base64,AAAA"}  # saved before dates
    assert _screenshot_date([shot]) is None  # no date beats the wrong one


def r(
    check_id: str, status: Status, severity: Severity, confidence=Confidence.HIGH, eligible=True
) -> CheckResult:
    return CheckResult(
        check_id,
        check_id.split(".")[0],
        status,
        severity,
        confidence,
        eligible,
        finding=f"{check_id} finding",
        summary_line=f"{check_id} line.",
    )


def test_ordering_variety_and_confidence() -> None:
    results = [
        r("seo.a", Status.FAIL, Severity.MINOR),
        r("seo.b", Status.FAIL, Severity.MAJOR),
        r("seo.c", Status.FAIL, Severity.MAJOR),
        r("seo.d", Status.FAIL, Severity.CRITICAL),
        r("mobile.e", Status.WARN, Severity.MAJOR),
        r("mobile.f", Status.FAIL, Severity.MAJOR),
        r("contact.g", Status.FAIL, Severity.MAJOR, Confidence.MEDIUM),
        r("reach.h", Status.UNKNOWN, Severity.CRITICAL),
    ]
    ids = [x.check_id for x in top_findings(results, POINTS, "high", 5)]
    # critical first, then major fails (ties by id), then the warn; seo.c is the 3rd seo: dropped
    assert ids == ["seo.d", "mobile.f", "seo.b", "mobile.e"]
    with_medium = [x.check_id for x in top_findings(results, POINTS, "medium", 5)]
    assert "contact.g" in with_medium and "reach.h" not in with_medium


def test_summary_only_needs_eligible_checks() -> None:
    results = [r("security.hsts", Status.FAIL, Severity.MINOR, eligible=False)]
    assert top_findings(results, POINTS, "high", 3, summary_only=True) == []
    assert len(top_findings(results, POINTS, "high", 3)) == 1


def test_strengths_prefer_weight_and_variety() -> None:
    results = [
        r("security.a", Status.PASS, Severity.CRITICAL),
        r("security.b", Status.PASS, Severity.CRITICAL),
        r("security.c", Status.PASS, Severity.CRITICAL),
        r("seo.d", Status.PASS, Severity.MAJOR),
    ]
    assert [x.check_id for x in strengths(results, POINTS, 3)] == [
        "security.a",
        "security.b",
        "seo.d",
    ]
    plain = r("reach.e", Status.PASS, Severity.CRITICAL)
    plain.summary_line = None  # no phrase: listed after the ones that have one
    assert strengths([plain, *results], POINTS, 4)[-1] is plain


def test_write_reports_and_export(tmp_path: Path) -> None:
    conn, run_id = build_db(tmp_path / "t.db")
    paths = write_run_reports(conn, run_id, CONFIG, tmp_path / "out")
    assert [p.name for p in paths] == [
        "example-accounting-com.html",
        "example-accounting-com.internal.html",
        "example-accounting-com.summary.txt",
    ]
    conn.close()
    exported = export_batch(
        "oneoff",
        Path(__file__).resolve().parents[1] / "config",
        tmp_path / "t.db",
        tmp_path / "again",
    )
    by_name = {p.name: p.read_text() for p in exported}
    assert all(by_name[p.name] == p.read_text() for p in paths)
    assert {"audits.csv", "batch-summary.md", "batch-summary.csv"} <= set(by_name)


def test_example_snapshot_is_dated() -> None:
    assert example_snapshot().fetched_at == FIXED_NOW
