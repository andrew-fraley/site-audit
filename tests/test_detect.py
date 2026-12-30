"""Challenge-page, JS-shell, and Retry-After detection; Page.visible_text."""

from datetime import timedelta

import pytest
from conftest import FIXED_NOW, FIXTURES

from site_audit.fetch.detect import is_js_shell, looks_like_challenge, retry_after_seconds
from site_audit.page import Page


def html(name: str) -> str:
    return (FIXTURES / "html" / name).read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("headers", "body", "expected"),
    [
        ({}, "<html><head><title>Just a moment...</title></head></html>", True),
        ({}, '<form id="challenge-form" action="/?__cf_chl_f_tk=x">', True),
        ({}, "<title>Attention Required! | Cloudflare</title>", True),
        ({"cf-mitigated": "challenge"}, "", True),
        ({"x-amzn-waf-action": "challenge"}, "", True),  # AWS WAF: HTTP 202, empty body
        ({"x-amzn-waf-action": "captcha"}, "", True),
        ({}, "<p>Our site is protected by Cloudflare and loads fast.</p>", False),
        ({}, html("good.html"), False),
    ],
)
def test_challenge_detection(headers: dict, body: str, expected: bool) -> None:
    assert looks_like_challenge(headers, body) is expected


@pytest.mark.parametrize(
    ("page", "expected"),
    [
        (html("js_shell.html"), True),
        ('<body><div id="app"></div></body>', True),
        ('<html ng-app="x"><body>{{ greeting }}</body></html>', True),
        ("<body><noscript>Please enable JavaScript to view this site.</noscript></body>", True),
        (html("good.html"), False),  # short, but no SPA marker
        ('<body><div id="root">' + "Real server-rendered text. " * 20 + "</div></body>", False),
    ],
)
def test_js_shell_detection(page: str, expected: bool) -> None:
    assert is_js_shell(page) is expected


def test_retry_after_parsing() -> None:
    assert retry_after_seconds("30", FIXED_NOW) == 30.0
    later = (FIXED_NOW + timedelta(seconds=90)).strftime("%a, %d %b %Y %H:%M:%S GMT")
    assert retry_after_seconds(later, FIXED_NOW) == 90.0
    assert retry_after_seconds(None, FIXED_NOW) is None
    assert retry_after_seconds("soon", FIXED_NOW) is None


def test_visible_text_skips_scripts_styles_and_hidden() -> None:
    page = Page(
        url="",
        status=200,
        html="<head><title>T</title><style>p{}</style></head><body><script>var x</script>"
        '<p>Shown</p><p hidden>Gone</p><div style="display: none">Gone</div>'
        "<noscript>Gone</noscript></body>",
    )
    assert page.visible_text == "Shown"


def test_page_links_images_and_link_rel() -> None:
    page = Page(
        url="https://example-accounting.com/",
        status=200,
        html=(FIXTURES / "html" / "full_seo.html").read_text(),
    )
    assert page.links() == [
        ("https://example-accounting.com/contact", "Contact us"),
        ("https://www.facebook.com/x", "Facebook"),
    ]
    assert len(page.images()) == 3
    assert page.link_rel("canonical") == "https://example-accounting.com/"
    assert page.link_rel("icon") is None
