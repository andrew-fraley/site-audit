"""Language lint (SPEC 12.3): every sentence any check can produce, plus the report template.

Each check runs against many snapshots (healthy, broken, blocked, unreachable, JS shell, bad
certificates, PSI good/bad/missing...) and every finding, summary line, and how-to-check hint
is scanned. A new check is covered automatically, because the check list comes from the registry.
"""

import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from conftest import FIXED_NOW
from report_fixture import example_snapshot
from snap_helpers import SITE, bad_tls, fetched, healthy, valid_tls

from site_audit.checks import all_checks
from site_audit.models import (
    CheckResult,
    LinkProbe,
    PsiResult,
    RunStatus,
    SiteSnapshot,
    Status,
    TlsError,
)
from site_audit.reports import summary_text

# Legal or alarm words, outcome and traffic claims, comparisons (SPEC 12.3).
FORBIDDEN = re.compile(
    r"\b(ada|lawsuits?|sue|violat\w*|breach\w*|hack\w*|negligen\w*|illegal|complian\w*|"
    r"penalt\w*|penaliz\w*|los(e|ing|t)|revenue|sales|traffic|rank\w*|competitors?|"
    r"guarantee\w*|customers?|you|your)\b",
    re.IGNORECASE,
)
MAX_SUMMARY_WORDS = 25
TEMPLATE = Path(__file__).resolve().parents[1] / "src/site_audit/reports/templates/report.html.j2"


def snapshots() -> Iterator[tuple[str, SiteSnapshot]]:
    http, https = f"http://{SITE}/", f"https://{SITE}/"
    for page in (
        "full_seo.html",
        "good.html",
        "bare.html",
        "placeholder.html",
        "long_title.html",
        "parked.html",
        "coming_soon.html",
        "nginx_default.html",
    ):
        yield page, healthy(page)
    shell = healthy("js_shell.html")
    assert shell.homepage is not None
    shell.homepage.is_unrendered_shell = True
    yield "shell", shell
    yield "unfetched", healthy(homepage=None, final_url=None, https=None, http=None, tls=None)
    yield "blocked", healthy(homepage=None, blocked=True, run_status=RunStatus.BLOCKED)
    yield (
        "unreachable",
        healthy(homepage=None, run_status=RunStatus.UNREACHABLE, connection_failed_twice=True),
    )
    yield (
        "http only",
        healthy(
            https=fetched(https, error="tls"),
            http=fetched(http, (http, 200)),
            www=fetched(f"https://www.{SITE}/", error="dns"),
        ),
    )
    for kind in TlsError:
        yield f"tls {kind}", healthy(tls=bad_tls(kind))
    yield "expiring", healthy(tls=valid_tls(5))
    yield (
        "psi bad",
        healthy(
            psi=PsiResult(
                FIXED_NOW,
                performance=31,
                accessibility=55,
                best_practices=70,
                lcp_ms=9000,
                cls=0.4,
                tbt_ms=1500,
                total_bytes=9_000_000,
            )
        ),
    )
    yield (
        "psi good",
        healthy(
            psi=PsiResult(
                FIXED_NOW,
                performance=97,
                accessibility=100,
                best_practices=100,
                lcp_ms=900,
                cls=0.0,
                tbt_ms=10,
                total_bytes=500_000,
            )
        ),
    )
    broken = [LinkProbe(f"{https}x{n}", True, 404, retried=True) for n in range(4)]
    yield "broken links", healthy(link_probes=broken, maps_phone="(555) 010-9999")
    yield "example", example_snapshot()


def all_results() -> list[tuple[str, CheckResult]]:
    found = []
    for label, snap in snapshots():
        for check in all_checks():
            found.append((f"{label} / {check.id}", check.run(snap)))
    return found


RESULTS = all_results()


def test_every_status_is_exercised() -> None:
    seen = {r.status for _, r in RESULTS}
    assert seen == set(Status)


@pytest.mark.parametrize(("where", "result"), RESULTS, ids=[w for w, _ in RESULTS])
def test_language_rules(where: str, result: CheckResult) -> None:
    for field in (result.finding, result.summary_line, result.verify):
        if field and (hit := FORBIDDEN.search(field)):
            pytest.fail(f"{where}: forbidden word {hit.group(0)!r} in: {field}")
    assert result.finding.strip(), where
    if result.status is Status.UNKNOWN:
        assert result.finding.startswith("We could not confirm"), f"{where}: {result.finding}"
    if result.status is Status.NA:
        assert result.finding.startswith("Not applicable"), f"{where}: {result.finding}"
    if result.status in (Status.FAIL, Status.WARN) and result.confidence.value != "low":
        assert result.verify, f"{where}: a problem needs a how-to-check line"
    if result.summary_line:
        words = len(result.summary_line.split())
        assert words <= MAX_SUMMARY_WORDS, f"{where}: {words} words: {result.summary_line}"
        if result.status is Status.PASS:  # a strength phrase for "Working well: ..."
            assert not result.summary_line.endswith("."), where
        else:
            assert result.summary_line.endswith("."), where


# Checks that leave out the email line on purpose below a threshold (G4, 2026-11-19):
# a PageSpeed score of 50-89, or a copyright notice less than five years old.
EMAIL_THRESHOLD = {"mobile.psi_score", "freshness.copyright_year"}


def test_eligible_problems_have_an_email_line() -> None:
    for where, result in RESULTS:
        if result.check_id in EMAIL_THRESHOLD:
            continue
        if result.summary_eligible and result.status in (Status.FAIL, Status.WARN):
            assert result.summary_line, f"{where}: summary-eligible problem without a line"


def test_template_and_summary_text() -> None:
    template_text = re.sub(r"{[%{#].*?[%}#]}|<[^>]+>", " ", TEMPLATE.read_text())
    fixed = [template_text, summary_text.NOTHING_STOOD_OUT, *summary_text.UNREAD_REASONS.values()]
    for text in fixed:
        assert not FORBIDDEN.search(text), FORBIDDEN.search(text)
