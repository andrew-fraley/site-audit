"""URL normalization table (SPEC 4.3, BUILD_GUIDE M1: at least 40 messy URLs)."""

import pytest

from site_audit.urls import InvalidUrl, matches_entry, normalize_url, site_key_for

# (raw cell, expected url_norm, expected site_key)
VALID = [
    ("example.com", "https://example.com/", "example.com"),
    ("www.example.com", "https://www.example.com/", "example.com"),
    ("http://example.com", "http://example.com/", "example.com"),
    ("https://example.com/", "https://example.com/", "example.com"),
    ("  https://example.com/  ", "https://example.com/", "example.com"),
    ('"https://example.com/"', "https://example.com/", "example.com"),
    ("'example.com'", "https://example.com/", "example.com"),
    ("https://example.com/);", "https://example.com/", "example.com"),
    ("example.com.", "https://example.com/", "example.com"),
    ("example.com,", "https://example.com/", "example.com"),
    ("(example.com)", "https://example.com/", "example.com"),
    ("example.com; other.com", "https://example.com/", "example.com"),
    ("example.com, other.com", "https://example.com/", "example.com"),
    ("example.com | other.com", "https://example.com/", "example.com"),
    ("example.com other.com", "https://example.com/", "example.com"),
    ("HTTPS://WWW.EXAMPLE.COM/", "https://www.example.com/", "example.com"),
    ("https://Example.com/About-Us", "https://example.com/About-Us", "example.com"),
    ("https://example.com/#top", "https://example.com/", "example.com"),
    ("https://example.com/p?utm_source=g&utm_medium=x", "https://example.com/p", "example.com"),
    ("https://example.com/?gclid=abc", "https://example.com/", "example.com"),
    ("https://example.com/?fbclid=abc&id=7", "https://example.com/?id=7", "example.com"),
    ("https://example.com/?MSCLKID=1&UTM_Campaign=x", "https://example.com/", "example.com"),
    (
        "https://www.hrblock.com/o/1/?otppartnerid=9&campaignid=pw&utm_medium=local",
        "https://www.hrblock.com/o/1/",
        "hrblock.com",
    ),
    ("https://example.com/?q=a+b&page=2", "https://example.com/?q=a+b&page=2", "example.com"),
    ("https://example.com/contact", "https://example.com/contact", "example.com"),
    ("example.com/locations/rome-ga", "https://example.com/locations/rome-ga", "example.com"),
    ("https://shop.example.com/", "https://shop.example.com/", "shop.example.com"),
    ("https://www.shop.example.com/", "https://www.shop.example.com/", "shop.example.com"),
    ("https://example.co.uk/", "https://example.co.uk/", "example.co.uk"),
    ("https://bücher.de/", "https://xn--bcher-kva.de/", "xn--bcher-kva.de"),
    ("https://example.com:443/", "https://example.com/", "example.com"),
    ("http://example.com:80/", "http://example.com/", "example.com"),
    ("https://example.com:8443/", "https://example.com:8443/", "example.com"),
    ("//example.com/", "https://example.com/", "example.com"),
    ("https://town-example.us/", "https://town-example.us/", "town-example.us"),
    ("https://www.facebook.com/somebiz", "https://www.facebook.com/somebiz", "facebook.com"),
    ("https://www.yelp.com/biz/some-biz", "https://www.yelp.com/biz/some-biz", "yelp.com"),
    ("https://www.rome.ga.gov/", "https://www.rome.ga.gov/", "rome.ga.gov"),
    ("https://my-biz.example.com/", "https://my-biz.example.com/", "my-biz.example.com"),
]

# (raw cell, a word the reason must contain)
INVALID = [
    ("mailto:info@example.com", "mailto"),
    ("tel:+17065550100", "tel"),
    ("info@example.com", "email"),
    ("https://info@example.com/", "@"),
    ("ftp://example.com/", "scheme"),
    ("http://192.168.1.10/", "IP"),
    ("10.0.0.1", "IP"),
    ("http://[::1]/", "IP"),
    ("http://localhost:8000/", "localhost"),
    ("intranet", "single-label"),
    ("https://exa mple.com/", "single-label"),
    ("https://exa$mple.com/", "invalid characters"),
    ("https://example.com:99999/", "port"),
    ("   ", "blank"),
    (");", "blank"),
]


@pytest.mark.parametrize(("raw", "url_norm", "site_key"), VALID)
def test_valid_urls(raw: str, url_norm: str, site_key: str) -> None:
    result = normalize_url(raw)
    assert result.url_norm == url_norm
    assert result.site_key == site_key


@pytest.mark.parametrize(("raw", "reason"), INVALID)
def test_invalid_urls(raw: str, reason: str) -> None:
    with pytest.raises(InvalidUrl, match=reason):
        normalize_url(raw)


def test_table_size_meets_build_guide() -> None:
    assert len(VALID) + len(INVALID) >= 40


def test_deep_link_audits_the_homepage() -> None:
    result = normalize_url("http://www.example.com/locations/rome?utm_source=x")
    assert result.homepage == "http://www.example.com/"
    assert result.url_norm == "http://www.example.com/locations/rome"


def test_site_key_keeps_bare_www_domain() -> None:
    assert site_key_for("www.com") == "www.com"


@pytest.mark.parametrize(
    ("host", "path", "entry", "expected"),
    [
        ("facebook.com", "/biz", "facebook.com", True),
        ("m.facebook.com", "/biz", "facebook.com", True),
        ("notfacebook.com", "/", "facebook.com", False),
        ("tax.county.gov", "/", ".gov", True),
        ("gov.example.com", "/", ".gov", False),
        ("www.google.com", "/maps/place/x", "google.com/maps", True),
        ("www.google.com", "/search", "google.com/maps", False),
    ],
)
def test_matches_entry(host: str, path: str, entry: str, expected: bool) -> None:
    assert matches_entry(host, path, entry) is expected
