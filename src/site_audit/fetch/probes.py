"""Check that homepage links still answer (SPEC 6.1, M6). Records outcomes; never judges.

HEAD first (cheap), GET when a server refuses HEAD, and one fresh GET retry of any
404/410/DNS answer, so a single bad moment never counts as a broken link.
"""

from site_audit.fetch.http import PoliteClient
from site_audit.fetch.response import Response
from site_audit.models import LinkProbe

# Statuses that often mean "HEAD not supported here" rather than "missing".
_HEAD_REFUSED = {400, 403, 405, 501}
# Outcomes that would count as broken, so they get one more look before being kept.
_BROKEN_STATUSES = {404, 410}
_NO_FALLBACK = {"robots_disallowed", "dns"}  # GET would not change these


def probe_links(client: PoliteClient, urls: list[tuple[str, bool]]) -> list[LinkProbe]:
    """Probe (url, is_internal) pairs in order. The client handles spacing and robots."""
    return [_probe(client, url, internal) for url, internal in urls]


def _probe(client: PoliteClient, url: str, internal: bool) -> LinkProbe:
    method = "HEAD"
    resp = client.get(url, kind="probe", method=method)
    if resp.status in _HEAD_REFUSED or (resp.status is None and resp.error not in _NO_FALLBACK):
        method = "GET"
        resp = client.get(url, kind="probe", method=method)
    retried = False
    if _looks_broken(resp):
        # The second look is always a GET: a few servers answer HEAD with 404 for pages
        # that load fine, and a broken link is only kept if a real page request agrees.
        retried, method = True, "GET"
        resp = client.get(url, kind="probe", method=method, refresh=True)
    return LinkProbe(url, internal, resp.status, resp.error, method, retried)


def _looks_broken(resp: Response) -> bool:
    return resp.status in _BROKEN_STATUSES or resp.error == "dns"
