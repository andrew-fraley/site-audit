"""PsiClient: defensive parsing, retries, cache, and keeping the key out of logs."""

import json
from pathlib import Path

import httpx
import pytest
import respx
from conftest import FIXED_NOW, FIXTURES
from fetch_helpers import FakeClock

from site_audit.fetch.cache import Cache
from site_audit.fetch.psi import ENDPOINT, PsiClient, parse_psi


def load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


def ok() -> httpx.Response:
    return httpx.Response(200, json=load("psi_full.json"))


DOC_ERROR = {
    "error": {"code": 400, "message": "Lighthouse returned error: ERRORED_DOCUMENT_REQUEST"}
}


def client(tmp_path: Path, clock: FakeClock, key: str = "test-key") -> PsiClient:
    return PsiClient(
        key, Cache(tmp_path, 7, clock.now), 120, sleep=clock.sleep, clock=clock, now=clock.now
    )


def test_parse_full_result() -> None:
    outcome = parse_psi(load("psi_full.json"), FIXED_NOW)
    r = outcome.result
    assert outcome.loaded is True and r is not None
    assert (r.performance, r.accessibility, r.best_practices, r.seo) == (49, 82, 96, 91)
    assert (r.lcp_ms, r.cls, r.tbt_ms, r.total_bytes) == (5234.7, 0.0412, 410.0, 3412345)
    assert r.lighthouse_version == "12.6.0"


def test_missing_audits_are_none_not_errors() -> None:
    r = parse_psi(load("psi_missing_audits.json"), FIXED_NOW).result
    assert r is not None
    assert r.performance == 93
    assert (r.accessibility, r.lcp_ms, r.cls, r.tbt_ms, r.total_bytes) == (None,) * 5


@pytest.mark.parametrize(
    ("data", "loaded"),
    [
        (load("psi_runtime_error.json"), False),
        (
            {
                "error": {
                    "code": 400,
                    "message": "Lighthouse returned error: ERRORED_DOCUMENT_REQUEST.",
                }
            },
            False,
        ),
        (
            {"error": {"code": 429, "message": "Quota exceeded"}},
            None,
        ),  # says nothing about the site
        ({"error": {"code": 500, "message": "Internal error"}}, None),
        ({"unexpected": True}, None),
    ],
)
def test_failures(data: dict, loaded: bool | None) -> None:
    outcome = parse_psi(data, FIXED_NOW)
    assert outcome.result is None and outcome.loaded is loaded and outcome.error


def test_429_then_200_backs_off_and_caches(tmp_path: Path) -> None:
    clock = FakeClock()
    with respx.mock() as mock:
        route = mock.get(ENDPOINT).mock(
            side_effect=[httpx.Response(429), httpx.Response(200, json=load("psi_full.json"))]
        )
        first = client(tmp_path, clock).run("https://example-accounting.com/")
        second = client(tmp_path, clock).run("https://example-accounting.com/")
    assert first.result is not None and second.result is not None
    assert clock.sleeps == [10.0]
    assert route.call_count == 2  # the second run came from the cache


def test_gives_up_after_three_retries_and_honors_retry_after(tmp_path: Path) -> None:
    clock = FakeClock()
    with respx.mock() as mock:
        route = mock.get(ENDPOINT).mock(
            return_value=httpx.Response(503, headers={"Retry-After": "5"})
        )
        outcome = client(tmp_path, clock).run("https://example-accounting.com/")
    assert route.call_count == 4 and clock.sleeps == [5.0, 5.0, 5.0]
    assert outcome.result is None and outcome.loaded is None


def test_key_is_sent_but_never_cached_or_logged(tmp_path: Path) -> None:
    clock = FakeClock()
    with respx.mock() as mock:
        route = mock.get(ENDPOINT).mock(
            return_value=httpx.Response(200, json=load("psi_full.json"))
        )
        psi = client(tmp_path, clock, key="SECRET123")
        psi.run("https://example-accounting.com/")
    sent = str(route.calls.last.request.url)
    assert (
        "key=SECRET123" in sent and "category=best-practices" in sent and "strategy=mobile" in sent
    )
    assert all("SECRET123" not in entry.url and entry.via == "psi" for entry in psi.log)
    assert not any("SECRET123" in p.read_text() for p in tmp_path.rglob("*.json"))


def test_keyless_call_omits_the_key(tmp_path: Path) -> None:
    clock = FakeClock()
    with respx.mock() as mock:
        route = mock.get(ENDPOINT).mock(
            return_value=httpx.Response(200, json=load("psi_full.json"))
        )
        client(tmp_path, clock, key="").run("https://example-accounting.com/")
    assert "key=" not in str(route.calls.last.request.url)


def test_timeout_is_unknown(tmp_path: Path) -> None:
    clock = FakeClock()
    with respx.mock() as mock:
        mock.get(ENDPOINT).mock(side_effect=httpx.ReadTimeout("slow"))
        outcome = client(tmp_path, clock).run("https://example-accounting.com/")
    assert outcome.result is None and outcome.loaded is None


def test_http_status_audit_says_whether_google_got_a_real_page() -> None:
    def with_status(score: object) -> dict:
        data = load("psi_full.json")
        data["lighthouseResult"]["audits"]["http-status-code"] = {"score": score}
        return data

    assert parse_psi(with_status(1), FIXED_NOW).result.http_ok is True
    assert parse_psi(with_status(0), FIXED_NOW).result.http_ok is False
    assert parse_psi(with_status(None), FIXED_NOW).result.http_ok is None
