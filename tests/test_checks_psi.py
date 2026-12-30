"""PSI-derived checks: thresholds, unknown on missing data, dated findings."""

import pytest
from conftest import FIXED_NOW
from snap_helpers import healthy

from site_audit.checks.mobile_psi import Cls, Lcp, PageWeight, PsiScore, Tbt
from site_audit.checks.tech import PsiAccessibility, PsiBestPractices
from site_audit.models import PsiResult, Status


def psi(**values) -> object:
    return healthy(psi=PsiResult(fetched_at=FIXED_NOW, **values))


@pytest.mark.parametrize(
    ("score", "status"),
    [(95, Status.PASS), (90, Status.PASS), (89, Status.WARN), (50, Status.WARN), (49, Status.FAIL)],
)
def test_psi_score(score: int, status: Status) -> None:
    result = PsiScore().run(psi(performance=score))
    assert result.status is status
    assert "Nov 18, 2026" in result.finding
    assert "vary" in (result.verify or "")
    if status in (Status.FAIL, Status.PASS):  # email lines carry their own date and the note
        line = result.summary_line or ""
        assert f"{score}/100" in line and "Nov 18, 2026" in line and "vary" in line
    if status is Status.WARN:  # 50-89 is not a clear enough angle for an email (G4)
        assert result.summary_line is None


def test_psi_score_carries_the_phone_screenshot() -> None:
    shot = "data:image/jpeg;base64,AAAA"
    # The screenshot keeps the PSI date: the PSI result can be older than the run.
    expected = {"screenshot": shot, "screenshot_date": "Nov 18, 2026"}
    assert PsiScore().run(psi(performance=70, screenshot=shot)).evidence == expected
    assert PsiScore().run(psi(screenshot=shot)).evidence == expected  # unknown too
    assert PsiScore().run(psi(performance=70)).evidence == {}


@pytest.mark.parametrize(
    ("check", "field", "value", "status"),
    [
        (Lcp, "lcp_ms", 2500, Status.PASS),
        (Lcp, "lcp_ms", 4000, Status.WARN),
        (Lcp, "lcp_ms", 4001, Status.FAIL),
        (Cls, "cls", 0.1, Status.PASS),
        (Cls, "cls", 0.25, Status.WARN),
        (Cls, "cls", 0.3, Status.FAIL),
        (Tbt, "tbt_ms", 200, Status.PASS),
        (Tbt, "tbt_ms", 600, Status.WARN),
        (Tbt, "tbt_ms", 900, Status.FAIL),
        (PageWeight, "total_bytes", 2_000_000, Status.PASS),
        (PageWeight, "total_bytes", 4_000_000, Status.WARN),
        (PageWeight, "total_bytes", 4_000_001, Status.FAIL),
    ],
)
def test_metric_thresholds(check, field: str, value: float, status: Status) -> None:
    assert check().run(psi(**{field: value})).status is status


@pytest.mark.parametrize(
    ("score", "status"), [(90, Status.PASS), (70, Status.WARN), (69, Status.FAIL)]
)
def test_accessibility(score: int, status: Status) -> None:
    assert PsiAccessibility().run(psi(accessibility=score)).status is status


def test_best_practices_is_value_only() -> None:
    result = PsiBestPractices().run(psi(best_practices=96))
    assert (result.status, result.value) == (Status.INFO, "96")


@pytest.mark.parametrize(
    "check", [PsiScore, Lcp, Cls, Tbt, PageWeight, PsiAccessibility, PsiBestPractices]
)
def test_unknown_without_psi_or_with_missing_audit(check) -> None:
    assert check().run(healthy(psi=None)).status is Status.UNKNOWN
    assert check().run(psi()).status is Status.UNKNOWN  # a PSI result with no numbers


FULL = dict(
    performance=100,
    accessibility=100,
    best_practices=100,
    lcp_ms=900,
    cls=0.0,
    tbt_ms=0,
    total_bytes=50_000,
)


@pytest.mark.parametrize(
    "check", [PsiScore, Lcp, Cls, Tbt, PageWeight, PsiAccessibility, PsiBestPractices]
)
def test_psi_of_an_error_page_is_unknown(check) -> None:
    # Seen in the real batch: a dead site's Cloudflare error page scored 100/100 and showed
    # up under "Working well" in the email.
    snap = psi(**FULL)
    assert snap.homepage is not None
    snap.homepage.status = 409
    result = check().run(snap)
    assert result.status is Status.UNKNOWN
    assert "error page, not the website" in result.finding


def test_blocked_site_keeps_psi() -> None:
    snap = psi(**FULL)
    snap.homepage, snap.blocked = None, True  # Google loaded what we could not
    assert PsiScore().run(snap).status is Status.PASS
