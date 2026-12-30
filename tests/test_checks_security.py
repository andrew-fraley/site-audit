"""security.* checks: pass, warn, fail, na, and unknown cases."""

import pytest
from snap_helpers import SITE, bad_tls, fetched, healthy, valid_tls

from site_audit.checks.security import (
    HttpsWorks,
    HttpToHttps,
    RedirectChain,
    WwwConsistency,
)
from site_audit.checks.security_page import Hsts, MixedContent
from site_audit.checks.security_tls import CertExpiry, CertValid
from site_audit.models import Confidence, Status, TlsError, TlsInfo
from site_audit.page import Page

HTTPS, HTTP = f"https://{SITE}/", f"http://{SITE}/"


def test_https_works() -> None:
    assert HttpsWorks().run(healthy()).status is Status.PASS
    tls_error = healthy(https=fetched(HTTPS, error="tls"))
    assert HttpsWorks().run(tls_error).status is Status.FAIL
    back_to_http = healthy(https=fetched(HTTPS, (HTTPS, 301), (HTTP, 200)))
    assert "back to an unencrypted" in HttpsWorks().run(back_to_http).finding
    timeout = HttpsWorks().run(healthy(https=fetched(HTTPS, error="timeout")))
    assert (timeout.status, timeout.confidence) == (Status.FAIL, Confidence.MEDIUM)
    blocked = healthy(https=fetched(HTTPS, (HTTPS, 403), blocked=True))
    assert HttpsWorks().run(blocked).status is Status.UNKNOWN
    assert HttpsWorks().run(healthy(https=None)).status is Status.UNKNOWN


def test_https_error_page_is_not_a_working_https() -> None:
    # Seen in the real batch: https answered with a host's 404 page while http served the
    # site. "Loads over HTTPS" was a false pass.
    error_page = HttpsWorks().run(healthy(https=fetched(HTTPS, (HTTPS, 404))))
    assert error_page.status is Status.FAIL
    assert "error page (HTTP 404)" in error_page.finding
    refused = HttpsWorks().run(healthy(https=fetched(HTTPS, (HTTPS, 401))))
    assert refused.status is Status.UNKNOWN  # may refuse only automated requests


@pytest.mark.parametrize(
    ("tls", "status"),
    [
        (valid_tls(), Status.PASS),
        (bad_tls(TlsError.EXPIRED), Status.FAIL),
        (bad_tls(TlsError.HOSTNAME_MISMATCH), Status.FAIL),
        (bad_tls(TlsError.SELF_SIGNED), Status.FAIL),
        (bad_tls(TlsError.INCOMPLETE_CHAIN), Status.WARN),
        (TlsInfo(valid=None, error_kind=TlsError.CONNECT_FAILED), Status.UNKNOWN),
        (None, Status.UNKNOWN),
    ],
)
def test_cert_valid(tls: TlsInfo | None, status: Status) -> None:
    result = CertValid().run(healthy(tls=tls))
    assert result.status is status
    if tls is not None and tls.error_kind is TlsError.INCOMPLETE_CHAIN:
        assert result.confidence is Confidence.MEDIUM


@pytest.mark.parametrize(
    ("tls", "status"),
    [
        (valid_tls(90), Status.PASS),
        (valid_tls(31), Status.PASS),
        (valid_tls(30), Status.WARN),
        (valid_tls(14), Status.FAIL),
        (bad_tls(TlsError.EXPIRED), Status.NA),
        (None, Status.UNKNOWN),
    ],
)
def test_cert_expiry(tls: TlsInfo | None, status: Status) -> None:
    assert CertExpiry().run(healthy(tls=tls)).status is status


def test_http_to_https() -> None:
    assert HttpToHttps().run(healthy()).status is Status.PASS
    stays = healthy(http=fetched(HTTP, (HTTP, 200)))
    assert HttpToHttps().run(stays).status is Status.FAIL
    temporary = healthy(http=fetched(HTTP, (HTTP, 302), (HTTPS, 200)))
    assert HttpToHttps().run(temporary).status is Status.WARN
    assert HttpToHttps().run(healthy(http=fetched(HTTP, error="connect"))).status is Status.UNKNOWN


def test_www_consistency() -> None:
    assert WwwConsistency().run(healthy()).status is Status.PASS
    split = healthy(www=fetched(f"https://www.{SITE}/", (f"https://www.{SITE}/", 200)))
    assert WwwConsistency().run(split).status is Status.WARN
    dead = healthy(www=fetched(f"https://www.{SITE}/", error="dns"))
    assert WwwConsistency().run(dead).status is Status.FAIL
    assert WwwConsistency().run(healthy(www=None)).status is Status.NA


def test_redirect_chain() -> None:
    assert RedirectChain().run(healthy()).value == "1"
    hops = [(HTTP, 301), (f"http://www.{SITE}/", 301), (f"https://www.{SITE}/", 301), (HTTPS, 200)]
    long = RedirectChain().run(healthy(http=fetched(HTTP, *hops)))
    assert (long.status, long.value) == (Status.WARN, "3")
    assert RedirectChain().run(healthy(http=None)).status is Status.UNKNOWN


def test_mixed_content() -> None:
    assert MixedContent().run(healthy()).status is Status.PASS
    snap = healthy()
    assert snap.homepage is not None
    snap.homepage.html = (
        '<img src="http://cdn.example.com/a.png">'
        '<link rel="stylesheet" href="http://cdn.example.com/s.css">'
        '<a href="http://other.example.com/">plain links are fine</a>'
    )
    result = MixedContent().run(snap)
    assert (result.status, result.value) == (Status.FAIL, "2")
    http_page = healthy(homepage=Page(url=HTTP, status=200, html="<p>x</p>"))
    assert MixedContent().run(http_page).status is Status.NA
    assert MixedContent().run(healthy(homepage=None)).status is Status.UNKNOWN


def test_hsts() -> None:
    assert Hsts().run(healthy()).status is Status.PASS
    snap = healthy()
    assert snap.homepage is not None
    snap.homepage.headers = {}
    assert Hsts().run(snap).status is Status.FAIL
    assert Hsts().run(healthy(homepage=None)).status is Status.UNKNOWN


def test_http_error_page_is_named_as_such_and_never_emailed() -> None:
    result = HttpToHttps().run(healthy(http=fetched(HTTP, (HTTP, 404))))
    assert result.status is Status.FAIL and "error page (HTTP 404)" in result.finding
    assert not result.summary_eligible  # browsers upgrade to https on their own (G4)


def test_https_error_page_on_a_location_blocked_site_is_unknown() -> None:
    from site_audit.models import RunStatus

    snap = healthy(https=fetched(HTTPS, (HTTPS, 404)), run_status=RunStatus.BLOCKED)
    assert HttpsWorks().run(snap).status is Status.UNKNOWN


def test_tls_failures_on_a_blocked_site_are_unknown() -> None:
    # A geo-blocked site can show us a different certificate than its visitors see.
    from site_audit.models import RunStatus

    blocked = {"run_status": RunStatus.BLOCKED}
    tls_error = healthy(https=fetched(HTTPS, error="tls"), **blocked)
    assert HttpsWorks().run(tls_error).status is Status.UNKNOWN
    for kind in (TlsError.HOSTNAME_MISMATCH, TlsError.INCOMPLETE_CHAIN):
        snap = healthy(tls=bad_tls(kind), **blocked)
        assert CertValid().run(snap).status is Status.UNKNOWN
        assert CertExpiry().run(snap).status is Status.UNKNOWN
    # A good result is still a fact, even from a blocked location.
    assert CertValid().run(healthy(tls=valid_tls(), **blocked)).status is Status.PASS
