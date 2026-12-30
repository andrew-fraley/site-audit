"""HTTPS and transport checks (SPEC 9). Certificate checks are in security_tls.py,
checks that read the https homepage (mixed content, HSTS) in security_page.py.

Every check reads the variant fetches (`snap.https`, `snap.http`, `snap.www`)
or the TLS record directly, so the scheme written in the input CSV never
matters: https is always tried on its own.
"""

from urllib.parse import urlsplit

from site_audit.checks import Check, plural, register
from site_audit.models import (
    ACCESS_REFUSED,
    CheckResult,
    Confidence,
    Fetched,
    RunStatus,
    Severity,
    SiteSnapshot,
)

MAX_REDIRECTS = 2
_PERMANENT = {301, 308}
_UNJUDGED = {"robots_disallowed"}
# Plain words for fetch errors, since findings may reach a business owner.
_ERROR_WORDS = {
    "dns": "the address could not be found (no DNS record)",
    "connect": "the server refused the connection",
    "timeout": "the server did not answer in time",
    "tls": "it showed a certificate or encryption error",
}  # we chose not to fetch; says nothing about the site


def _judgeable(fetched: Fetched | None) -> bool:
    return fetched is not None and not fetched.blocked and fetched.error not in _UNJUDGED


@register
class HttpsWorks(Check):
    id = "security.https_works"
    category = "security"
    title = "HTTPS loads"
    severity = Severity.CRITICAL
    summary_eligible = True

    def run(self, snap: SiteSnapshot) -> CheckResult:
        https = snap.https
        if not _judgeable(https) or snap.connection_failed_twice:
            return self.unknown("We could not confirm whether https:// loads.")
        assert https is not None
        site = f"https://{snap.site_key}/"
        verify = f"Open {site} in a browser and look for a padlock and no warning page."
        if https.status is not None and https.status >= 400:
            # May be refusing bots, or (blocked run) our location only.
            if (
                https.status in ACCESS_REFUSED
                or https.blocked
                or snap.run_status is RunStatus.BLOCKED
            ):
                return self.unknown(
                    f"We could not confirm whether https:// loads (HTTP {https.status})."
                )
            finding = (
                f"{https.url} shows an error page (HTTP {https.status}) instead of the website."
            )
        elif https.status is not None and https.final_url.startswith("https://"):
            return self.passed(
                f"{https.url} loads over HTTPS.",
                summary_line="the site loads over HTTPS",
                verify=verify,
            )
        elif https.status is not None:
            finding = f"{https.url} redirects back to an unencrypted http:// address."
        elif https.error == "tls":
            finding = f"{https.url} shows a certificate or encryption error instead of the page."
        else:
            finding = f"{https.url} did not load: {_error_words(https.error)}."
        if snap.run_status is RunStatus.BLOCKED:
            # A blocked (often geo-blocked) site can show us a different certificate or
            # error than its real visitors see, so a failure here is ours alone (G6 review).
            return self.unknown(
                "We could not confirm whether https:// loads: the site blocked our check."
            )
        # A timeout on 443 while http works can be transient: say so with lower confidence.
        confidence = Confidence.MEDIUM if https.error == "timeout" else None
        return self.fail(
            finding,
            summary_line=f"The secure version of the site ({site}) did not load when we checked.",
            verify=verify,
            confidence=confidence,
            evidence={"error": https.error, "status": https.status, "final_url": https.final_url},
        )


@register
class HttpToHttps(Check):
    id = "security.http_to_https"
    category = "security"
    title = "http:// redirects to https://"
    severity = Severity.MAJOR
    # Not emailed (G4, 2026-11-19): browsers now switch to https on their own when it
    # works, so an owner who tries it sees a redirect and the claim looks false.

    def run(self, snap: SiteSnapshot) -> CheckResult:
        http = snap.http
        if not _judgeable(http) or http is None or http.status is None:
            return self.unknown("We could not confirm where http:// leads.")
        verify = (
            f"Open http://{snap.site_key}/ and see whether the address bar changes to https://."
        )
        evidence = {"chain": [[h.url, h.status] for h in http.chain]}
        if http.status >= 400 and not http.final_url.startswith("https://"):
            return self.fail(
                f"{http.url} shows an error page (HTTP {http.status}) instead of redirecting "
                "to https://.",
                verify=verify,
                evidence=evidence,
            )
        if not http.final_url.startswith("https://"):
            return self.fail(
                f"{http.url} stays on unencrypted http:// instead of redirecting to https://.",
                summary_line="Visitors who type the plain http:// address stay on the "
                "unencrypted version of the site.",
                verify=verify,
                evidence=evidence,
            )
        redirect_codes = [hop.status for hop in http.chain[:-1]]
        if all(code in _PERMANENT for code in redirect_codes):
            return self.passed(
                f"{http.url} permanently redirects to https://.",
                summary_line="the plain http:// address forwards to the secure version",
                verify=verify,
                evidence=evidence,
            )
        return self.warn(
            f"{http.url} reaches https:// through a temporary redirect "
            f"({', '.join(map(str, redirect_codes))}) rather than a permanent 301/308.",
            verify=verify,
            evidence=evidence,
        )


@register
class WwwConsistency(Check):
    id = "security.www_consistency"
    category = "security"
    title = "www and non-www agree"
    severity = Severity.MINOR

    def run(self, snap: SiteSnapshot) -> CheckResult:
        main, twin = snap.https if snap.https and snap.https.status else snap.http, snap.www
        if twin is None:
            return self.na("Not applicable: the site is on a subdomain with no www twin.")
        if not _judgeable(main) or not _judgeable(twin) or main is None or main.status is None:
            return self.unknown("We could not confirm how the www and non-www addresses behave.")
        verify = f"Open both {snap.site_key} and www.{snap.site_key} and compare the address bar."
        if twin.status is None:
            return self.fail(f"{twin.url} did not load: {_error_words(twin.error)}.", verify=verify)
        main_host, twin_host = _host(main.final_url), _host(twin.final_url)
        if main_host == twin_host:
            return self.passed(f"Both addresses end up on {main_host}.", verify=verify)
        return self.warn(
            f"Both {main_host} and {twin_host} load separately; neither redirects to the other.",
            verify=verify,
        )


@register
class RedirectChain(Check):
    id = "security.redirect_chain"
    category = "security"
    title = "Short redirect chain"
    severity = Severity.MINOR

    def run(self, snap: SiteSnapshot) -> CheckResult:
        http = snap.http
        if not _judgeable(http) or http is None or http.status is None:
            return self.unknown("We could not confirm the redirect chain.")
        hops = http.redirects
        evidence = {"chain": [[h.url, h.status] for h in http.chain]}
        verify = "A redirect checker (or the browser's Network tab) lists each hop."
        if hops <= MAX_REDIRECTS:
            return self.passed(
                f"{http.url} reaches the homepage in {plural(hops, 'redirect')}.",
                value=str(hops),
                verify=verify,
                evidence=evidence,
            )
        return self.warn(
            f"{http.url} goes through {hops} redirects before reaching the homepage.",
            value=str(hops),
            verify=verify,
            evidence=evidence,
        )


def _host(url: str) -> str:
    return (urlsplit(url).hostname or "").lower()


def _error_words(error: str | None) -> str:
    return _ERROR_WORDS.get(error or "", f"it failed ({error})")
