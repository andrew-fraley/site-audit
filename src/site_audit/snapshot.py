"""Build one SiteSnapshot from the fixed per-site page budget (SPEC 6.1). No judging here.

Budget so far: the https homepage, the http variant, the www/non-www variant, a
TLS handshake, robots.txt, the sitemap, one contact (or about) page, link probes,
and one PageSpeed Insights run.
"""

import zlib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import urljoin, urlsplit

from site_audit.config import LinksConfig
from site_audit.fetch.detect import is_js_shell
from site_audit.fetch.http import PoliteClient
from site_audit.fetch.probes import probe_links
from site_audit.fetch.psi import PsiClient
from site_audit.fetch.response import Response
from site_audit.fetch.robots import parse_robots
from site_audit.models import Fetched, SiteSnapshot, TlsInfo
from site_audit.page import Page

# SPEC 6.5: a site is only a candidate for "unreachable" after a second failed try this
# long after the first, so a brief outage or a slow DNS answer doesn't count.
UNREACHABLE_RETRY_WAIT = 60.0
# Errors where no HTTP answer arrived at all. A TLS error is not one: the host answered.
_NO_ANSWER = {"dns", "connect", "timeout"}
MAX_SITEMAP_BYTES = 10_000_000  # unpacked size limit for a gzipped sitemap


@dataclass
class SiteTarget:
    """One site to audit: the host as written in the input, plus row context."""

    site_key: str
    host: str  # e.g. "www.example.com" or "example.com"
    name: str | None = None
    row_key: str | None = None
    maps_phone: str | None = None


def build_snapshot(
    target: SiteTarget,
    client: PoliteClient,
    now: datetime,
    tls_check: Callable[[str, datetime], TlsInfo],
    sleep: Callable[[float], None],
    links: LinksConfig | None = None,  # None: skip link probes (--no-links)
    psi: PsiClient | None = None,  # None: skip PageSpeed Insights (--no-psi)
) -> SiteSnapshot:
    snap = SiteSnapshot(
        site_key=target.site_key,
        fetched_at=now,
        name=target.name,
        row_key=target.row_key,
        maps_phone=target.maps_phone,
    )
    https = client.get(f"https://{target.host}/")
    snap.https = _fetched(https)
    if https.error == "robots_disallowed":
        return snap  # SPEC 6.2: no further raw fetches for this site
    http = client.get(f"http://{target.host}/")
    if _no_answer(https) and _no_answer(http):
        sleep(UNREACHABLE_RETRY_WAIT)
        https, http = client.get(f"https://{target.host}/"), client.get(f"http://{target.host}/")
        snap.https = _fetched(https)
        snap.connection_failed_twice = _no_answer(https) and _no_answer(http)
        snap.notes.append(f"Retried after {UNREACHABLE_RETRY_WAIT:.0f} s: no answer on first try.")
    snap.http = _fetched(http)

    if twin := _www_twin(target):
        snap.www = _fetched(client.get(f"https://{twin}/"))

    # Prefer the address that serves a real page: some servers answer https with an error
    # page while http serves the site. Otherwise take the first that answered at all.
    answered = [r for r in (https, http) if r.status is not None]
    homepage = next((r for r in answered if _real_page(r)), answered[0] if answered else None)
    if homepage is not None:
        snap.final_url = homepage.final_url
        snap.blocked = homepage.blocked
        if not homepage.blocked:  # a challenge page is not the site's content
            snap.homepage = _page(homepage)
        final_site = urlsplit(homepage.final_url).hostname or ""
        if final_site.removeprefix("www.") != target.site_key:
            snap.notes.append(f"redirect.cross_domain: {target.host} -> {final_site}")

    if snap.homepage is not None and homepage is not None:
        _fetch_robots_and_sitemap(snap, client, _origin(homepage.final_url))
        _fetch_contact_page(snap, client)
        if links is not None:
            snap.link_probes = probe_links(client, _links_to_probe(snap, links))

    if psi is not None:
        # PSI runs even when our own fetch failed or was blocked: Google's view is the
        # cross-check for "unreachable" (SPEC 6.5). It tests the page visitors end up on.
        outcome = psi.run(snap.final_url or f"https://{target.host}/")
        snap.psi_requested = True
        snap.psi, snap.psi_loaded, snap.psi_error = outcome.result, outcome.loaded, outcome.error

    if https.error not in _NO_ANSWER | {"robots_disallowed"}:
        tls_host = _tls_host(target, homepage)
        client.wait_turn(tls_host)  # the handshake is a connection too; keep the spacing
        snap.tls = tls_check(tls_host, now)
    return snap


