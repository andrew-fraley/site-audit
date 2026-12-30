"""Mobile performance checks from PageSpeed Insights (SPEC 7, 9; category "mobile").

PSI is Google's Lighthouse, so a prospect can re-run the same test at
pagespeed.web.dev. Every finding carries the date and the note that scores vary.
"""

from site_audit.checks import Check, register
from site_audit.models import CheckResult, Confidence, PsiResult, Severity, SiteSnapshot

PSI_VERIFY = (
    "Run the homepage through pagespeed.web.dev (Mobile tab). Scores vary by a few "
    "points between runs."
)


def _error_page(snap: SiteSnapshot) -> bool:
    # PSI tests the page our fetch reached. If that was an HTTP error, Google measured the
    # error page (a dead site's "404" can score 100/100). Blocked sites have no homepage
    # here, and keep PSI: Google usually loads what we could not.
    # Exception: Google's test got a 2xx itself, so the error was only ours (a site
    # blocking our location), and Google measured the real website.
    page = snap.homepage
    google_ok = snap.psi is not None and snap.psi.http_ok is True
    return page is not None and not 200 <= page.status < 300 and not google_ok


def usable_psi(snap: SiteSnapshot) -> PsiResult | None:
    """The PSI result, unless it measured an error page instead of the website."""
    return None if _error_page(snap) else snap.psi


def psi_gap(snap: SiteSnapshot, default: str = "") -> str:
    """Why a PSI number is missing, as a clause to end an unknown finding with."""
    return (
        ": Google's test reached an error page, not the website" if _error_page(snap) else default
    )


def psi_date(snap: SiteSnapshot) -> str:
    when = snap.psi.fetched_at if snap.psi else snap.fetched_at
    return when.strftime("%b %d, %Y").replace(" 0", " ")


class PsiMetric(Check):
    """Shared shape for 'number from PSI, compared with two thresholds' checks."""

    category = "mobile"
    # Info since G4: these feed mobile.psi_score, so scoring them too counted speed twice.
    severity = Severity.INFO
    confidence = Confidence.MEDIUM
    good: float  # at or below: pass
    poor: float  # at or below: warn; above: fail
    label: str  # e.g. "Largest Contentful Paint"

    def value_of(self, snap: SiteSnapshot) -> float | None:
        raise NotImplementedError

    def show(self, value: float) -> str:
        raise NotImplementedError

    def run(self, snap: SiteSnapshot) -> CheckResult:
        value = self.value_of(snap)
        if value is None:
            reason = psi_gap(snap, ": PageSpeed Insights did not report it")
            return self.unknown(f"We could not confirm the {self.label}{reason}.")
        shown = self.show(value)
        finding = (
            f"PageSpeed Insights (mobile, {psi_date(snap)}) measured a {self.label} of {shown}."
        )
        if value <= self.good:
            return self.passed(finding, value=shown, verify=PSI_VERIFY)
        if value <= self.poor:
            return self.warn(finding, value=shown, verify=PSI_VERIFY)
        return self.fail(finding, value=shown, verify=PSI_VERIFY)


@register
class PsiScore(Check):
    id = "mobile.psi_score"
    category = "mobile"
    title = "PageSpeed mobile score"
    severity = Severity.MAJOR
    summary_eligible = True

    def run(self, snap: SiteSnapshot) -> CheckResult:
        # The phone screenshot rides along on every outcome: it is the quickest way for a
        # person to see layout problems no check can prove (overlaps, broken galleries).
        # Its date is the PSI date, which can differ from the run date (cached separately).
        shot = (
            {"screenshot": snap.psi.screenshot, "screenshot_date": psi_date(snap)}
            if snap.psi and snap.psi.screenshot
            else {}
        )
        score = psi.performance if (psi := usable_psi(snap)) else None
        if score is None:
            return self.unknown(
                f"We could not confirm the PageSpeed mobile score{psi_gap(snap)}.", evidence=shot
            )
        finding = (
            f"Google PageSpeed Insights scored the mobile homepage {score}/100 on {psi_date(snap)}."
        )
        common = {"value": str(score), "verify": PSI_VERIFY, "evidence": shot}
        # Summary lines carry their own date: the PSI result can be older than the
        # "checked on" date in the summary header (it is cached separately).
        if score >= 90:
            strength = (
                f"Google PageSpeed Insights scored the mobile version {score}/100 on "
                f"{psi_date(snap)} (scores vary a few points)"
            )
            return self.passed(finding, summary_line=strength, **common)
        if score >= 50:
            # No summary line: a middling score is not a clear enough angle for an email (G4).
            return self.warn(finding, **common)
        line = (
            f"Google's PageSpeed Insights scored the mobile version {score}/100 on "
            f"{psi_date(snap)} (check at pagespeed.web.dev; scores vary a few points)."
        )
        return self.fail(finding, summary_line=line, **common)


@register
class Lcp(PsiMetric):
    id = "mobile.lcp"
    title = "Largest Contentful Paint (lab)"
    label = "Largest Contentful Paint"
    good, poor = 2500, 4000

    def value_of(self, snap: SiteSnapshot) -> float | None:
        return psi.lcp_ms if (psi := usable_psi(snap)) else None

    def show(self, value: float) -> str:
        return f"{value / 1000:.1f} s"


@register
class Cls(PsiMetric):
    id = "mobile.cls"
    title = "Cumulative Layout Shift (lab)"
    label = "Cumulative Layout Shift"
    good, poor = 0.1, 0.25

    def value_of(self, snap: SiteSnapshot) -> float | None:
        return psi.cls if (psi := usable_psi(snap)) else None

    def show(self, value: float) -> str:
        return f"{value:.2f}"


@register
class Tbt(PsiMetric):
    id = "mobile.tbt"
    title = "Total Blocking Time (lab)"
    label = "Total Blocking Time"
    good, poor = 200, 600

    def value_of(self, snap: SiteSnapshot) -> float | None:
        return psi.tbt_ms if (psi := usable_psi(snap)) else None

    def show(self, value: float) -> str:
        return f"{value:.0f} ms"


@register
class PageWeight(PsiMetric):
    id = "mobile.page_weight"
    title = "Page weight"
    label = "total page weight"
    good, poor = 2_000_000, 4_000_000

    def value_of(self, snap: SiteSnapshot) -> float | None:
        psi = usable_psi(snap)
        return float(psi.total_bytes) if psi and psi.total_bytes else None

    def show(self, value: float) -> str:
        return f"{value / 1_000_000:.1f} MB"
