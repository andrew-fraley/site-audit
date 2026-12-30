"""mobile.viewport: pass, fail, and unknown cases (PSI-based mobile checks arrive in M7)."""

import pytest
from conftest import make_snapshot

from site_audit.checks.mobile import Viewport
from site_audit.models import Status


@pytest.mark.parametrize(
    ("html_file", "status"),
    [
        ("good.html", Status.PASS),
        ("long_title.html", Status.PASS),  # spaces around "=" still count
        ("bare.html", Status.FAIL),
        ("placeholder.html", Status.FAIL),  # width=1024, and the tag name in capitals
    ],
)
def test_viewport(html_file: str, status: Status) -> None:
    result = Viewport().run(make_snapshot(html_file))
    assert result.status is status
    assert result.verify


def test_missing_viewport_has_summary_line() -> None:
    result = Viewport().run(make_snapshot("bare.html"))
    assert result.summary_line and "viewport" in result.summary_line


@pytest.mark.parametrize(
    "snap",
    [
        make_snapshot(None),
        make_snapshot("bare.html", status=503),
        make_snapshot("js_shell.html", is_unrendered_shell=True),
    ],
    ids=["not-fetched", "http-503", "js-shell"],
)
def test_viewport_unknown_when_page_unreadable(snap) -> None:
    result = Viewport().run(snap)
    assert result.status is Status.UNKNOWN
    assert result.finding.startswith("We could not confirm")


def test_zoom_only_viewport_is_a_warn_without_an_email_line() -> None:
    snap = make_snapshot("good.html")
    assert snap.homepage is not None
    snap.homepage.html = snap.homepage.html.replace(
        "width=device-width, initial-scale=1", "initial-scale=1"
    )
    result = Viewport().run(snap)
    assert result.status is Status.WARN and result.summary_line is None
