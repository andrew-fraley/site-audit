"""The polite HTTP client: every request our tool makes goes through here (SPEC 6.2-6.5).

Honest user agent, robots.txt checked before each request, at least
`min_delay_seconds` (plus jitter) between requests to one host, Retry-After
honored up to 60 s, redirects followed by hand so the chain is recorded, bodies
capped, responses cached. Clock, sleep and randomness are injected for tests.
"""

import random
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import NamedTuple
from urllib.parse import urljoin, urlsplit

import httpx

from site_audit import __version__
from site_audit.config import HttpConfig
from site_audit.fetch.cache import Cache
from site_audit.fetch.detect import (
    connect_error_kind,
    looks_like_challenge,
    retry_after_seconds,
)
from site_audit.fetch.response import FetchLogEntry, Response, from_meta, to_meta
from site_audit.fetch.robots import Robots, parse_robots
from site_audit.models import Hop

MAX_RETRY_AFTER = 60.0  # never wait longer than this on a server's say-so
LADDER_WAIT = 20.0  # bot ladder step 2 when the server gives no Retry-After
MAX_JITTER = 0.5


class _Sent(NamedTuple):
    """The outcome of one request (one redirect hop)."""

    status: int | None
    headers: dict[str, str]
    body: bytes
    truncated: bool
    error: str | None
    ttfb_ms: int | None


