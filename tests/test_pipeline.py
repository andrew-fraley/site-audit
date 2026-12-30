"""audit_site end to end against a fake site (respx), a fake clock, and a temp DB."""

from pathlib import Path

import httpx
import pytest
import respx
from conftest import FIXED_NOW, FIXTURES, REAL_CONFIG_DIR
from fetch_helpers import FakeClock, make_client
from snap_helpers import healthy, valid_tls

from site_audit.config import load_config
from site_audit.db import connect, init_db
from site_audit.models import Fetched, PsiResult, RunStatus, Status
from site_audit.pipeline import audit_site, decide_run_status
from site_audit.snapshot import SiteTarget
from site_audit.store import get_or_create_batch, get_or_create_site, load_results, save_run

CONFIG = load_config(REAL_CONFIG_DIR)
GOOD = (FIXTURES / "html" / "good.html").read_text()


def run(tmp_path: Path, clock: FakeClock, host: str = "coosa-example.com", site_key: str = ""):
    client = make_client(tmp_path, clock)
    target = SiteTarget(site_key=site_key or host.removeprefix("www."), host=host)
    tls_calls: list[str] = []

    def fake_tls(tls_host: str, now):
        tls_calls.append(tls_host)
        return valid_tls()

    audit = audit_site(target, client, CONFIG, now=clock.now, tls_check=fake_tls, sleep=clock.sleep)
    return audit, client, tls_calls


def statuses(audit) -> dict[str, Status]:
    return {r.check_id: r.status for r in audit.results}


def no_robots(mock: respx.MockRouter) -> None:
    """The fake site has neither robots.txt nor a sitemap."""
    mock.get(url__regex=r".*/robots\.txt$").mock(return_value=httpx.Response(404))
    mock.get(url__regex=r".*/sitemap\.xml$").mock(return_value=httpx.Response(404))


def test_homepage_is_the_address_that_serves_a_real_page(tmp_path: Path) -> None:
    # Seen in the real batch: https answered with a 404 page, http served the site. The
    # checks must read the http page, not the error page.
    clock = FakeClock()
    with respx.mock(assert_all_called=False) as mock:
        no_robots(mock)
        mock.get(url__regex=r"https://(www\.)?split-example\.com/$").mock(
            return_value=httpx.Response(404, text="<h1>Not found</h1>")
        )
        mock.get("http://split-example.com/").mock(return_value=httpx.Response(200, text=GOOD))
        audit, _, _ = run(tmp_path, clock, host="split-example.com")
    assert audit.snapshot.final_url == "http://split-example.com/"
    assert audit.run.status is RunStatus.COMPLETE
    found = statuses(audit)
    assert found["reach.http_status"] is Status.PASS
    assert found["security.https_works"] is Status.FAIL


def test_coosa_valley_regression(tmp_path: Path) -> None:
    """Input was http://www... ; it redirects to a valid https site. Must not be 'no HTTPS'."""
    clock = FakeClock()
    with respx.mock(assert_all_called=False) as mock:
        no_robots(mock)
        home = "https://www.coosa-example.com/"
        mock.get("http://www.coosa-example.com/").mock(
            return_value=httpx.Response(301, headers={"Location": home})
        )
        mock.get(home).mock(
            return_value=httpx.Response(
                200, text=GOOD, headers={"Strict-Transport-Security": "max-age=600"}
            )
        )
        mock.get("https://coosa-example.com/").mock(
            return_value=httpx.Response(301, headers={"Location": home})
        )
        audit, client, tls_calls = run(tmp_path, clock, host="www.coosa-example.com")
    got = statuses(audit)
    assert got["security.https_works"] is Status.PASS
    assert got["security.http_to_https"] is Status.PASS
    assert got["security.www_consistency"] is Status.PASS
    assert audit.run.status is RunStatus.COMPLETE and not audit.run.needs_manual_review
    assert tls_calls == ["www.coosa-example.com"]
    assert audit.score.categories["security"] == 100  # other categories have their own tests


