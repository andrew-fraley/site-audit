"""PageSpeed Insights: one mobile Lighthouse run per site (SPEC 7). Records; never judges.

Separate from PoliteClient because Google's API is not a site we crawl (robots.txt
does not apply) and it has its own timeout, backoff and cache kind. The API key
is never part of the cache key or the fetch log.
"""

import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlencode

import httpx

from site_audit import __version__
from site_audit.fetch.cache import Cache
from site_audit.fetch.detect import connect_error_kind, retry_after_seconds
from site_audit.fetch.response import FetchLogEntry
from site_audit.models import PsiResult

ENDPOINT = "https://www.googleapis.com/pagespeedonline/v5/runPagespeed"
CATEGORIES = ("performance", "accessibility", "best-practices", "seo")  # changing this is G3
BACKOFF_SECONDS = (10.0, 20.0, 40.0)  # SPEC 7: 429 and 5xx, at most 3 retries
MAX_RETRY_AFTER = 60.0
# Lighthouse error codes that mean Google could not load the page itself. Only these
# count towards "unreachable" (SPEC 6.5); quota or API trouble says nothing about the site.
DOCUMENT_ERRORS = (
    "FAILED_DOCUMENT_REQUEST",
    "ERRORED_DOCUMENT_REQUEST",
    "DNS_FAILURE",
    "NO_DOCUMENT_REQUEST",
)


@dataclass
class PsiOutcome:
    result: PsiResult | None
    loaded: bool | None  # did Lighthouse load the page? None: unknown (API trouble)
    error: str | None = None


class PsiClient:
    def __init__(
        self,
        api_key: str,
        cache: Cache,
        timeout: float,
        *,
        refresh: bool = False,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.api_key, self.cache, self.refresh = api_key, cache, refresh
        self.sleep, self.clock, self.now = sleep, clock, now
        self._http = httpx.Client(
            timeout=timeout, headers={"User-Agent": f"site-audit/{__version__}"}
        )
        self.log: list[FetchLogEntry] = []

    def close(self) -> None:
        self._http.close()

    def run(self, url: str) -> PsiOutcome:
        params = [("url", url), ("strategy", "mobile"), *[("category", c) for c in CATEGORIES]]
        public_url = f"{ENDPOINT}?{urlencode(params)}"  # what we cache and log: no key
        if not self.refresh and (hit := self.cache.get("GET", public_url, "psi")):
            self._log(public_url, 200, None, 0, from_cache=True)
            return parse_psi(json.loads(hit[0]), datetime.fromisoformat(hit[1]["fetched_at"]))
        if self.api_key:
            params.append(("key", self.api_key))
        for attempt in range(len(BACKOFF_SECONDS) + 1):
            start = self.clock()
            try:
                resp = self._http.get(ENDPOINT, params=params)
            except httpx.TimeoutException:
                self._log(public_url, None, "timeout", self._ms(start))
                return PsiOutcome(None, None, "PSI timed out")
            except httpx.HTTPError as exc:
                self._log(public_url, None, connect_error_kind(exc), self._ms(start))
                return PsiOutcome(None, None, f"PSI request failed: {type(exc).__name__}")
            self._log(public_url, resp.status_code, None, self._ms(start))
            retryable = resp.status_code == 429 or resp.status_code >= 500
            if retryable and attempt < len(BACKOFF_SECONDS):
                wait = retry_after_seconds(resp.headers.get("retry-after"), self.now())
                self.sleep(
                    min(wait if wait is not None else BACKOFF_SECONDS[attempt], MAX_RETRY_AFTER)
                )
                continue
            break
        fetched_at = self.now()
        outcome = parse_psi(_json(resp), fetched_at)
        if outcome.result is not None:
            meta = {"fetched_at": fetched_at.isoformat(timespec="seconds"), "status": 200}
            self.cache.put("GET", public_url, "psi", resp.content, meta)
        return outcome

    def _log(
        self, url: str, status: int | None, error: str | None, ms: int, from_cache: bool = False
    ) -> None:
        stamp = self.now().isoformat(timespec="seconds")
        self.log.append(FetchLogEntry(url, status, error, ms, from_cache, stamp, via="psi"))

    def _ms(self, start: float) -> int:
        return int((self.clock() - start) * 1000)


def parse_psi(data: dict[str, Any], fetched_at: datetime) -> PsiOutcome:
    """Read a PSI response defensively: any missing field is None, never an exception."""
    if error := data.get("error"):
        message = str(error.get("message", "")) if isinstance(error, dict) else str(error)
        loaded = False if any(code in message for code in DOCUMENT_ERRORS) else None
        return PsiOutcome(None, loaded, message[:300] or "PSI returned an error")
    lighthouse = data.get("lighthouseResult")
    if not isinstance(lighthouse, dict):
        return PsiOutcome(None, None, "PSI response had no lighthouseResult")
    if runtime := lighthouse.get("runtimeError"):
        code = str(runtime.get("code", "")) if isinstance(runtime, dict) else str(runtime)
        loaded = False if code in DOCUMENT_ERRORS else None
        return PsiOutcome(None, loaded, f"Lighthouse error: {code}")
    categories = lighthouse.get("categories") or {}
    audits = lighthouse.get("audits") or {}
    result = PsiResult(
        fetched_at=fetched_at,
        lighthouse_version=lighthouse.get("lighthouseVersion"),
        performance=_score(categories, "performance"),
        accessibility=_score(categories, "accessibility"),
        best_practices=_score(categories, "best-practices"),
        seo=_score(categories, "seo"),
        lcp_ms=_number(audits, "largest-contentful-paint"),
        cls=_number(audits, "cumulative-layout-shift"),
        tbt_ms=_number(audits, "total-blocking-time"),
        total_bytes=_int(_number(audits, "total-byte-weight")),
        screenshot=_screenshot(audits),
        http_ok=_passed(audits, "http-status-code"),
    )
    return PsiOutcome(result, True)


def _score(categories: dict[str, Any], name: str) -> int | None:
    value = (categories.get(name) or {}).get("score")
    return round(value * 100) if isinstance(value, int | float) else None


def _number(audits: dict[str, Any], audit_id: str) -> float | None:
    value = (audits.get(audit_id) or {}).get("numericValue")
    return float(value) if isinstance(value, int | float) else None


def _passed(audits: dict[str, Any], audit_id: str) -> bool | None:
    score = (audits.get(audit_id) or {}).get("score")
    return bool(score) if score in (0, 1) else None


def _screenshot(audits: dict[str, Any]) -> str | None:
    data = ((audits.get("final-screenshot") or {}).get("details") or {}).get("data")
    return data if isinstance(data, str) and data.startswith("data:image/") else None


def _int(value: float | None) -> int | None:
    return int(value) if value is not None else None


def _json(resp: httpx.Response) -> dict[str, Any]:
    try:
        data = resp.json()
    except ValueError:
        return {"error": {"message": f"PSI returned HTTP {resp.status_code} with no JSON"}}
    return data if isinstance(data, dict) else {"error": {"message": "unexpected PSI response"}}
