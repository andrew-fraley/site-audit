"""seo.open_graph, structured_data, image_alt, thin_content."""

from snap_helpers import healthy

from site_audit.checks.seo_content import ImageAlt, OpenGraph, StructuredData, ThinContent
from site_audit.models import Status


def page(html: str):
    snap = healthy("full_seo.html")
    assert snap.homepage is not None
    snap.homepage.html = html
    return snap


def shell():
    snap = healthy("js_shell.html")
    assert snap.homepage is not None
    snap.homepage.is_unrendered_shell = True
    return snap


def test_open_graph() -> None:
    assert OpenGraph().run(healthy("full_seo.html")).status is Status.PASS
    assert OpenGraph().run(page('<meta property="og:title" content="x">')).status is Status.WARN
    assert OpenGraph().run(healthy("bare.html")).status is Status.FAIL
    assert OpenGraph().run(shell()).status is Status.UNKNOWN


def test_structured_data() -> None:
    result = StructuredData().run(healthy("full_seo.html"))
    assert (result.status, result.value) == (Status.PASS, "accountingservice")
    microdata = page('<div itemscope itemtype="https://schema.org/Plumber">x</div>')
    assert StructuredData().run(microdata).status is Status.PASS
    org_only = page('<script type="application/ld+json">{"@type": "Organization"}</script>')
    assert StructuredData().run(org_only).status is Status.WARN
    broken = page('<script type="application/ld+json">{"@type": "LocalBusiness",}</script>')
    assert StructuredData().run(broken).status is Status.FAIL
    assert StructuredData().run(healthy("bare.html")).status is Status.FAIL
    assert StructuredData().run(shell()).status is Status.UNKNOWN


def test_image_alt() -> None:
    result = ImageAlt().run(healthy("full_seo.html"))  # pixel ignored; alt="" counts
    assert (result.status, result.value) == (Status.PASS, "0 of 2")
    mostly_missing = page('<img src="a.jpg"><img src="b.jpg"><img src="c.jpg" alt="c">')
    assert ImageAlt().run(mostly_missing).status is Status.FAIL
    assert ImageAlt().run(healthy("bare.html")).status is Status.NA
    assert ImageAlt().run(shell()).status is Status.UNKNOWN


def test_thin_content() -> None:
    assert ThinContent().run(healthy("full_seo.html")).status is Status.PASS
    result = ThinContent().run(healthy("good.html"))
    assert result.status is Status.FAIL and result.confidence.value == "low"
    assert ThinContent().run(shell()).status is Status.UNKNOWN
