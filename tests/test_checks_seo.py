"""seo.title: pass, warn, fail, and unknown cases (other SEO checks arrive in M5)."""

import pytest
from conftest import make_snapshot

from site_audit.checks.seo import Title
from site_audit.models import Status


@pytest.mark.parametrize(
    ("html_file", "status", "value"),
    [
        ("good.html", Status.PASS, "Example Accounting LLC | Tax Help in Rome, GA"),
        ("long_title.html", Status.WARN, None),
        ("bare.html", Status.FAIL, None),
        ("placeholder.html", Status.FAIL, "Home"),  # generic, whitespace trimmed
    ],
)
def test_title(html_file: str, status: Status, value: str | None) -> None:
    result = Title().run(make_snapshot(html_file))
    assert result.status is status
    if value:
        assert result.value == value


def test_short_title_warns() -> None:
    snap = make_snapshot("good.html")
    assert snap.homepage is not None
    snap.homepage.html = "<title>Rome CPA</title>"
    result = Title().run(snap)
    assert result.status is Status.WARN
    assert "8 characters" in result.finding


def test_title_unknown_on_unrendered_shell() -> None:
    result = Title().run(make_snapshot("js_shell.html", is_unrendered_shell=True))
    assert result.status is Status.UNKNOWN


def test_title_unknown_when_not_fetched() -> None:
    assert Title().run(make_snapshot(None)).status is Status.UNKNOWN


# --- M5: the rest of the <head> and heading checks -------------------------------

from snap_helpers import healthy  # noqa: E402

from site_audit.checks.seo import H1, Canonical, HtmlLang, MetaDescription, Noindex  # noqa: E402


def with_html(html: str, **page_fields) -> object:
    snap = healthy("full_seo.html")
    assert snap.homepage is not None
    snap.homepage.html = html
    for key, value in page_fields.items():
        setattr(snap.homepage, key, value)
    return snap


def _shell():
    snap = healthy("js_shell.html")
    assert snap.homepage is not None
    snap.homepage.is_unrendered_shell = True
    return snap


def test_meta_description() -> None:
    assert MetaDescription().run(healthy("full_seo.html")).status is Status.PASS
    assert MetaDescription().run(healthy("bare.html")).status is Status.FAIL
    short = with_html('<meta name="description" content="Tax help.">')
    assert MetaDescription().run(short).status is Status.WARN
    assert MetaDescription().run(_shell()).status is Status.UNKNOWN


def test_h1() -> None:
    assert H1().run(healthy("full_seo.html")).status is Status.PASS
    assert H1().run(healthy("bare.html")).status is Status.FAIL
    assert H1().run(with_html("<h1>  </h1>")).status is Status.FAIL
    assert H1().run(with_html("<h1>A</h1><h1>B</h1>")).status is Status.WARN
    assert H1().run(_shell()).status is Status.UNKNOWN


def test_canonical() -> None:
    assert Canonical().run(healthy("full_seo.html")).status is Status.PASS
    www = with_html('<link rel="canonical" href="https://www.example-accounting.com/">')
    assert Canonical().run(www).status is Status.PASS  # www twin is the same site
    relative = with_html('<link rel="canonical" href="/">')
    assert Canonical().run(relative).status is Status.PASS
    other = with_html('<link rel="canonical" href="https://template-vendor.example/">')
    assert Canonical().run(other).status is Status.FAIL
    assert Canonical().run(healthy("bare.html")).status is Status.FAIL
    assert Canonical().run(_shell()).status is Status.UNKNOWN


@pytest.mark.parametrize(
    ("html", "headers", "status"),
    [
        ('<meta name="robots" content="index, follow">', {}, Status.PASS),
        ('<meta name="robots" content="NOINDEX, nofollow">', {}, Status.FAIL),
        ('<meta name="googlebot" content="noindex">', {}, Status.FAIL),
        ("<p>x</p>", {"x-robots-tag": "noindex"}, Status.FAIL),
        ("<p>x</p>", {"x-robots-tag": "googlebot: noindex, nofollow"}, Status.FAIL),
    ],
)
def test_noindex_meta_and_header_forms(html: str, headers: dict, status: Status) -> None:
    assert Noindex().run(with_html(html, headers=headers)).status is status


def test_noindex_on_shell_still_judged_and_unknown_when_unfetched() -> None:
    assert Noindex().run(_shell()).status is Status.PASS
    assert Noindex().run(healthy(homepage=None)).status is Status.UNKNOWN


def test_html_lang() -> None:
    assert HtmlLang().run(healthy("full_seo.html")).value == "en"
    assert HtmlLang().run(healthy("bare.html")).status is Status.FAIL
    assert HtmlLang().run(with_html('<html lang=" "><p>x</p></html>')).status is Status.FAIL
