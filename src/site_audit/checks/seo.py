"""On-page SEO checks for the homepage <head> and headings (SPEC 9).

robots.txt and sitemap checks are in seo_crawl.py; content checks in seo_content.py.
"""

from urllib.parse import urlsplit

from site_audit.checks import Check, register, unreadable_reason
from site_audit.models import CheckResult, Severity, SiteSnapshot

TITLE_MIN, TITLE_MAX = 15, 65
DESCRIPTION_MIN, DESCRIPTION_MAX = 70, 160
# Placeholder titles that site builders ship with; compared after lowercasing.
_GENERIC_TITLES = {
    "home",
    "homepage",
    "home page",
    "untitled",
    "untitled document",
    "welcome",
    "index",
    "new page",
    "my site",
    "my website",
    "default",
}


@register
class Title(Check):
    id = "seo.title"
    category = "seo"
    title = "Page title"
    severity = Severity.MAJOR

    def run(self, snap: SiteSnapshot) -> CheckResult:
        page = snap.homepage
        if reason := unreadable_reason(page):
            return self.unknown(f"We could not confirm the page title: {reason}.")
        assert page is not None  # narrowed by unreadable_reason
        verify = "View the homepage source and look at the <title> tag."
        title = page.title()
        if not title:
            return self.fail(
                "The homepage has no page title.",
                summary_line="The homepage has no title, so search results and browser tabs "
                "show the bare web address.",
                verify=verify,
            )
        evidence = {"length": len(title)}
        if title.lower() in _GENERIC_TITLES:
            return self.fail(
                f'The homepage title is the placeholder "{title}".',
                value=title,
                summary_line=f'The homepage title is just "{title}", which does not name the '
                "business.",
                verify=verify,
                evidence=evidence,
            )
        if not TITLE_MIN <= len(title) <= TITLE_MAX:
            size = "short" if len(title) < TITLE_MIN else "long"
            return self.warn(
                f"The homepage title is {len(title)} characters, which is {size} "
                f"(we look for {TITLE_MIN}-{TITLE_MAX}).",
                value=title,
                summary_line=f"The homepage title is {len(title)} characters long "
                f"(a common guideline is {TITLE_MIN}-{TITLE_MAX}).",
                verify=verify,
                evidence=evidence,
            )
        return self.passed(
            f'The homepage has a {len(title)}-character title: "{title}".',
            value=title,
            summary_line="the homepage has a clear page title",
            verify=verify,
            evidence=evidence,
        )


@register
class MetaDescription(Check):
    id = "seo.meta_description"
    category = "seo"
    title = "Meta description"
    severity = Severity.MINOR

    def run(self, snap: SiteSnapshot) -> CheckResult:
        page = snap.homepage
        if reason := unreadable_reason(page):
            return self.unknown(f"We could not confirm the meta description: {reason}.")
        assert page is not None
        verify = 'View the homepage source and search for name="description".'
        description = page.meta("description")
        if not description:
            return self.fail(
                "The homepage has no meta description.",
                summary_line="The homepage has no meta description, so search results show "
                "whatever text Google picks.",
                verify=verify,
            )
        size, evidence = len(description), {"length": len(description)}
        if not DESCRIPTION_MIN <= size <= DESCRIPTION_MAX:
            return self.warn(
                f"The homepage meta description is {size} characters (a common guideline is "
                f"{DESCRIPTION_MIN}-{DESCRIPTION_MAX}).",
                value=description,
                summary_line=f"The homepage meta description is {size} characters long (a "
                f"common guideline is {DESCRIPTION_MIN}-{DESCRIPTION_MAX}).",
                verify=verify,
                evidence=evidence,
            )
        return self.passed(
            f"The homepage has a {size}-character meta description.",
            value=description,
            summary_line="the homepage has a search description",
            verify=verify,
            evidence=evidence,
        )


