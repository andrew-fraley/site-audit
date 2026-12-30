"""tech.platform and tech.analytics against small fingerprint fixtures."""

import pytest
from snap_helpers import healthy

from site_audit.checks.tech import Analytics, Platform
from site_audit.models import Status


def home(html: str, headers: dict | None = None):
    snap = healthy("good.html")
    assert snap.homepage is not None
    snap.homepage.html, snap.homepage.headers = html, headers or {}
    return snap


@pytest.mark.parametrize(
    ("html", "headers", "platform"),
    [
        ('<link rel="stylesheet" href="/wp-content/themes/x/style.css">', {}, "WordPress"),
        ('<meta name="generator" content="WordPress 6.6">', {}, "WordPress"),
        ('<img src="https://static.wixstatic.com/media/a.jpg">', {}, "Wix"),
        ("<p>x</p>", {"x-wix-request-id": "abc"}, "Wix"),
        ('<link href="https://static1.squarespace.com/static/x.css">', {}, "Squarespace"),
        ('<img src="https://img1.wsimg.com/isteam/ip/a.jpg">', {}, "GoDaddy"),
        ('<script src="https://cdn2.editmysite.com/js/site.js"></script>', {}, "Weebly"),
        ('<script src="https://cdn.shopify.com/s/files/x.js"></script>', {}, "Shopify"),
        ('<html data-wf-site="123"><p>x</p></html>', {}, "Webflow"),
        ('<meta name="generator" content="Joomla! - Open Source">', {}, "Joomla"),
        (
            '<script type="application/json" data-drupal-selector="drupal-settings-json">',
            {},
            "Drupal",
        ),
        ("<p>Hand-written site</p>", {}, "custom/unknown"),
    ],
)
def test_platform(html: str, headers: dict, platform: str) -> None:
    result = Platform().run(home(html, headers))
    assert (result.status, result.value) == (Status.INFO, platform)


def test_analytics() -> None:
    page = (
        '<script async src="https://www.googletagmanager.com/gtag/js?id=G-ABC123"></script>'
        "<script>fbq('init', '1');</script>"
    )
    assert Analytics().run(home(page)).value == "Google Analytics 4, Meta Pixel"
    assert Analytics().run(home("<p>x</p>")).value == "none"
    assert Analytics().run(healthy(homepage=None)).status is Status.UNKNOWN