def test_end_to_end_writes_to_db(tmp_path: Path) -> None:
    clock = FakeClock()
    with respx.mock(assert_all_called=False) as mock:
        no_robots(mock)
        mock.get("https://plain-example.com/").mock(return_value=httpx.Response(200, text=GOOD))
        mock.get("http://plain-example.com/").mock(return_value=httpx.Response(200, text=GOOD))
        mock.get("https://www.plain-example.com/").mock(
            side_effect=httpx.ConnectError("[Errno -2] Name or service not known")
        )
        audit, client, _ = run(tmp_path, clock, host="plain-example.com")
    got = statuses(audit)
    assert got["security.http_to_https"] is Status.FAIL
    assert got["security.www_consistency"] is Status.FAIL
    assert got["security.hsts"] is Status.FAIL
    assert 0 < (audit.score.score or 0) < 100

    conn = connect(tmp_path / "t.db")
    init_db(conn)
    run_id = save_run(
        conn,
        get_or_create_batch(conn, "oneoff"),
        get_or_create_site(conn, "plain-example.com"),
        audit.run,
        audit.results,
        audit.score,
        CONFIG.scoring.severity_points,
        fetch_log=client.log,
    )
    assert {r.check_id for r in load_results(conn, run_id)} == set(got)
    logged = conn.execute("SELECT COUNT(*) FROM fetch_log WHERE run_id = ?", (run_id,)).fetchone()
    assert logged[0] == len(client.log) > 0


def test_parked_page_trips_live_site(tmp_path: Path) -> None:
    clock = FakeClock()
    parked = (FIXTURES / "html" / "parked.html").read_text()
    with respx.mock(assert_all_called=False) as mock:
        no_robots(mock)
        mock.get(url__regex=r"https?://(www\.)?parked-example\.com/$").mock(
            return_value=httpx.Response(200, text=parked)
        )
        audit, _, _ = run(tmp_path, clock, host="parked-example.com")
    assert statuses(audit)["reach.live_site"] is Status.FAIL


def test_robots_disallowed_stops_after_one_page(tmp_path: Path) -> None:
    clock = FakeClock()
    with respx.mock(assert_all_called=False) as mock:
        mock.get("https://shy-example.com/robots.txt").mock(
            return_value=httpx.Response(200, text="User-agent: *\nDisallow: /")
        )
        other = mock.get(url__regex=r"https?://(www\.)?shy-example\.com/$")
        audit, _, tls_calls = run(tmp_path, clock, host="shy-example.com")
    assert not other.called and tls_calls == []
    assert audit.run.status is RunStatus.ROBOTS_DISALLOWED and audit.run.needs_manual_review
    assert audit.score.score is None


def test_blocked_site_makes_html_checks_unknown(tmp_path: Path) -> None:
    clock = FakeClock()
    challenge = "<html><title>Just a moment...</title></html>"
    with respx.mock(assert_all_called=False) as mock:
        no_robots(mock)
        mock.get(url__regex=r"https?://(www\.)?guarded-example\.com/$").mock(
            return_value=httpx.Response(403, text=challenge)
        )
        audit, _, _ = run(tmp_path, clock, host="guarded-example.com")
    got = statuses(audit)
    assert audit.run.status is RunStatus.BLOCKED
    assert got["seo.title"] is Status.UNKNOWN and got["mobile.viewport"] is Status.UNKNOWN
    assert audit.score.score is None


def test_unreachable_retries_after_60_seconds(tmp_path: Path) -> None:
    clock = FakeClock()
    with respx.mock(assert_all_called=False) as mock:
        mock.get(url__regex=r".*dead-example\.com/.*").mock(
            side_effect=httpx.ConnectError("[Errno -2] Name or service not known")
        )
        audit, _, tls_calls = run(tmp_path, clock, host="dead-example.com")
    assert 60.0 in clock.sleeps
    assert audit.snapshot.connection_failed_twice
    assert tls_calls == []
    # PSI was not asked here (psi=None), so we must not claim unreachable.
    assert audit.run.status is RunStatus.BLOCKED