@register
class H1(Check):
    id = "seo.h1"
    category = "seo"
    title = "One main heading (h1)"
    severity = Severity.MINOR

    def run(self, snap: SiteSnapshot) -> CheckResult:
        page = snap.homepage
        if reason := unreadable_reason(page):
            return self.unknown(f"We could not confirm the main heading: {reason}.")
        assert page is not None
        verify = "View the homepage source and search for <h1."
        texts = [" ".join(tag.get_text(" ").split()) for tag in page.soup.find_all("h1")]
        filled = [t for t in texts if t]
        evidence = {"h1": texts[:5]}
        if not filled:
            empty = " (there is an h1 tag, but it is empty)" if texts else ""
            return self.fail(
                f"The homepage has no main heading (h1){empty}.",
                summary_line="The homepage has no main heading (h1) tag.",
                verify=verify,
                evidence=evidence,
            )
        if len(texts) > 1:
            return self.warn(
                f"The homepage has {len(texts)} h1 headings; one is the usual practice.",
                value=str(len(texts)),
                summary_line=f"The homepage has {len(texts)} main (h1) headings instead of one.",
                verify=verify,
                evidence=evidence,
            )
        return self.passed(
            f'The homepage has one main heading: "{filled[0]}".', value=filled[0], verify=verify
        )


@register
class Canonical(Check):
    id = "seo.canonical"
    category = "seo"
    title = "Canonical link"
    severity = Severity.MINOR

    def run(self, snap: SiteSnapshot) -> CheckResult:
        page = snap.homepage
        if reason := unreadable_reason(page):
            return self.unknown(f"We could not confirm the canonical link: {reason}.")
        assert page is not None
        verify = 'View the homepage source and search for rel="canonical".'
        canonical = page.link_rel("canonical")
        if canonical is None:
            return self.fail("The homepage has no canonical link tag.", verify=verify)
        host = (urlsplit(canonical).hostname or "").removeprefix("www.")
        if host != snap.site_key.removeprefix("www."):
            return self.fail(
                f"The homepage canonical link points to another site: {canonical}.",
                value=canonical,
                verify=verify,
            )
        return self.passed(
            f"The homepage canonical link is {canonical}.", value=canonical, verify=verify
        )


@register
class Noindex(Check):
    id = "seo.noindex"
    category = "seo"
    title = "Not hidden from search engines"
    severity = Severity.CRITICAL
    summary_eligible = True

    def run(self, snap: SiteSnapshot) -> CheckResult:
        page = snap.homepage
        # A noindex in the raw HTML or headers is what crawlers read first, so a JS shell
        # can still be judged here.
        if reason := unreadable_reason(page, shell_ok=True):
            return self.unknown(f"We could not confirm the indexing settings: {reason}.")
        assert page is not None
        sources = []
        for name in ("robots", "googlebot"):
            if "noindex" in (page.meta(name) or "").lower():
                sources.append(f'<meta name="{name}">')
        if "noindex" in page.headers.get("x-robots-tag", "").lower():
            sources.append("the X-Robots-Tag header")
        verify = 'View the source for name="robots", and the response headers for X-Robots-Tag.'
        if sources:
            return self.fail(
                f"The homepage asks search engines not to index it ({' and '.join(sources)} "
                "says noindex).",
                summary_line="The homepage tells search engines not to list it (a noindex "
                "setting).",
                verify=verify,
                evidence={"sources": sources},
            )
        return self.passed("The homepage does not ask search engines to skip it.", verify=verify)


@register
class HtmlLang(Check):
    id = "seo.html_lang"
    category = "seo"
    title = "Page language declared"
    severity = Severity.MINOR

    def run(self, snap: SiteSnapshot) -> CheckResult:
        page = snap.homepage
        if reason := unreadable_reason(page, shell_ok=True):  # <html> is sent by the server
            return self.unknown(f"We could not confirm the page language: {reason}.")
        assert page is not None
        verify = 'View the homepage source; the first <html> tag should have lang="...".'
        tag = page.soup.find("html")
        lang = str(tag.get("lang") or "").strip() if tag is not None else ""
        if not lang:
            return self.fail(
                "The homepage does not declare its language (<html lang>).", verify=verify
            )
        return self.passed(
            f'The homepage declares its language as "{lang}".', value=lang, verify=verify
        )
