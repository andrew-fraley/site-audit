"""Plain data shared by every layer: enums, check results, and the site snapshot (SPEC 8).

No behavior beyond tiny helpers. The fetch layer fills a SiteSnapshot, checks
read it and return CheckResults, scoring and the DB consume those.
"""

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any

from site_audit.page import Page


class Status(StrEnum):
    PASS = "pass"
    WARN = "warn"
    FAIL = "fail"
    INFO = "info"
    NA = "na"  # the check does not apply (for example, no <img> tags)
    UNKNOWN = "unknown"  # the data needed was not obtained; never a guess


class Severity(StrEnum):
    CRITICAL = "critical"
    MAJOR = "major"
    MINOR = "minor"
    INFO = "info"


class Confidence(StrEnum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class RunStatus(StrEnum):
    COMPLETE = "complete"
    PARTIAL = "partial"
    UNREACHABLE = "unreachable"
    BLOCKED = "blocked"
    ROBOTS_DISALLOWED = "robots_disallowed"
    NEEDS_RENDER = "needs_render"
    ERROR = "error"


@dataclass
class CheckResult:
    check_id: str
    category: str
    status: Status
    severity: Severity
    confidence: Confidence
    summary_eligible: bool
    finding: str  # full plain-English sentence (SPEC 12.3)
    value: str | None = None  # short value, e.g. "49" or "WordPress"
    summary_line: str | None = None  # one sentence, 25 words or fewer, for the email
    verify: str | None = None  # how a human can check it
    evidence: dict[str, Any] = field(default_factory=dict)  # debugging; psi_score: screenshot


@dataclass
class Hop:
    """One step of a redirect chain as our client saw it."""

    url: str
    status: int


# HTTP statuses that mean "you may not" rather than "broken". They can be bot blocking,
# so they never make a site dead or an https address broken.
ACCESS_REFUSED = frozenset({401, 403, 407, 429})


@dataclass
class Fetched:
    """How one URL variant (https, http, www) answered our client. Facts only."""

    url: str  # as requested
    final_url: str
    status: int | None  # None when no HTTP response arrived
    chain: list[Hop] = field(default_factory=list)  # every hop, the final one included
    error: str | None = None  # dns|connect|timeout|tls|robots_disallowed|redirect_loop|...
    blocked: bool = False  # still a challenge or 403/429/503 after the ladder
    ttfb_ms: int | None = None
    truncated: bool = False  # the body hit the size cap

    @property
    def redirects(self) -> int:
        return max(len(self.chain) - 1, 0)


@dataclass
class LinkProbe:
    """One homepage link we checked (SPEC 6.1). Facts only; freshness.broken_links judges."""

    url: str
    internal: bool
    status: int | None
    error: str | None = None
    method: str = "HEAD"  # HEAD, or GET when the server refused HEAD
    retried: bool = False  # a 404/410/DNS answer was asked again before being kept


class TlsError(StrEnum):
    """How a TLS check failed, recorded by fetch/tls.py; checks decide what it means."""

    EXPIRED = "expired"
    NOT_YET_VALID = "not_yet_valid"
    HOSTNAME_MISMATCH = "hostname_mismatch"
    SELF_SIGNED = "self_signed"
    # The server did not send its intermediate certificate. Browsers often repair this
    # by downloading it; Python does not, so a check should treat it as medium confidence.
    INCOMPLETE_CHAIN = "incomplete_chain"
    UNTRUSTED = "untrusted"
    HANDSHAKE_FAILED = "handshake_failed"
    CONNECT_FAILED = "connect_failed"


@dataclass
class TlsInfo:
    valid: bool | None  # None: we could not complete a handshake, so we cannot judge
    error_kind: TlsError | None = None
    error: str | None = None  # the raw error message, for evidence
    not_after: datetime | None = None
    days_left: int | None = None


@dataclass
class PsiResult:
    """Parsed PageSpeed Insights (mobile) result. Any missing audit stays None (SPEC 7)."""

    fetched_at: datetime
    lighthouse_version: str | None = None
    performance: int | None = None
    accessibility: int | None = None
    best_practices: int | None = None
    seo: int | None = None
    lcp_ms: float | None = None
    cls: float | None = None
    tbt_ms: float | None = None
    total_bytes: int | None = None
    screenshot: str | None = None  # Lighthouse's final mobile render, as a data: URI (JPEG)
    # Did Google's test (run from the US) get a 2xx for the page? None: not reported.
    http_ok: bool | None = None


@dataclass
class SiteSnapshot:
    """Everything checks may look at for one site. Built by snapshot.py (M4)."""

    site_key: str
    fetched_at: datetime  # checks use this, never the clock
    name: str | None = None
    row_key: str | None = None
    final_url: str | None = None
    # The three variants of the homepage URL (SPEC 6.1). www is None for sites on
    # other subdomains (shop.example.com has no www twin).
    https: Fetched | None = None
    http: Fetched | None = None
    www: Fetched | None = None
    blocked: bool = False  # the homepage was still blocked after the bot ladder
    connection_failed_twice: bool = False  # no HTTP answer at all, twice, 60 s apart
    # Decided by the pipeline before checks run; checks read it (e.g. reach.reachable).
    run_status: RunStatus = RunStatus.COMPLETE
    homepage: Page | None = None
    # The one extra page in the budget: a "contact" link, else an "about" link (SPEC 6.1).
    contact_link: str | None = None  # the homepage link that matched "contact", if any
    contact_source: str | None = None  # "contact" or "about": which link contact_page is
    contact_fetch: Fetched | None = None
    contact_page: Page | None = None
    link_probes: list[LinkProbe] | None = None  # None: probing was skipped (--no-links)
    robots_fetch: Fetched | None = None
    robots_txt: str | None = None  # body, only for a 2xx response
    sitemap_fetch: Fetched | None = None
    sitemap: str | None = None  # body (gunzipped if needed), only for a 2xx response
    tls: TlsInfo | None = None
    psi_requested: bool = False  # False with --no-psi
    psi: PsiResult | None = None
    psi_loaded: bool | None = None  # could Google load the page? None: not asked, or unknown
    psi_error: str | None = None
    maps_phone: str | None = None  # phone from the input CSV
    notes: list[str] = field(default_factory=list)
