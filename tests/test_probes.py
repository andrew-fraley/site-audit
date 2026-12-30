"""Link probing through the polite client: HEAD, GET fallback, and the one retry."""

from pathlib import Path

import httpx
import respx
from fetch_helpers import FakeClock, make_client

from site_audit.fetch.probes import probe_links

BASE = "https://example.com"


def test_head_get_fallback_and_retry(tmp_path: Path) -> None:
    clock = FakeClock()
    with respx.mock(assert_all_called=False) as mock:
        mock.get(f"{BASE}/robots.txt").mock(
            return_value=httpx.Response(200, text="User-agent: *\nDisallow: /private")
        )
        mock.head(f"{BASE}/ok").mock(return_value=httpx.Response(200))
        mock.head(f"{BASE}/nohead").mock(return_value=httpx.Response(405))
        mock.get(f"{BASE}/nohead").mock(return_value=httpx.Response(200))
        # A HEAD 404 is asked again with GET: some servers 404 a HEAD for a real page.
        flaky_head = mock.head(f"{BASE}/flaky").mock(return_value=httpx.Response(404))
        flaky = mock.get(f"{BASE}/flaky").mock(return_value=httpx.Response(200))
        gone_head = mock.head(f"{BASE}/gone").mock(return_value=httpx.Response(404))
        gone = mock.get(f"{BASE}/gone").mock(return_value=httpx.Response(404))
        mock.head(f"{BASE}/bot-wary").mock(return_value=httpx.Response(403))
        mock.get(f"{BASE}/bot-wary").mock(return_value=httpx.Response(403))
        private = mock.head(f"{BASE}/private")
        probes = probe_links(
            make_client(tmp_path, clock),
            [
                (f"{BASE}/ok", True),
                (f"{BASE}/nohead", True),
                (f"{BASE}/flaky", True),
                (f"{BASE}/gone", True),
                (f"{BASE}/bot-wary", True),
                (f"{BASE}/private", True),
            ],
        )
    got = {p.url.rsplit("/", 1)[1]: (p.status, p.method, p.retried) for p in probes}
    assert got["ok"] == (200, "HEAD", False)
    assert got["nohead"] == (200, "GET", False)
    assert got["flaky"] == (200, "GET", True)  # the 404 was not believed on its own
    assert flaky_head.call_count == 1 and flaky.call_count == 1
    assert got["gone"] == (404, "GET", True)
    assert gone_head.call_count == 1 and gone.call_count == 1
    assert got["bot-wary"] == (403, "GET", False)
    assert not private.called and probes[-1].error == "robots_disallowed"
