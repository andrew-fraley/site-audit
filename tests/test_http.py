"""PoliteClient: robots, throttle, bot ladder, Retry-After, redirects, body cap, errors."""

from pathlib import Path

import httpx
import pytest
import respx
from fetch_helpers import FakeClock, http_config, make_client

from site_audit.fetch.cache import Cache
from site_audit.fetch.http import PoliteClient
from site_audit.fetch.response import Response, to_meta

HOME = "https://example.com/"
ROBOTS = "https://example.com/robots.txt"


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def mock() -> respx.MockRouter:
    with respx.mock(assert_all_called=False) as router:
        router.get(ROBOTS).mock(return_value=httpx.Response(404))
        yield router


def times_of(clock: FakeClock, responses: list[httpx.Response]):
    """A respx side effect that records the fake time of each request."""
    seen: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(clock.t)
        return responses.pop(0)

    return handler, seen


def test_sends_honest_user_agent(tmp_path: Path, clock: FakeClock, mock) -> None:
    route = mock.get(HOME).mock(return_value=httpx.Response(200, text="ok"))
    make_client(tmp_path, clock).get(HOME)
    ua = route.calls.last.request.headers["user-agent"]
    assert ua.startswith("site-audit/0.1.0 (+https://example.org/bot; mailto:")


def test_placeholder_contact_is_flagged_not_refused(tmp_path: Path, clock: FakeClock) -> None:
    config = http_config(user_agent="site-audit/{version} (+https://x/bot; mailto:CHANGE_ME)")
    assert config.has_placeholder_contact
    assert not http_config().has_placeholder_contact
    PoliteClient(config, Cache(tmp_path, 7, clock.now)).close()  # constructs fine


def test_same_host_spacing_is_at_least_two_seconds(tmp_path: Path, clock: FakeClock, mock) -> None:
    handler, seen = times_of(clock, [httpx.Response(200)] * 3)
    mock.get(url__regex=r"https://example\.com/page\d").mock(side_effect=handler)
    client = make_client(tmp_path, clock)
    for n in range(3):
        client.get(f"https://example.com/page{n}")
    assert [b - a for a, b in zip(seen, seen[1:], strict=False)] == [2.0, 2.0]


def test_different_hosts_do_not_wait_for_each_other(tmp_path: Path, clock: FakeClock, mock) -> None:
    mock.get("https://other.com/robots.txt").mock(return_value=httpx.Response(404))
    mock.get(HOME).mock(return_value=httpx.Response(200))
    mock.get("https://other.com/").mock(return_value=httpx.Response(200))
    client = make_client(tmp_path, clock)
    client.get(HOME)
    before = clock.t
    client.get("https://other.com/")  # robots + page on a fresh host
    assert clock.t - before == 2.0  # only other.com's own robots->page spacing


def test_403_waits_retries_once_then_blocked(tmp_path: Path, clock: FakeClock, mock) -> None:
    handler, seen = times_of(clock, [httpx.Response(403), httpx.Response(403)])
    mock.get(HOME).mock(side_effect=handler)
    resp = make_client(tmp_path, clock).get(HOME)
    assert len(seen) == 2
    assert seen[1] - seen[0] == 20.0
    assert resp.retried and resp.blocked


def test_challenge_then_success_is_not_blocked(tmp_path: Path, clock: FakeClock, mock) -> None:
    challenge = httpx.Response(200, text="<title>Just a moment...</title>")
    mock.get(HOME).mock(side_effect=[challenge, httpx.Response(200, text="<p>real</p>")])
    resp = make_client(tmp_path, clock).get(HOME)
    assert resp.retried and not resp.blocked and resp.text() == "<p>real</p>"


@pytest.mark.parametrize(("header", "expected_wait"), [("5", 5.0), ("600", 60.0)])
def test_retry_after_honored_and_capped(
    tmp_path: Path, clock: FakeClock, mock, header: str, expected_wait: float
) -> None:
    first = httpx.Response(429, headers={"Retry-After": header})
    handler, seen = times_of(clock, [first, httpx.Response(200)])
    mock.get(HOME).mock(side_effect=handler)
    resp = make_client(tmp_path, clock).get(HOME)
    # The wait is the larger of Retry-After (capped) and the 2 s minimum spacing.
    assert seen[1] - seen[0] == max(expected_wait, 2.0)
    assert resp.status == 200


def test_redirect_chain_is_recorded(tmp_path: Path, clock: FakeClock, mock) -> None:
    mock.get("http://example.com/robots.txt").mock(return_value=httpx.Response(404))
    mock.get("https://www.example.com/robots.txt").mock(return_value=httpx.Response(404))
    mock.get("http://example.com/").mock(
        return_value=httpx.Response(301, headers={"Location": HOME})
    )
    mock.get(HOME).mock(
        return_value=httpx.Response(308, headers={"Location": "https://www.example.com/"})
    )
    mock.get("https://www.example.com/").mock(return_value=httpx.Response(200, text="hi"))
    resp = make_client(tmp_path, clock).get("http://example.com/")
    assert [(h.url, h.status) for h in resp.chain] == [
        ("http://example.com/", 301),
        (HOME, 308),
        ("https://www.example.com/", 200),
    ]
    assert resp.final_url == "https://www.example.com/"


