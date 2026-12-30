"""Cache behavior through the client: hits, misses, TTL, --refresh, what is cached."""

from datetime import timedelta
from pathlib import Path

import httpx
import respx
from fetch_helpers import FakeClock, make_client

HOME = "https://example.com/"


def routes(mock: respx.MockRouter, status: int = 200):
    mock.get("https://example.com/robots.txt").mock(return_value=httpx.Response(404))
    return mock.get(HOME).mock(return_value=httpx.Response(status, text="body"))


def test_miss_makes_one_request_and_hit_makes_none(tmp_path: Path) -> None:
    clock = FakeClock()
    with respx.mock(assert_all_called=False) as mock:
        page = routes(mock)
        first = make_client(tmp_path, clock).get(HOME)
        second = make_client(tmp_path, clock).get(HOME)  # new client, same cache folder
    assert page.call_count == 1
    assert not first.from_cache and second.from_cache
    assert second.text() == "body" and second.chain == first.chain


def test_expired_entry_is_refetched(tmp_path: Path) -> None:
    clock = FakeClock()
    with respx.mock(assert_all_called=False) as mock:
        page = routes(mock)
        make_client(tmp_path, clock).get(HOME)
        clock.t += timedelta(days=8).total_seconds()
        make_client(tmp_path, clock).get(HOME)
    assert page.call_count == 2


def test_refresh_bypasses_the_cache(tmp_path: Path) -> None:
    clock = FakeClock()
    with respx.mock(assert_all_called=False) as mock:
        page = routes(mock)
        make_client(tmp_path, clock).get(HOME)
        make_client(tmp_path, clock, refresh=True).get(HOME)
    assert page.call_count == 2


def test_4xx_is_cached_but_5xx_is_not(tmp_path: Path) -> None:
    clock = FakeClock()
    with respx.mock(assert_all_called=False) as mock:
        page = routes(mock, status=404)
        make_client(tmp_path, clock).get(HOME)
        make_client(tmp_path, clock).get(HOME)
    assert page.call_count == 1
    with respx.mock(assert_all_called=False) as mock:
        page = routes(mock, status=500)
        make_client(tmp_path / "b", clock).get(HOME)
        make_client(tmp_path / "b", clock).get(HOME)
    assert page.call_count == 2


def test_blocked_and_errors_are_not_cached(tmp_path: Path) -> None:
    clock = FakeClock()
    with respx.mock(assert_all_called=False) as mock:
        mock.get("https://example.com/robots.txt").mock(return_value=httpx.Response(404))
        page = mock.get(HOME).mock(return_value=httpx.Response(403))
        make_client(tmp_path, clock).get(HOME)  # 403, ladder retry, still 403
        make_client(tmp_path, clock).get(HOME)
    assert page.call_count == 4
    with respx.mock(assert_all_called=False) as mock:
        mock.get("https://example.com/robots.txt").mock(return_value=httpx.Response(404))
        page = mock.get(HOME).mock(side_effect=httpx.ConnectTimeout("t"))
        make_client(tmp_path / "b", clock).get(HOME)
        make_client(tmp_path / "b", clock).get(HOME)
    assert page.call_count == 2
