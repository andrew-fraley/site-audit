"""Hand-built snapshots for check tests: variants, TLS, and pages without any fetching."""

from datetime import timedelta
from typing import Any

from conftest import FIXED_NOW, make_snapshot

from site_audit.models import Fetched, Hop, SiteSnapshot, TlsError, TlsInfo

SITE = "example-accounting.com"


def fetched(url: str, *hops: tuple[str, int], error: str | None = None, **extra: Any) -> Fetched:
    """A variant fetch. hops = (url, status) pairs, final one last; none means it failed."""
    chain = [Hop(u, s) for u, s in hops]
    final_url, status = (hops[-1][0], hops[-1][1]) if hops else (url, None)
    return Fetched(url=url, final_url=final_url, status=status, chain=chain, error=error, **extra)


def good_https() -> Fetched:
    return fetched(f"https://{SITE}/", (f"https://{SITE}/", 200), ttfb_ms=180)


def good_http() -> Fetched:
    return fetched(f"http://{SITE}/", (f"http://{SITE}/", 301), (f"https://{SITE}/", 200))


def valid_tls(days: int = 90) -> TlsInfo:
    return TlsInfo(valid=True, not_after=FIXED_NOW + timedelta(days=days), days_left=days)


def bad_tls(kind: TlsError) -> TlsInfo:
    return TlsInfo(valid=False, error_kind=kind, error=str(kind))


def healthy(html_file: str = "good.html", **fields: Any) -> SiteSnapshot:
    """A site where everything works; override any field to break one thing."""
    snap = make_snapshot(html_file)
    snap.https, snap.http = good_https(), good_http()
    snap.www = fetched(
        f"https://www.{SITE}/", (f"https://www.{SITE}/", 301), (f"https://{SITE}/", 200)
    )
    snap.final_url, snap.tls = f"https://{SITE}/", valid_tls()
    if snap.homepage is not None:
        snap.homepage.headers = {"strict-transport-security": "max-age=31536000"}
    for key, value in fields.items():
        setattr(snap, key, value)
    return snap
