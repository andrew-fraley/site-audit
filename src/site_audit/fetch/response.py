"""What one fetch produced, and how it is stored in the cache. Plain data, no I/O."""

from dataclasses import asdict, dataclass, field
from typing import Any

from site_audit.fetch.detect import BLOCKING_STATUSES, looks_like_challenge
from site_audit.models import Hop


@dataclass
class Response:
    """What happened for one URL. Facts only; checks decide what they mean."""

    url: str  # as requested
    final_url: str
    status: int | None  # None when no HTTP response arrived (see error)
    headers: dict[str, str] = field(default_factory=dict)  # lowercase keys
    body: bytes = b""
    chain: list[Hop] = field(default_factory=list)  # every hop, the final one included
    error: str | None = None  # timeout|dns|connect|tls|robots_disallowed|redirect_loop|...
    truncated: bool = False  # body hit max_body_bytes
    challenge: bool = False  # body or headers match a bot-challenge page
    retried: bool = False  # bot ladder step 2 ran
    from_cache: bool = False
    ttfb_ms: int | None = None  # time to the final response's headers
    elapsed_ms: int = 0
    fetched_at: str = ""

    @property
    def blocked(self) -> bool:
        """Still a challenge or 403/429/503 (after the one ladder retry, where it applies)."""
        return self.error is None and (self.challenge or self.status in BLOCKING_STATUSES)

    def text(self) -> str:
        charset = self.headers.get("content-type", "").partition("charset=")[2].split(";")[0]
        try:
            return self.body.decode(charset.strip().strip('"') or "utf-8")
        except (LookupError, UnicodeDecodeError):
            return self.body.decode("cp1252", errors="replace")


@dataclass
class FetchLogEntry:
    """One row for the fetch_log table; the pipeline saves these with the site's run."""

    url: str
    status_code: int | None
    error: str | None
    elapsed_ms: int
    from_cache: bool
    fetched_at: str
    via: str = "http"


def to_meta(resp: Response) -> dict[str, Any]:
    meta = asdict(resp)
    del meta["body"], meta["url"], meta["from_cache"]
    meta["chain"] = [[hop.url, hop.status] for hop in resp.chain]
    return meta


def from_meta(url: str, body: bytes, meta: dict[str, Any]) -> Response:
    chain = [Hop(u, s) for u, s in meta.pop("chain")]
    resp = Response(url=url, body=body, chain=chain, from_cache=True, **meta)
    # Re-judge with today's signatures: an entry cached before a new one was added
    # (AWS WAF's empty 202) must not keep passing as a real page.
    resp.challenge = looks_like_challenge(resp.headers, resp.text())
    return resp