def test_js_shell_needs_render(tmp_path: Path) -> None:
    clock = FakeClock()
    shell = (FIXTURES / "html" / "js_shell.html").read_text()
    with respx.mock(assert_all_called=False) as mock:
        no_robots(mock)
        mock.get(url__regex=r"https?://(www\.)?spa-example\.com/$").mock(
            return_value=httpx.Response(200, text=shell)
        )
        audit, _, _ = run(tmp_path, clock, host="spa-example.com")
    assert audit.run.status is RunStatus.NEEDS_RENDER
    assert statuses(audit)["seo.title"] is Status.UNKNOWN


@pytest.mark.parametrize(
    ("our_fetch_failed", "psi_loaded", "expected"),
    [
        (True, False, RunStatus.UNREACHABLE),  # both we and Google failed to load it
        (True, True, RunStatus.BLOCKED),  # geo-block: Google loads it, we cannot
        (True, None, RunStatus.BLOCKED),  # PSI could not tell us: never claim unreachable
        (False, False, RunStatus.PARTIAL),  # we loaded it, PSI failed
        (False, True, RunStatus.COMPLETE),
    ],
)
def test_unreachable_needs_psi_to_agree(our_fetch_failed, psi_loaded, expected) -> None:
    psi = PsiResult(fetched_at=FIXED_NOW) if psi_loaded else None
    snap = healthy(
        connection_failed_twice=our_fetch_failed, psi_requested=True, psi_loaded=psi_loaded, psi=psi
    )
    assert decide_run_status(snap) is expected


def _answer(url: str, status: int | None) -> Fetched:
    return Fetched(url, url, status, error=None if status else "tls")


@pytest.mark.parametrize(
    ("https", "http", "www", "expected"),
    [
        (None, 404, None, RunStatus.UNREACHABLE),  # cert error + host's 404 page
        (None, 409, 409, RunStatus.UNREACHABLE),  # Cloudflare "DNS resolution error"
        (500, 502, None, RunStatus.UNREACHABLE),
        (404, 404, 200, RunStatus.COMPLETE),  # the www twin still serves the site
        (None, 403, None, RunStatus.COMPLETE),  # 403 may be bot blocking: never dead
        (401, 429, None, RunStatus.COMPLETE),
    ],
)
def test_error_page_on_every_address_is_unreachable(https, http, www, expected) -> None:
    snap = healthy(
        https=_answer("https://x.com/", https),
        http=_answer("http://x.com/", http),
        www=_answer("https://www.x.com/", www),
    )
    assert decide_run_status(snap) is expected


def test_blocked_is_never_called_dead() -> None:
    snap = healthy(http=_answer("http://x.com/", 503), blocked=True)
    snap.https = _answer("https://x.com/", 503)
    assert decide_run_status(snap) is RunStatus.BLOCKED


def test_robots_beats_everything() -> None:
    snap = healthy(
        https=Fetched("https://x.com/", "https://x.com/", None, error="robots_disallowed")
    )
    assert decide_run_status(snap) is RunStatus.ROBOTS_DISALLOWED


URLSET = '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"></urlset>'


def test_snapshot_uses_sitemap_listed_in_robots_and_gunzips_it(tmp_path: Path) -> None:
    import gzip

    clock = FakeClock()
    urlset = b'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"></urlset>'
    with respx.mock(assert_all_called=False) as mock:
        mock.get(url__regex=r"https?://(www\.)?map-example\.com/$").mock(
            return_value=httpx.Response(200, text=GOOD)
        )
        mock.get(url__regex=r".*map-example\.com/robots\.txt$").mock(
            return_value=httpx.Response(
                200, text="User-agent: *\nAllow: /\nSitemap: https://map-example.com/sm.xml.gz"
            )
        )
        listed = mock.get("https://map-example.com/sm.xml.gz").mock(
            return_value=httpx.Response(200, content=gzip.compress(urlset))
        )
        default = mock.get("https://map-example.com/sitemap.xml")
        audit, _, _ = run(tmp_path, clock, host="map-example.com")
    assert listed.called and not default.called
    assert statuses(audit)["seo.sitemap"] is Status.PASS
    assert statuses(audit)["seo.robots_txt"] is Status.PASS


