"""reach.* checks: pass, fail, and unknown cases."""

import pytest
from snap_helpers import healthy

from site_audit.checks.reach import HttpStatus, LiveSite, Reachable, Ttfb
from site_audit.models import RunStatus, Status


def test_reachable() -> None:
    assert Reachable().run(healthy()).status is Status.PASS
    down = healthy(run_status=RunStatus.UNREACHABLE, connection_failed_twice=True)
    result = Reachable().run(down)
    assert result.status is Status.FAIL
    assert "on Nov 18, 2026" in result.finding  # unreachable claims are always dated
    assert "could not reach" in result.finding
    assert Reachable().run(healthy(run_status=RunStatus.BLOCKED)).status is Status.UNKNOWN
    assert Reachable().run(healthy(final_url=None)).status is Status.UNKNOWN


def test_dead_site_says_error_page_never_could_not_reach() -> None:
    # Unreachable by the dead-site rule: the server answered, so "could not reach" is false.
    result = Reachable().run(healthy(run_status=RunStatus.UNREACHABLE))
    assert result.status is Status.FAIL
    assert "error page instead of the website on Nov 18, 2026" in result.finding
    assert "could not reach" not in result.finding
    assert result.summary_line and "error page" in result.summary_line


def test_http_status() -> None:
    assert HttpStatus().run(healthy()).status is Status.PASS
    snap = healthy()
    assert snap.homepage is not None
    snap.homepage.status = 404
    result = HttpStatus().run(snap)
    assert (result.status, result.value) == (Status.FAIL, "404")
    assert HttpStatus().run(healthy(homepage=None)).status is Status.UNKNOWN


@pytest.mark.parametrize(
    ("html_file", "status"),
    [
        ("good.html", Status.PASS),
        ("long_with_coming_soon.html", Status.PASS),  # a passing mention on a real page
        ("parked.html", Status.FAIL),
        ("nginx_default.html", Status.FAIL),
        ("coming_soon.html", Status.FAIL),
    ],
)
def test_live_site(html_file: str, status: Status) -> None:
    assert LiveSite().run(healthy(html_file)).status is status


def test_live_site_unknown_for_unreadable_pages() -> None:
    assert LiveSite().run(healthy(homepage=None)).status is Status.UNKNOWN
    shell = healthy("js_shell.html")
    assert shell.homepage is not None
    shell.homepage.is_unrendered_shell = True
    assert LiveSite().run(shell).status is Status.UNKNOWN


def test_ttfb_is_info_only() -> None:
    result = Ttfb().run(healthy())
    assert (result.status, result.value) == (Status.INFO, "180 ms")
    assert "not representative" in result.finding
    assert Ttfb().run(healthy(https=None, http=None)).status is Status.UNKNOWN


def test_status_of_a_location_blocked_homepage_is_unknown() -> None:
    snap = healthy(run_status=RunStatus.BLOCKED)
    assert snap.homepage is not None
    snap.homepage.status = 404
    assert HttpStatus().run(snap).status is Status.UNKNOWN
