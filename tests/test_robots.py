"""robots.txt parsing and RFC 9309 matching."""

import pytest

from site_audit.fetch.robots import parse_robots

BODY = """
# comment
User-agent: *
Disallow: /private
Allow: /private/ok
Disallow: /*.pdf$
Disallow: /search?
Sitemap: https://example.com/sitemap.xml

User-agent: other-bot
Disallow: /
"""


@pytest.mark.parametrize(
    ("path", "allowed"),
    [
        ("/", True),
        ("/private", False),
        ("/private/page", False),
        ("/private/ok/page", True),  # longer Allow beats shorter Disallow
        ("/files/a.pdf", False),  # * and $ wildcards
        ("/files/a.pdf?x=1", True),  # $ anchors the end
        ("/search?q=tax", False),
        ("/robots.txt", True),
    ],
)
def test_star_group_rules(path: str, allowed: bool) -> None:
    assert parse_robots(200, BODY).allows(f"https://example.com{path}") is allowed


def test_sitemaps_collected() -> None:
    assert parse_robots(200, BODY).sitemaps == ["https://example.com/sitemap.xml"]


def test_specific_group_overrides_star() -> None:
    body = "User-agent: *\nDisallow: /\n\nUser-agent: Site-Audit\nAllow: /\n"
    assert parse_robots(200, body).allows("https://example.com/")


def test_our_group_disallowing_root() -> None:
    body = "User-agent: *\nAllow: /\n\nUser-agent: site-audit\nDisallow: /\n"
    assert not parse_robots(200, body).allows("https://example.com/")


def test_tie_goes_to_allow_and_empty_disallow_allows_all() -> None:
    assert parse_robots(200, "User-agent: *\nDisallow: /a\nAllow: /a\n").allows("https://x.com/a")
    assert parse_robots(200, "User-agent: *\nDisallow:\n").allows("https://x.com/anything")


def test_agents_listed_together_share_a_group() -> None:
    body = "User-agent: a\nUser-agent: site-audit\nDisallow: /x\n"
    assert not parse_robots(200, body).allows("https://x.com/x")


@pytest.mark.parametrize(
    ("status", "allowed"), [(404, True), (403, True), (500, True), (503, True), (None, False)]
)
def test_status_rules(status: int | None, allowed: bool) -> None:
    assert parse_robots(status, "User-agent: *\nDisallow: /").allows("https://x.com/") is allowed