def test_relative_sitemap_line_in_robots_is_resolved(tmp_path: Path) -> None:
    # Seen in the wild: "Sitemap: /sitemap.xml" crashed the whole site's audit.
    clock = FakeClock()
    with respx.mock(assert_all_called=False) as mock:
        mock.get(url__regex=r"https?://(www\.)?map-example\.com/$").mock(
            return_value=httpx.Response(200, text=GOOD)
        )
        mock.get(url__regex=r".*map-example\.com/robots\.txt$").mock(
            return_value=httpx.Response(200, text="User-agent: *\nAllow: /\nSitemap: /sm.xml")
        )
        listed = mock.get("https://map-example.com/sm.xml").mock(
            return_value=httpx.Response(200, text=URLSET)
        )
        audit, _, _ = run(tmp_path, clock, host="map-example.com")
    assert listed.called
    assert statuses(audit)["seo.sitemap"] is Status.PASS


def test_snapshot_fetches_contact_page_and_probes_links(tmp_path: Path) -> None:
    clock = FakeClock()
    home = (
        '<html><body><a href="/about-us">About</a> <a href="/contact-us">Contact</a>'
        '<a href="/services">Services</a><a href="https://partner-example.org/">Partner</a>'
        '<a href="mailto:x@y.com">Mail</a><footer>© 2026</footer></body></html>'
    )
    contact = "<p>Call (706) 235-2269</p><form><textarea></textarea><button>Send</button></form>"
    with respx.mock(assert_all_called=False) as mock:
        no_robots(mock)
        mock.get(url__regex=r"https?://(www\.)?nap-example\.com/$").mock(
            return_value=httpx.Response(200, text=home)
        )
        contact_route = mock.get("https://nap-example.com/contact-us").mock(
            return_value=httpx.Response(200, text=contact)
        )
        mock.head(url__regex=r"https://nap-example\.com/(about-us|contact-us)").mock(
            return_value=httpx.Response(200)
        )
        mock.head("https://nap-example.com/services").mock(return_value=httpx.Response(404))
        mock.get("https://nap-example.com/services").mock(return_value=httpx.Response(404))
        mock.head("https://partner-example.org/").mock(return_value=httpx.Response(200))
        target = SiteTarget("nap-example.com", "nap-example.com", maps_phone="706-235-2269")
        client = make_client(tmp_path, clock)
        audit = audit_site(
            target,
            client,
            CONFIG,
            now=clock.now,
            tls_check=lambda h, n: valid_tls(),
            sleep=clock.sleep,
        )
    snap = audit.snapshot
    assert contact_route.called and snap.contact_source == "contact"
    assert [p.url for p in snap.link_probes or []] == [
        "https://nap-example.com/about-us",
        "https://nap-example.com/contact-us",
        "https://nap-example.com/services",
        "https://partner-example.org/",
    ]
    got = statuses(audit)
    assert got["contact.phone_visible"] is Status.PASS  # found on the contact page
    assert got["contact.form"] is Status.PASS
    assert got["contact.nap_phone_match"] is Status.PASS
    assert got["freshness.broken_links"] is Status.FAIL  # /services 404, twice
    assert got["freshness.copyright_year"] is Status.PASS


