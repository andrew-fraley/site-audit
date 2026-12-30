"""Technology checks (SPEC 9): platform, analytics, and two PageSpeed Insights scores.

The fingerprints live in tech_signatures.yaml so they can be extended without
touching code. The file is read once when this module loads; run() stays pure.
"""

from pathlib import Path

import yaml

from site_audit.checks import Check, register, unreadable_reason
from site_audit.checks.mobile_psi import PSI_VERIFY, psi_date, psi_gap, usable_psi
from site_audit.models import CheckResult, Confidence, Severity, SiteSnapshot
from site_audit.page import Page

_SIGNATURES = yaml.safe_load(Path(__file__).with_name("tech_signatures.yaml").read_text("utf-8"))


def matches(page: Page, signatures: list[str]) -> bool:
    html = page.html.lower()
    generator = (page.meta("generator") or "").lower()
    for sig in signatures:
        kind, _, value = (
            sig.partition(":") if sig.startswith(("header:", "generator:")) else ("", "", sig)
        )
        if kind == "header" and value in page.headers:
            return True
        if kind == "generator" and value in generator:
            return True
        if not kind and sig.lower() in html:
            return True
    return False


@register
class Platform(Check):
    id = "tech.platform"
    category = "tech"
    title = "Website platform"
    severity = Severity.INFO
    confidence = Confidence.MEDIUM

    def run(self, snap: SiteSnapshot) -> CheckResult:
        page = snap.homepage
        if page is None or not 200 <= page.status < 300:
            return self.unknown("We could not confirm the platform: the homepage was not read.")
        for name, signatures in _SIGNATURES["platforms"].items():
            if matches(page, signatures):
                return self.info(f"The site appears to be built with {name}.", value=name)
        return self.info(
            "We did not recognize a common website platform (custom or unknown).",
            value="custom/unknown",
        )


@register
class Analytics(Check):
    id = "tech.analytics"
    category = "tech"
    title = "Analytics tools"
    severity = Severity.INFO
    confidence = Confidence.MEDIUM

    def run(self, snap: SiteSnapshot) -> CheckResult:
        page = snap.homepage
        if reason := unreadable_reason(page):
            return self.unknown(f"We could not confirm analytics tools: {reason}.")
        assert page is not None
        found = [name for name, sigs in _SIGNATURES["analytics"].items() if matches(page, sigs)]
        if found:
            return self.info(f"The homepage loads: {', '.join(found)}.", value=", ".join(found))
        return self.info("We found no common analytics tool in the homepage HTML.", value="none")


@register
class PsiAccessibility(Check):
    id = "tech.psi_accessibility"
    category = "tech"
    title = "PageSpeed accessibility score"
    severity = Severity.MINOR

    def run(self, snap: SiteSnapshot) -> CheckResult:
        score = psi.accessibility if (psi := usable_psi(snap)) else None
        if score is None:
            return self.unknown(
                f"We could not confirm the PageSpeed accessibility score{psi_gap(snap)}."
            )
        finding = (
            f"PageSpeed Insights (mobile, {psi_date(snap)}) gave the homepage an "
            f"accessibility score of {score}/100."
        )
        if score >= 90:
            return self.passed(finding, value=str(score), verify=PSI_VERIFY)
        if score >= 70:
            return self.warn(finding, value=str(score), verify=PSI_VERIFY)
        return self.fail(finding, value=str(score), verify=PSI_VERIFY)


@register
class PsiBestPractices(Check):
    id = "tech.psi_best_practices"
    category = "tech"
    title = "PageSpeed best-practices score"
    severity = Severity.INFO
    confidence = Confidence.HIGH

    def run(self, snap: SiteSnapshot) -> CheckResult:
        score = psi.best_practices if (psi := usable_psi(snap)) else None
        if score is None:
            return self.unknown(
                f"We could not confirm the PageSpeed best-practices score{psi_gap(snap)}."
            )
        return self.info(
            f"PageSpeed Insights (mobile, {psi_date(snap)}) gave a best-practices "
            f"score of {score}/100.",
            value=str(score),
            verify=PSI_VERIFY,
        )
