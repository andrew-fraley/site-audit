"""Security checks that read the https homepage itself (SPEC 9), split from security.py for size."""

from site_audit.checks import Check, plural, register, unreadable_reason
from site_audit.models import CheckResult, Confidence, Severity, SiteSnapshot

_MIXED_TAGS = {
    "img": "src",
    "script": "src",
    "iframe": "src",
    "audio": "src",
    "video": "src",
    "source": "src",
    "embed": "src",
}


@register
class MixedContent(Check):
    id = "security.mixed_content"
    category = "security"
    title = "No insecure (http://) resources on https"
    severity = Severity.MINOR
    confidence = Confidence.MEDIUM

    def run(self, snap: SiteSnapshot) -> CheckResult:
        page = snap.homepage
        if page is not None and not page.url.startswith("https://"):
            return self.na("Not applicable: the homepage is not served over https.")
        if page is None or not 200 <= page.status < 300:
            return self.unknown("We could not confirm the page's resources: it was not read.")
        insecure = [
            str(tag.get(attr))
            for name, attr in [*_MIXED_TAGS.items(), ("link", "href")]
            for tag in page.soup.find_all(name)
            if str(tag.get(attr) or "").lower().startswith("http://")
            and (name != "link" or "stylesheet" in (tag.get("rel") or []))
        ]
        verify = 'View the page source and search for src="http:// or href="http://.'
        if insecure:
            return self.fail(
                f"The https homepage loads {plural(len(insecure), 'resource')} over insecure http://.",
                value=str(len(insecure)),
                verify=verify,
                evidence={"resources": insecure[:10]},
            )
        if reason := unreadable_reason(page):  # "none found" needs the real HTML
            return self.unknown(f"We could not confirm the page's resources: {reason}.")
        return self.passed("The https homepage loads no resources over http://.", verify=verify)


@register
class Hsts(Check):
    id = "security.hsts"
    category = "security"
    title = "HSTS header"
    severity = Severity.INFO  # G4: shown in the report, but not worth points to a small business

    def run(self, snap: SiteSnapshot) -> CheckResult:
        page = snap.homepage  # headers are set by the server, so a JS shell is fine here
        if page is not None and not page.url.startswith("https://"):
            return self.na("Not applicable: the homepage is not served over https.")
        if page is None:
            return self.unknown("We could not confirm the HSTS header: no https response.")
        verify = "Browser developer tools, Network tab: look for Strict-Transport-Security."
        if value := page.headers.get("strict-transport-security"):
            return self.passed(
                "The site sends a Strict-Transport-Security header.", value=value, verify=verify
            )
        return self.fail(
            "The site does not send a Strict-Transport-Security header.", verify=verify
        )
