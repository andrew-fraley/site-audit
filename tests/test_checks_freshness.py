"""freshness.copyright_year and freshness.broken_links."""

import pytest
from snap_helpers import healthy

from site_audit.checks.freshness import BrokenLinks, CopyrightYear
from site_audit.models import LinkProbe, Severity, Status


def home(html: str):
    snap = healthy("good.html")
    assert snap.homepage is not None
    snap.homepage.html = html
    return snap


@pytest.mark.parametrize(
    ("footer", "status", "value"),
    [
        ("© 2026 Example LLC", Status.PASS, "2026"),
        ("Copyright © 2025 Example LLC", Status.PASS, "2025"),
        ("© 2019-2026 Example LLC. All rights reserved.", Status.PASS, "2026"),
        ("© 2022 Example LLC", Status.FAIL, "2022"),
        ("2019 © Example LLC", Status.FAIL, "2019"),
        ("Copyright Example LLC", Status.NA, None),  # no year; "Since 2004" is not it
        ("© Example LLC 2023", Status.FAIL, "2023"),
        ("© Example LLC. Founded 1998.", Status.NA, None),
        ("© Example Accounting | Est. 2001", Status.NA, None),
        ("Example LLC, Rome GA", Status.NA, None),  # no notice at all
    ],
)
def test_copyright_year(footer: str, status: Status, value: str | None) -> None:
    result = CopyrightYear().run(home(f"<main>Since 2004.</main><footer>{footer}</footer>"))
    assert (result.status, result.value) == (status, value)


def test_copyright_uses_the_last_notice_and_unknown_on_shell() -> None:
    page = "<p>© 2015 photo by someone</p><footer>© 2026 Example LLC</footer>"
    assert CopyrightYear().run(home(page)).value == "2026"
    shell = home('<div id="root"></div>')
    assert shell.homepage is not None
    shell.homepage.is_unrendered_shell = True
    assert CopyrightYear().run(shell).status is Status.UNKNOWN


def probe(url: str, status: int | None, error: str | None = None) -> LinkProbe:
    return LinkProbe(url, True, status, error, retried=status in (404, 410) or error == "dns")


def test_broken_links() -> None:
    ok = [probe("https://a/1", 200), probe("https://a/2", 301)]
    assert BrokenLinks().run(healthy(link_probes=ok)).status is Status.PASS
    one = ok + [probe("https://a/gone", 404)]
    result = BrokenLinks().run(healthy(link_probes=one))
    assert (result.status, result.severity, result.value) == (Status.FAIL, Severity.MINOR, "1 of 3")
    assert (result.summary_line or "").startswith("1 link on the homepage leads to")  # no "(s)"
    three = ok + [
        probe("https://a/x", 404),
        probe("https://a/y", 410),
        probe("https://b/", None, "dns"),
    ]
    assert BrokenLinks().run(healthy(link_probes=three)).severity is Severity.MAJOR


def test_unclear_answers_are_not_broken() -> None:
    unclear = [
        probe("https://a/1", 403),
        probe("https://a/2", None, "timeout"),
        probe("https://a/3", None, "robots_disallowed"),
    ]
    result = BrokenLinks().run(healthy(link_probes=unclear))
    assert result.status is Status.PASS and result.value == "0 of 1"  # only the 403 answered
    assert BrokenLinks().run(healthy(link_probes=unclear[1:])).status is Status.UNKNOWN
    assert BrokenLinks().run(healthy(link_probes=None)).status is Status.UNKNOWN
    assert BrokenLinks().run(healthy(link_probes=[])).status is Status.NA


def test_only_own_links_are_judged() -> None:
    external_404 = LinkProbe("https://tax.example.gov/", False, 404, retried=True)
    cloudflare = probe("https://a/cdn-cgi/l/email-protection", 404)  # works in a browser
    result = BrokenLinks().run(healthy(link_probes=[probe("https://a/1", 200), external_404]))
    assert result.status is Status.PASS and result.value == "0 of 1"
    assert BrokenLinks().run(healthy(link_probes=[external_404])).status is Status.NA
    with_cf = [probe("https://a/1", 200), cloudflare]
    assert BrokenLinks().run(healthy(link_probes=with_cf)).status is Status.PASS


def test_plural_words() -> None:
    from site_audit.checks import plural

    assert [plural(n, "link") for n in (0, 1, 2)] == ["0 links", "1 link", "2 links"]
