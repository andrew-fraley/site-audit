"""Reachability checks (SPEC 9): does the site answer, with a real page?"""

from site_audit.checks import Check, register, unreadable_reason
from site_audit.models import CheckResult, Confidence, RunStatus, Severity, SiteSnapshot

# Phrases that, in the title or on a near-empty page, mean "no real site here yet".
_PARKED = (
    "this domain is for sale",
    "this domain may be for sale",
    "buy this domain",
    "domain is parked",
    "parked free",
    "parkingcrew",
    "sedoparking",
    "bodis.com",
)
_DEFAULT_SERVER = (
    "apache2 ubuntu default page",
    "apache2 debian default page",
    "welcome to nginx!",
    "test page for the apache",
    "iis windows server",
    "default web site page",
    "web server's default page",
    "future home of something quite cool",
)
_COMING_SOON = ("coming soon", "under construction", "launching soon", "website is on its way")
# "Coming soon" or default-server text only counts in the title or on a page this short:
# real small-business homepages can be under 500 characters and still mention it.
NEAR_EMPTY_CHARS = 300


def _date(snap: SiteSnapshot) -> str:
    return snap.fetched_at.strftime("%b %d, %Y").replace(" 0", " ")


@register
class Reachable(Check):
    id = "reach.reachable"
    category = "reach"
    title = "Site answers"
    severity = Severity.CRITICAL
    summary_eligible = True

    def run(self, snap: SiteSnapshot) -> CheckResult:
        verify = f"Open https://{snap.site_key}/ in a browser."
        if snap.run_status is RunStatus.UNREACHABLE and not snap.connection_failed_twice:
            return self.fail(
                f"Every address we tried for {snap.site_key} returned an error page instead "
                f"of the website on {_date(snap)}.",
                summary_line=f"{snap.site_key} showed an error page instead of the website "
                f"on {_date(snap)}.",
                verify=verify,
            )
        if snap.run_status is RunStatus.UNREACHABLE:
            return self.fail(
                f"We could not reach {snap.site_key} on {_date(snap)} (two tries, 60 seconds "
                "apart, and Google's PageSpeed test could not load it either).",
                summary_line=f"We could not reach {snap.site_key} on {_date(snap)}.",
                verify=verify,
            )
        if snap.run_status in (RunStatus.BLOCKED, RunStatus.ROBOTS_DISALLOWED):
            return self.unknown(
                "We could not confirm the site answers normally: our automated requests "
                f"were refused, blocked, or not answered on {_date(snap)}.",
                verify=verify,
            )
        if snap.final_url is None:
            return self.unknown("We could not confirm the site answers: no response arrived.")
        return self.passed(f"The site answered our requests on {_date(snap)}.", verify=verify)


@register
class HttpStatus(Check):
    id = "reach.http_status"
    category = "reach"
    title = "Homepage status code"
    severity = Severity.CRITICAL
    summary_eligible = True

    def run(self, snap: SiteSnapshot) -> CheckResult:
        page = snap.homepage
        if page is None:
            return self.unknown("We could not confirm the homepage status: it was not fetched.")
        verify = "Open the homepage; a browser's developer tools (Network tab) show the status."
        if snap.run_status is RunStatus.BLOCKED and not 200 <= page.status < 300:
            # The error was only for us (Google's test loaded the page): not the site's status.
            return self.unknown(
                f"We could not confirm the homepage status: it returned HTTP {page.status} to "
                "us, but Google's test loaded the page."
            )
        if 200 <= page.status < 300:
            return self.passed(
                f"The homepage returned HTTP {page.status}.", value=str(page.status), verify=verify
            )
        return self.fail(
            f"The homepage returned HTTP {page.status} on {_date(snap)}.",
            value=str(page.status),
            summary_line=f"The homepage returned an HTTP {page.status} error when we checked "
            f"on {_date(snap)}.",
            verify=verify,
        )


@register
class LiveSite(Check):
    id = "reach.live_site"
    category = "reach"
    title = "Real site, not a placeholder"
    severity = Severity.CRITICAL
    confidence = Confidence.MEDIUM
    summary_eligible = True

    def run(self, snap: SiteSnapshot) -> CheckResult:
        page = snap.homepage
        if reason := unreadable_reason(page):
            return self.unknown(f"We could not confirm the homepage content: {reason}.")
        assert page is not None  # narrowed by unreadable_reason
        title = (page.title() or "").lower()
        text = page.visible_text.lower()
        near_empty = len(text) < NEAR_EMPTY_CHARS
        kind = None
        if any(p in title or p in text for p in _PARKED):
            kind = "a domain-parking page"
        elif any(p in title or (near_empty and p in text) for p in _DEFAULT_SERVER):
            kind = "a web server's default page"
        elif any(p in title or (near_empty and p in text) for p in _COMING_SOON):
            kind = 'a "coming soon" or "under construction" page'
        verify = f"Open https://{snap.site_key}/ and look at what the homepage shows."
        if kind:
            return self.fail(
                f"The homepage shows {kind}, not the business's own content.",
                summary_line=f"The homepage currently shows {kind}.",
                verify=verify,
                evidence={"title": page.title(), "text_chars": len(text)},
            )
        return self.passed("The homepage shows the site's own content.", verify=verify)


@register
class Ttfb(Check):
    id = "reach.ttfb"
    category = "reach"
    title = "Time to first byte (from our location)"
    severity = Severity.INFO
    confidence = Confidence.LOW

    def run(self, snap: SiteSnapshot) -> CheckResult:
        fetched = next((f for f in (snap.https, snap.http) if f and f.ttfb_ms is not None), None)
        if fetched is None:
            return self.unknown("We could not confirm a response time: no response arrived.")
        return self.info(
            f"Our server (in Romania) received the first byte after {fetched.ttfb_ms} ms. "
            "This is not representative of visitors in the US.",
            value=f"{fetched.ttfb_ms} ms",
        )