def test_no_links_skips_probes(tmp_path: Path) -> None:
    clock = FakeClock()
    with respx.mock(assert_all_called=False) as mock:
        no_robots(mock)
        mock.get(url__regex=r"https?://(www\.)?fast-example\.com/$").mock(
            return_value=httpx.Response(200, text='<a href="/x">x</a>')
        )
        probe = mock.head("https://fast-example.com/x")
        target = SiteTarget("fast-example.com", "fast-example.com")
        audit = audit_site(
            target,
            make_client(tmp_path, clock),
            CONFIG,
            now=clock.now,
            tls_check=lambda h, n: valid_tls(),
            sleep=clock.sleep,
            probe_links=False,
        )
    assert not probe.called and audit.snapshot.link_probes is None
    assert statuses(audit)["freshness.broken_links"] is Status.UNKNOWN


def psi_client(tmp_path: Path, clock: FakeClock):
    from site_audit.fetch.cache import Cache
    from site_audit.fetch.psi import PsiClient

    return PsiClient(
        "k",
        Cache(tmp_path / "psi", 7, clock.now),
        120,
        sleep=clock.sleep,
        clock=clock,
        now=clock.now,
    )


def test_psi_failure_makes_run_partial(tmp_path: Path) -> None:
    from site_audit.fetch.psi import ENDPOINT

    clock = FakeClock()
    with respx.mock(assert_all_called=False) as mock:
        no_robots(mock)
        mock.get(url__regex=r"https?://(www\.)?psi-example\.com/$").mock(
            return_value=httpx.Response(200, text=GOOD)
        )
        mock.get(ENDPOINT).mock(return_value=httpx.Response(500, json={"error": {"code": 500}}))
        target = SiteTarget("psi-example.com", "psi-example.com")
        audit = audit_site(
            target,
            make_client(tmp_path, clock),
            CONFIG,
            now=clock.now,
            tls_check=lambda h, n: valid_tls(),
            sleep=clock.sleep,
            psi=psi_client(tmp_path, clock),
        )
    assert audit.run.status is RunStatus.PARTIAL and audit.run.needs_manual_review
    assert statuses(audit)["mobile.psi_score"] is Status.UNKNOWN
    assert "PSI:" in (audit.run.note or "")


def test_confirmed_unreachable_needs_psi_failure_too(tmp_path: Path) -> None:
    from site_audit.fetch.psi import ENDPOINT

    clock = FakeClock()
    runtime_error = json_fixture("psi_runtime_error.json")
    with respx.mock(assert_all_called=False) as mock:
        mock.get(url__regex=r".*gone-example\.com/.*").mock(
            side_effect=httpx.ConnectError("[Errno -2] Name or service not known")
        )
        psi_route = mock.get(ENDPOINT).mock(return_value=httpx.Response(200, json=runtime_error))
        target = SiteTarget("gone-example.com", "gone-example.com")
        audit = audit_site(
            target,
            make_client(tmp_path, clock),
            CONFIG,
            now=clock.now,
            tls_check=lambda h, n: valid_tls(),
            sleep=clock.sleep,
            psi=psi_client(tmp_path, clock),
        )
    assert "url=https%3A%2F%2Fgone-example.com%2F" in str(psi_route.calls.last.request.url)
    assert audit.run.status is RunStatus.UNREACHABLE
    assert audit.score.score == 0
    reach = next(r for r in audit.results if r.check_id == "reach.reachable")
    assert reach.status is Status.FAIL and "Nov 18, 2026" in reach.finding


def json_fixture(name: str) -> dict:
    import json

    return json.loads((FIXTURES / name).read_text())


def test_error_pages_for_us_but_a_real_page_for_google_is_blocked_not_dead() -> None:
    # The real case: a US site answered our Romanian requests with 404 pages, while
    # Google's test (from the US) got a 200 and a normal page.
    def snap(google_ok: bool | None):
        return healthy(
            https=_answer("https://x.com/", 404),
            http=_answer("http://x.com/", 404),
            www=_answer("https://www.x.com/", 404),
            psi=PsiResult(fetched_at=FIXED_NOW, performance=99, http_ok=google_ok),
        )

    assert decide_run_status(snap(True)) is RunStatus.BLOCKED
    assert decide_run_status(snap(False)) is RunStatus.UNREACHABLE
    assert decide_run_status(snap(None)) is RunStatus.UNREACHABLE