def _fetch_robots_and_sitemap(snap: SiteSnapshot, client: PoliteClient, origin: str) -> None:
    robots = client.get(f"{origin}/robots.txt", kind="robots")  # usually a cache hit by now
    snap.robots_fetch = _fetched(robots)
    sitemap_url = f"{origin}/sitemap.xml"
    if _ok(robots):
        snap.robots_txt = robots.text()
        listed = parse_robots(robots.status, snap.robots_txt).sitemaps
        # "Sitemap: /sitemap.xml" is common even though RFC 9309 wants a full URL.
        sitemap_url = urljoin(f"{origin}/", listed[0]) if listed else sitemap_url
    sitemap = client.get(sitemap_url, kind="sitemap")
    snap.sitemap_fetch = _fetched(sitemap)
    if _ok(sitemap):
        snap.sitemap, overflow = _unpack(sitemap.body)
        snap.sitemap_fetch.truncated = sitemap.truncated or overflow


def _fetch_contact_page(snap: SiteSnapshot, client: PoliteClient) -> None:
    """Fetch the homepage's "contact" link, or its "about" link when there is none."""
    assert snap.homepage is not None
    contact = about = None
    for url, text in snap.homepage.links():
        if not _same_site(url, snap.site_key) or _is_homepage(url):
            continue
        words = f"{text} {urlsplit(url).path}".lower()
        contact = contact or (url if "contact" in words else None)
        about = about or (url if "about" in words else None)
    snap.contact_link = contact
    target = contact or about
    if target is None:
        return
    snap.contact_source = "contact" if contact else "about"
    resp = client.get(target)
    snap.contact_fetch = _fetched(resp)
    if resp.status is not None and not resp.blocked:
        snap.contact_page = _page(resp)


def _links_to_probe(snap: SiteSnapshot, links: LinksConfig) -> list[tuple[str, bool]]:
    """Unique http(s) homepage links: up to max_internal on this site, max_external elsewhere."""
    assert snap.homepage is not None
    internal: list[str] = []
    external: list[str] = []
    for url, _text in snap.homepage.links():
        if urlsplit(url).scheme not in ("http", "https") or url in internal or url in external:
            continue
        bucket, limit = (
            (internal, links.max_internal)
            if _same_site(url, snap.site_key)
            else (external, links.max_external)
        )
        if len(bucket) < limit:
            bucket.append(url)
    return [(u, True) for u in internal] + [(u, False) for u in external]


def _same_site(url: str, site_key: str) -> bool:
    host = (urlsplit(url).hostname or "").removeprefix("www.")
    return host == site_key.removeprefix("www.")


def _is_homepage(url: str) -> bool:
    return urlsplit(url).path in ("", "/")


def _unpack(body: bytes) -> tuple[str, bool]:
    """Sitemap text, gunzipping .xml.gz bodies with a size limit. Returns (text, truncated)."""
    if body[:2] != b"\x1f\x8b":
        return body.decode("utf-8", errors="replace"), False
    unzip = zlib.decompressobj(16 + zlib.MAX_WBITS)
    try:
        data = unzip.decompress(body, MAX_SITEMAP_BYTES)
    except zlib.error:
        return "", True  # a cut-off or damaged archive: unreadable, not "missing"
    return data.decode("utf-8", errors="replace"), bool(unzip.unconsumed_tail)


def _ok(resp: Response) -> bool:
    return resp.error is None and resp.status is not None and 200 <= resp.status < 300


def _origin(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


def _fetched(resp: Response) -> Fetched:
    return Fetched(
        url=resp.url,
        final_url=resp.final_url,
        status=resp.status,
        chain=resp.chain,
        error=resp.error,
        blocked=resp.blocked,
        ttfb_ms=resp.ttfb_ms,
        truncated=resp.truncated,
    )


def _page(resp: Response) -> Page:
    html = resp.text()
    ok = resp.status is not None and 200 <= resp.status < 300
    return Page(
        url=resp.final_url,
        status=resp.status or 0,
        html=html,
        headers=resp.headers,
        is_unrendered_shell=ok and is_js_shell(html),  # no rendering (G5)
    )


def _no_answer(resp: Response) -> bool:
    return resp.error in _NO_ANSWER


def _www_twin(target: SiteTarget) -> str | None:
    """The other spelling of the host, only for bare and www hosts (not other subdomains)."""
    if target.host == target.site_key:
        return f"www.{target.host}"
    if target.host == f"www.{target.site_key}":
        return target.site_key
    return None


def _real_page(resp: Response) -> bool:
    return resp.status is not None and 200 <= resp.status < 300 and not resp.blocked


def _tls_host(target: SiteTarget, homepage: Response | None) -> str:
    # Check the certificate visitors actually end up on, when that is an https URL.
    if homepage is not None and homepage.final_url.startswith("https://"):
        return urlsplit(homepage.final_url).hostname or target.host
    return target.host
