"""robots.txt and sitemap checks (SPEC 9, category "seo")."""

from lxml import etree

from site_audit.checks import Check, register
from site_audit.fetch.robots import parse_robots
from site_audit.models import CheckResult, Fetched, Severity, SiteSnapshot

_SITEMAP_ROOTS = ("urlset", "sitemapindex")
# Never resolve entities or touch the network while parsing someone else's XML.
_SAFE_XML = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=False)


def _missing(fetched: Fetched | None) -> bool:
    return fetched is not None and fetched.status is not None and 400 <= fetched.status < 500


def _readable(fetched: Fetched | None) -> bool:
    return (
        fetched is not None
        and fetched.status is not None
        and not fetched.blocked
        and 200 <= fetched.status < 300
    )


@register
class RobotsTxt(Check):
    id = "seo.robots_txt"
    category = "seo"
    title = "robots.txt"
    severity = Severity.MINOR

    def run(self, snap: SiteSnapshot) -> CheckResult:
        fetched = snap.robots_fetch
        verify = f"Open https://{snap.site_key}/robots.txt in a browser."
        if _missing(fetched):
            return self.fail(
                f"The site has no robots.txt file (HTTP {fetched.status}).", verify=verify
            )
        if not _readable(fetched) or snap.robots_txt is None:
            return self.unknown("We could not confirm the robots.txt file: it was not read.")
        rules = parse_robots(200, snap.robots_txt)
        if not rules.allows(f"https://{snap.site_key}/", agent="*"):
            return self.fail(
                "The robots.txt file blocks all crawlers from the whole site (Disallow: /).",
                verify=verify,
            )
        return self.passed("The site has a robots.txt file that allows crawling.", verify=verify)


@register
class Sitemap(Check):
    id = "seo.sitemap"
    category = "seo"
    title = "XML sitemap"
    severity = Severity.MINOR

    def run(self, snap: SiteSnapshot) -> CheckResult:
        fetched = snap.sitemap_fetch
        if fetched is None:
            return self.unknown("We could not confirm a sitemap: it was not requested.")
        verify = f"Open {fetched.url} in a browser."
        if _missing(fetched):
            return self.fail(
                f"No XML sitemap was found (we looked at {fetched.url}, HTTP {fetched.status}).",
                summary_line="We did not find an XML sitemap (the file that lists a site's pages "
                "for search engines).",
                verify=verify,
            )
        if not _readable(fetched) or snap.sitemap is None:
            return self.unknown("We could not confirm the sitemap: it was not read.")
        root = _root_name(snap.sitemap)
        if root in _SITEMAP_ROOTS:
            return self.passed(
                f"The site has an XML sitemap at {fetched.url}.",
                summary_line="the site has an XML sitemap",
                verify=verify,
            )
        if fetched.truncated:  # too large to read in full; never call that broken
            return self.unknown(
                f"We could not confirm the sitemap at {fetched.url}: it is too "
                "large to read in full."
            )
        return self.fail(
            f"{fetched.url} answers, but it is not a valid XML sitemap.",
            summary_line="The sitemap address answers, but the file is not a valid XML sitemap.",
            verify=verify,
            evidence={"root": root},
        )


def _root_name(text: str) -> str | None:
    """Local name of the XML root element, or None if the text is not well-formed XML."""
    try:
        root = etree.fromstring(text.strip().encode("utf-8"), parser=_SAFE_XML)
    except etree.XMLSyntaxError:
        return None
    return etree.QName(root).localname