def test_redirect_loop_is_stopped(tmp_path: Path, clock: FakeClock, mock) -> None:
    mock.get(HOME).mock(return_value=httpx.Response(302, headers={"Location": "/a"}))
    mock.get("https://example.com/a").mock(
        return_value=httpx.Response(302, headers={"Location": "/"})
    )
    resp = make_client(tmp_path, clock).get(HOME)
    assert resp.error == "redirect_loop"
    assert len(resp.chain) == 2


def test_too_many_redirects(tmp_path: Path, clock: FakeClock, mock) -> None:
    mock.get(url__regex=r"https://example\.com/r\d+").mock(
        side_effect=lambda req: httpx.Response(
            302, headers={"Location": f"/r{int(req.url.path[2:]) + 1}"}
        )
    )
    resp = make_client(tmp_path, clock, max_redirects=2).get("https://example.com/r0")
    assert resp.error == "too_many_redirects"
    assert len(resp.chain) == 3


@pytest.mark.parametrize("location", ["https:/robots.txt", "https:///x", "https://"])
def test_redirect_without_a_host_is_refused(
    tmp_path: Path, clock: FakeClock, mock, location: str
) -> None:
    # Seen in the wild: http -> "https:/robots.txt" (scheme, no host) crashed httpx.
    mock.get("http://example.com/robots.txt").mock(return_value=httpx.Response(404))
    mock.get("http://example.com/").mock(
        return_value=httpx.Response(301, headers={"Location": location})
    )
    resp = make_client(tmp_path, clock).get("http://example.com/")
    assert resp.error == "bad_redirect" and resp.status is None


@pytest.mark.parametrize("url", ["/sitemap.xml", "https:///robots.txt", "ftp://example.com/"])
def test_url_that_is_not_absolute_http_is_never_sent(
    tmp_path: Path, clock: FakeClock, mock, url: str
) -> None:
    resp = make_client(tmp_path, clock).get(url)
    assert resp.error == "bad_url" and not mock.calls


def test_body_is_capped(tmp_path: Path, clock: FakeClock, mock) -> None:
    mock.get(HOME).mock(return_value=httpx.Response(200, content=b"x" * 5000))
    resp = make_client(tmp_path, clock, max_body_bytes=1000).get(HOME)
    assert len(resp.body) == 1000 and resp.truncated


def test_robots_disallow_blocks_the_fetch(tmp_path: Path, clock: FakeClock) -> None:
    with respx.mock(assert_all_called=False) as mock:
        mock.get(ROBOTS).mock(return_value=httpx.Response(200, text="User-agent: *\nDisallow: /"))
        page = mock.get(HOME).mock(return_value=httpx.Response(200))
        resp = make_client(tmp_path, clock).get(HOME)
    assert resp.error == "robots_disallowed"
    assert not page.called


@pytest.mark.parametrize(
    ("robots_response", "expected_error"),
    [
        (httpx.ConnectError("[Errno -2] Name or service not known"), "dns"),
    ],
)
def test_unreachable_robots(
    tmp_path: Path, clock: FakeClock, robots_response, expected_error: str
) -> None:
    with respx.mock(assert_all_called=False) as mock:
        route = mock.get(ROBOTS)
        if isinstance(robots_response, Exception):
            route.mock(side_effect=robots_response)
        else:
            route.mock(return_value=robots_response)
        page = mock.get(HOME).mock(return_value=httpx.Response(200))
        resp = make_client(tmp_path, clock).get(HOME)
    assert resp.error == expected_error
    assert not page.called


@pytest.mark.parametrize(
    ("exc", "kind"),
    [
        (httpx.ConnectTimeout("timed out"), "timeout"),
        (httpx.ReadTimeout("timed out"), "timeout"),
        (httpx.ConnectError("[Errno -2] Name or service not known"), "dns"),
        (httpx.ConnectError("[Errno 111] Connection refused"), "connect"),
        (httpx.ConnectError("[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed"), "tls"),
    ],
)
def test_connection_errors_are_classified(
    tmp_path: Path, clock: FakeClock, mock, exc: Exception, kind: str
) -> None:
    mock.get(HOME).mock(side_effect=exc)
    resp = make_client(tmp_path, clock).get(HOME)
    assert resp.error == kind and resp.status is None and not resp.blocked


def test_fetch_log_records_every_request(tmp_path: Path, clock: FakeClock, mock) -> None:
    mock.get(HOME).mock(return_value=httpx.Response(200))
    client = make_client(tmp_path, clock)
    client.get(HOME)
    client.get(HOME)  # cache hit
    assert [(e.url, e.status_code, e.from_cache) for e in client.log] == [
        (ROBOTS, 404, False),
        (HOME, 200, False),
        (HOME, 200, True),
    ]


def test_cached_page_that_is_now_a_known_challenge_is_fetched_again(
    tmp_path: Path, clock: FakeClock, mock
) -> None:
    # Seen in the real batch: AWS WAF's empty 202 was cached as a real page before its
    # signature was known. Loading it now must re-judge it and go through the ladder.
    client = make_client(tmp_path, clock)
    waf = {"x-amzn-waf-action": "challenge"}
    stale = Response(HOME, HOME, 202, waf, b"", [], fetched_at=clock.now().isoformat())
    meta = to_meta(stale)
    meta["challenge"] = False  # what the old detector stored
    client.cache.put("GET", HOME, "raw", b"", meta)
    route = mock.get(HOME).mock(return_value=httpx.Response(202, headers=waf))
    resp = client.get(HOME)
    assert route.call_count == 2  # first try + one ladder retry, no cache shortcut
    assert resp.blocked and resp.retried
