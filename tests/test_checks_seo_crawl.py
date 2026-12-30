"""seo.robots_txt and seo.sitemap: pass, fail, and unknown cases."""

from snap_helpers import SITE, fetched, healthy

from site_audit.checks.seo_crawl import RobotsTxt, Sitemap
from site_audit.models import Status

ROBOTS, SITEMAP = f"https://{SITE}/robots.txt", f"https://{SITE}/sitemap.xml"
URLSET = '<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><url><loc>https://example-accounting.com/</loc></url></urlset>'


def robots(status: int | None, body: str | None = None, **kw):
    hops = [(ROBOTS, status)] if status is not None else []
    return healthy(robots_fetch=fetched(ROBOTS, *hops, **kw), robots_txt=body)


def sitemap(status: int | None, body: str | None = None, **kw):
    hops = [(SITEMAP, status)] if status is not None else []
    return healthy(sitemap_fetch=fetched(SITEMAP, *hops, **kw), sitemap=body)


def test_robots_txt() -> None:
    assert RobotsTxt().run(robots(200, "User-agent: *\nDisallow: /admin")).status is Status.PASS
    assert RobotsTxt().run(robots(200, "User-agent: *\nDisallow: /")).status is Status.FAIL
    assert RobotsTxt().run(robots(404)).status is Status.FAIL
    assert RobotsTxt().run(robots(None, error="timeout")).status is Status.UNKNOWN
    assert RobotsTxt().run(robots(503)).status is Status.UNKNOWN
    assert RobotsTxt().run(healthy()).status is Status.UNKNOWN  # never requested


def test_sitemap() -> None:
    assert Sitemap().run(sitemap(200, URLSET)).status is Status.PASS
    index = '<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"></sitemapindex>'
    assert Sitemap().run(sitemap(200, index)).status is Status.PASS
    assert Sitemap().run(sitemap(404)).status is Status.FAIL
    soft_404 = sitemap(200, "<html><body>Page not found</body></html>")
    assert Sitemap().run(soft_404).status is Status.FAIL
    assert Sitemap().run(sitemap(None, error="connect")).status is Status.UNKNOWN
    assert Sitemap().run(healthy()).status is Status.UNKNOWN


def test_truncated_sitemap_is_unknown_not_broken() -> None:
    cut = sitemap(200, URLSET[:120], truncated=True)
    assert Sitemap().run(cut).status is Status.UNKNOWN


def test_xml_entities_are_not_expanded() -> None:
    bomb = (
        '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaaaaaaaa">'
        '<!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">]><urlset>&b;</urlset>'
    )
    assert Sitemap().run(sitemap(200, bomb)).status is Status.PASS  # read, not expanded
