"""Freshness checks (SPEC 9): the footer copyright year and broken links."""

import re

from site_audit.checks import Check, plural, register, unreadable_reason
from site_audit.models import CheckResult, Severity, SiteSnapshot

_COPYRIGHT = re.compile(r"©|\bcopyright\b", re.IGNORECASE)
_YEAR = re.compile(r"\b(19[89]\d|20\d{2})\b")
_YEAR_JUST_BEFORE = re.compile(r"\b(19[89]\d|20\d{2})\s*$")  # "2019 © Example LLC"
NOTICE_CHARS = 60  # how far after the mark the notice can run
# The notice ends at the first sentence break, so "© Example LLC. Founded 1998" never
# reads 1998 as the copyright year. "Inc." also stops it: a missed year beats a wrong one.
_NOTICE_END = re.compile(r"\.\s|\s\|\s|[•·]")
BROKEN_STATUSES = {404, 410}
MAJOR_AT = 3  # 3 or more broken links weigh as major
# Only a notice this many years old goes in the email (G4): "© 2021" in 2026 reads as
# abandoned; "© 2024" is still a fail in the report but too weak an angle to lead with.
EMAIL_YEARS_OLD = 5
# Cloudflare's email protection rewrites these links in the browser; to us they 404.
_CLOUDFLARE_PATH = "/cdn-cgi/"


@register
class CopyrightYear(Check):
    id = "freshness.copyright_year"
    category = "freshness"
    title = "Copyright year"
    severity = Severity.MINOR
    summary_eligible = True

    def run(self, snap: SiteSnapshot) -> CheckResult:
        page = snap.homepage
        if reason := unreadable_reason(page):
            return self.unknown(f"We could not confirm the copyright year: {reason}.")
        assert page is not None
        text = page.visible_text
        marks = list(_COPYRIGHT.finditer(text))
        if not marks:
            return self.na("Not applicable: the homepage shows no copyright notice.")
        last = marks[-1]  # the footer notice is normally the last one on the page
        after = text[last.end() : last.end() + NOTICE_CHARS]
        notice = _NOTICE_END.split(after, maxsplit=1)[0]
        before = _YEAR_JUST_BEFORE.findall(text[max(0, last.start() - 8) : last.start()])
        window = f"{''.join(before)} {text[last.start() : last.end()]}{notice}"
        current = snap.fetched_at.year
        years = [int(y) for y in [*before, *_YEAR.findall(notice)] if int(y) <= current + 1]
        if not years:
            return self.na("Not applicable: the copyright notice shows no year.")
        year = max(years)  # "© 2019-2026" means 2026
        verify = "Scroll to the bottom of the homepage and read the copyright line."
        if year >= current - 1:
            return self.passed(
                f"The footer copyright year is {year}.",
                value=str(year),
                summary_line="the footer copyright year is current",
                verify=verify,
            )
        return self.fail(
            f"The footer copyright notice says {year}.",
            value=str(year),
            summary_line=f"The footer still says © {year}."
            if current - year >= EMAIL_YEARS_OLD
            else None,
            verify=verify,
            evidence={"window": window.strip()},
        )


@register
class BrokenLinks(Check):
    id = "freshness.broken_links"
    category = "freshness"
    title = "Broken links on the homepage"
    severity = Severity.MINOR  # becomes major at 3 or more (SPEC 9)
    summary_eligible = True

    def run(self, snap: SiteSnapshot) -> CheckResult:
        probes = snap.link_probes
        if probes is None:
            return self.unknown("We could not confirm links: link checking was skipped.")
        # Only the site's own links count (G4): other sites often refuse automated checks
        # with a 404, so an external "missing page" was the main source of false findings.
        own = [p for p in probes if p.internal and _CLOUDFLARE_PATH not in p.url]
        if not own:
            return self.na("Not applicable: the homepage has no links to its own pages to check.")
        # Only definite answers count: robots-skipped, blocked, or timed-out links say nothing.
        judged = [p for p in own if p.status is not None or p.error == "dns"]
        if not judged:
            return self.unknown("We could not confirm links: none of them gave a clear answer.")
        broken = [p for p in judged if p.status in BROKEN_STATUSES or p.error == "dns"]
        value = f"{len(broken)} of {len(judged)}"
        verify = "Click the listed links on the homepage."
        evidence = {"broken": [[p.url, p.status or p.error] for p in broken[:10]]}
        if not broken:
            return self.passed(
                f"All {len(judged)} homepage links to the site's own pages work.",
                value=value,
                verify=verify,
            )
        severity = Severity.MAJOR if len(broken) >= MAJOR_AT else Severity.MINOR
        example = broken[0].url
        return self.fail(
            f"{len(broken)} of the {len(judged)} homepage links to the site's own pages lead to "
            f"a missing page (for example {example}), checked twice.",
            value=value,
            summary_line=f"{plural(len(broken), 'link')} on the homepage "
            f"{'leads' if len(broken) == 1 else 'lead'} to a missing page, for example {example}.",
            verify=verify,
            evidence=evidence,
            severity=severity,
        )