class PoliteClient:
    def __init__(
        self,
        config: HttpConfig,
        cache: Cache,
        *,
        refresh: bool = False,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        rng: random.Random | None = None,
    ) -> None:
        self.config, self.cache, self.refresh = config, cache, refresh
        self.clock, self.sleep, self.now = clock, sleep, now
        self.rng = rng or random.Random()
        self.user_agent = config.user_agent.format(version=__version__)
        self._http = httpx.Client(
            headers={"User-Agent": self.user_agent},
            timeout=httpx.Timeout(config.read_timeout, connect=config.connect_timeout),
            follow_redirects=False,  # we follow by hand to record the chain
        )
        self._last_request: dict[str, float] = {}
        self._not_before: dict[str, float] = {}
        self._robots: dict[str, Robots] = {}
        self.log: list[FetchLogEntry] = []

    def close(self) -> None:
        self._http.close()

    def get(
        self, url: str, kind: str = "raw", method: str = "GET", refresh: bool | None = None
    ) -> Response:
        """Fetch a URL (cache first). The bot ladder applies to `raw` page fetches only.

        `refresh` overrides the client-wide setting for this one call.
        """
        use_cache = not (self.refresh if refresh is None else refresh)
        if use_cache and (hit := self.cache.get(method, url, kind)):
            body, meta = hit
            resp = from_meta(url, body, meta)
            if not resp.blocked:  # a now-recognized challenge goes back through the ladder
                self._log(resp.final_url, resp.status, None, 0, from_cache=True)
                return resp
        resp = self._follow(url, method, respect_robots=kind != "robots")
        if kind == "raw" and resp.blocked:
            # Ladder step 2: wait (Retry-After, else LADDER_WAIT) and try exactly once more.
            host = urlsplit(resp.final_url).hostname or ""
            wait = retry_after_seconds(resp.headers.get("retry-after"), self.now())
            self._hold(host, LADDER_WAIT if wait is None else wait)
            resp = self._follow(url, method, respect_robots=True)
            resp.retried = True
        # 2xx-4xx are cached; errors, 5xx and anything still blocked are not.
        if (
            resp.error is None
            and resp.status is not None
            and resp.status < 500
            and not resp.blocked
        ):
            self.cache.put(method, url, kind, resp.body, to_meta(resp))
        return resp

    def robots_for(self, url: str) -> Robots:
        """The robots rules for a URL's scheme and host, fetched once per client.

        A robots.txt that got no response is not remembered, so a later retry of
        an unreachable-looking site asks again instead of reusing the failure.
        """
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin in self._robots:
            return self._robots[origin]
        resp = self.get(f"{origin}/robots.txt", kind="robots")
        status = resp.status if resp.error is None else None
        robots = parse_robots(status, resp.text(), resp.error)
        if status is not None:
            self._robots[origin] = robots
        return robots

    def _follow(self, url: str, method: str, respect_robots: bool) -> Response:
        chain: list[Hop] = []
        current, start = url, self.clock()
        if not _fetchable(url):
            return self._failed(url, url, chain, "bad_url", start)
        for _ in range(self.config.max_redirects + 1):
            if any(hop.url == current for hop in chain):
                return self._failed(url, current, chain, "redirect_loop", start)
            if respect_robots and not (robots := self.robots_for(current)).allows(current):
                if robots.error:
                    # robots.txt got no response at all (DNS, refused, timeout). Report that
                    # error, so an unreachable site is not mislabelled as robots_disallowed.
                    return self._failed(url, current, chain, robots.error, start)
                self._log(current, None, "robots_disallowed", 0, from_cache=False)
                return self._failed(url, current, chain, "robots_disallowed", start)
            sent = self._send(current, method)
            if sent.error or sent.status is None:
                return self._failed(url, current, chain, sent.error or "no_response", start)
            status, headers = sent.status, sent.headers
            chain.append(Hop(current, status))
            location = headers.get("location")
            if 300 <= status < 400 and location:
                current = urljoin(current, location.strip()).split("#")[0]
                if not _fetchable(current):
                    return self._failed(url, current, chain, "bad_redirect", start)
                continue
            resp = Response(
                url,
                current,
                status,
                headers,
                sent.body,
                chain,
                truncated=sent.truncated,
                ttfb_ms=sent.ttfb_ms,
                elapsed_ms=self._ms_since(start),
                fetched_at=self._now_iso(),
            )
            resp.challenge = looks_like_challenge(headers, resp.text())
            return resp
        return self._failed(url, current, chain, "too_many_redirects", start)

    def _send(self, url: str, method: str) -> _Sent:
        """One request, after waiting this host's turn."""
        host = urlsplit(url).hostname or ""
        self.wait_turn(host)
        start = self.clock()
        try:
            with self._http.stream(method, url) as r:
                ttfb_ms = self._ms_since(start)  # headers are in; the body is not read yet
                body, truncated = self._read_capped(r)
                status, headers = r.status_code, {k.lower(): v for k, v in r.headers.items()}
        except httpx.TimeoutException:
            return self._send_failed(url, "timeout", start)
        except httpx.ConnectError as exc:
            return self._send_failed(url, connect_error_kind(exc), start)
        except (httpx.HTTPError, ValueError) as exc:  # ValueError: a URL httpx can't use
            return self._send_failed(url, f"http_error: {type(exc).__name__}", start)
        # A 429/503 with Retry-After also delays every later request to this host.
        wait = retry_after_seconds(headers.get("retry-after"), self.now())
        if status in (429, 503) and wait is not None:
            self._hold(host, wait)
        self._log(url, status, None, self._ms_since(start), from_cache=False)
        return _Sent(status, headers, body, truncated, None, ttfb_ms)

    def _read_capped(self, r: httpx.Response) -> tuple[bytes, bool]:
        cap, chunks, size = self.config.max_body_bytes, [], 0
        for chunk in r.iter_bytes():
            if size + len(chunk) > cap:
                chunks.append(chunk[: cap - size])
                return b"".join(chunks), True
            chunks.append(chunk)
            size += len(chunk)
        return b"".join(chunks), False

    def wait_turn(self, host: str) -> None:
        """Sleep until this host may be contacted again (min delay + jitter, or Retry-After).

        Public so other connections to a host (the TLS check) keep the same spacing.
        """
        delay = self.config.min_delay_seconds + self.rng.uniform(0, MAX_JITTER)
        ready = max(
            self._last_request.get(host, float("-inf")) + delay,
            self._not_before.get(host, float("-inf")),
        )
        if (wait := ready - self.clock()) > 0:
            self.sleep(wait)
        self._last_request[host] = self.clock()

    def _hold(self, host: str, seconds: float) -> None:
        """No request to this host before `seconds` from now (capped at MAX_RETRY_AFTER)."""
        until = self.clock() + min(seconds, MAX_RETRY_AFTER)
        self._not_before[host] = max(self._not_before.get(host, float("-inf")), until)

    def _send_failed(self, url: str, error: str, start: float) -> _Sent:
        self._log(url, None, error, self._ms_since(start), from_cache=False)
        return _Sent(None, {}, b"", False, error, None)

    def _failed(
        self, url: str, current: str, chain: list[Hop], error: str, start: float
    ) -> Response:
        return Response(
            url,
            current,
            None,
            chain=chain,
            error=error,
            elapsed_ms=self._ms_since(start),
            fetched_at=self._now_iso(),
        )

    def _log(
        self, url: str, status: int | None, error: str | None, ms: int, from_cache: bool
    ) -> None:
        self.log.append(FetchLogEntry(url, status, error, ms, from_cache, self._now_iso()))

    def _ms_since(self, start: float) -> int:
        return int((self.clock() - start) * 1000)

    def _now_iso(self) -> str:
        return self.now().isoformat(timespec="seconds")


def _fetchable(url: str) -> bool:
    """An absolute http(s) URL with a host. Anything else is never sent."""
    parts = urlsplit(url)
    return parts.scheme in ("http", "https") and bool(parts.hostname)
