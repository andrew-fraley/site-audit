"""Turn a messy URL cell into a clean URL, a host, and a site key (SPEC 4.3). No network.

The rules are deliberately small and table-tested (tests/test_urls.py). Anything
we cannot confidently read as a public web address is rejected with a reason,
never guessed at.
"""

import ipaddress
import re
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit

# Several URLs in one cell are split on these; the first one wins.
_SEPARATORS = re.compile(r"[\s,;|]+")
_TRAILING_JUNK = ")];,.\"'"
_LEADING_JUNK = "(<[\"'"
_NOT_WEB_SCHEMES = ("mailto:", "tel:", "sms:", "javascript:", "data:")
_TRACKING_PARAMS = {"gclid", "fbclid", "msclkid", "otppartnerid", "campaignid"}
# One DNS label after IDN encoding. Underscores appear in some real subdomains.
_LABEL = re.compile(r"^[a-z0-9_]([a-z0-9_-]{0,61}[a-z0-9_])?$")
_DEFAULT_PORTS = {"http": 80, "https": 443}


class InvalidUrl(ValueError):
    """The cell cannot be read as a public web address. str(exc) is the reason."""


@dataclass(frozen=True)
class NormalizedUrl:
    url_norm: str  # cleaned URL; the original path is kept
    host: str  # lowercase, punycode, no port
    site_key: str  # host without a leading "www."; one site per key
    homepage: str  # scheme://host[:port]/ ; the audit target is always the homepage
    path: str  # path of url_norm, used for "host/path" list entries


def site_key_for(host: str) -> str:
    """`www.x.com` and `x.com` are one site; other subdomains are separate sites."""
    rest = host.removeprefix("www.")
    return rest if "." in rest else host


def normalize_url(raw: str) -> NormalizedUrl:
    """Clean one URL cell. Raises InvalidUrl with a short reason."""
    candidate = _first_candidate(raw)
    lower = candidate.lower()
    if lower.startswith(_NOT_WEB_SCHEMES):
        raise InvalidUrl(f"not a web address ({lower.split(':', 1)[0]}: link)")
    candidate = candidate.removeprefix("//")
    if "://" in candidate:
        scheme = candidate.split("://", 1)[0].lower()
        if scheme not in ("http", "https"):
            raise InvalidUrl(f"unsupported scheme {scheme!r}")
    elif "@" in candidate.split("/", 1)[0]:
        raise InvalidUrl("looks like an email address")
    else:
        candidate = "https://" + candidate

    parts = urlsplit(candidate)
    if "@" in parts.netloc:
        raise InvalidUrl("address contains an email-style '@'")
    try:
        port = parts.port
    except ValueError as exc:
        raise InvalidUrl("invalid port") from exc
    host = _clean_host(parts.hostname or "")
    scheme = parts.scheme.lower()

    netloc = host if port in (None, _DEFAULT_PORTS[scheme]) else f"{host}:{port}"
    path = parts.path or "/"
    query = _strip_tracking(parts.query)
    return NormalizedUrl(
        url_norm=urlunsplit((scheme, netloc, path, query, "")),
        host=host,
        site_key=site_key_for(host),
        homepage=f"{scheme}://{netloc}/",
        path=path,
    )


def matches_entry(host: str, path: str, entry: str) -> bool:
    """Does a host (and path) match one list entry?

    Entry forms: `example.com` (also matches subdomains), `.gov` (a TLD),
    `google.com/maps` (host plus path prefix).
    """
    if entry.startswith("."):
        return host.endswith(entry)
    domain, _, prefix = entry.partition("/")
    if host != domain and not host.endswith("." + domain):
        return False
    return not prefix or path.lower().startswith("/" + prefix)


def _first_candidate(raw: str) -> str:
    text = raw.strip().strip("\"'").strip()
    for token in _SEPARATORS.split(text):
        token = token.lstrip(_LEADING_JUNK).rstrip(_TRAILING_JUNK)
        if token:
            return token
    raise InvalidUrl("blank")


def _clean_host(host: str) -> str:
    host = host.rstrip(".")
    if not host:
        raise InvalidUrl("no host name")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise InvalidUrl("IP address, not a domain name")
    if host == "localhost" or host.endswith(".localhost"):
        raise InvalidUrl("localhost")
    try:
        host = host.encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise InvalidUrl("host name cannot be encoded") from exc
    labels = host.split(".")
    if len(labels) < 2:
        raise InvalidUrl("single-label host (no domain)")
    if not all(_LABEL.match(label) for label in labels) or labels[-1].isdigit():
        raise InvalidUrl("host name has invalid characters")
    return host


def _strip_tracking(query: str) -> str:
    # Filter the raw pieces instead of re-encoding, so kept parameters stay byte-identical.
    kept = []
    for piece in query.split("&"):
        key = piece.split("=", 1)[0].lower()
        if piece and not key.startswith("utm_") and key not in _TRACKING_PARAMS:
            kept.append(piece)
    return "&".join(kept)
