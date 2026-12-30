"""Recognize bot challenges and JavaScript shells in a raw response (SPEC 6.5, 6.6).

These describe what came back; they never decide what it means for the site.
"""

import re
from datetime import datetime
from email.utils import parsedate_to_datetime

from site_audit.page import Page

BLOCKING_STATUSES = {403, 429, 503}
# Lowercase substrings of known challenge pages (Cloudflare, Sucuri, Imperva/Incapsula,
# DataDome, PerimeterX). Kept specific so a normal page that mentions Cloudflare is not
# mistaken for a challenge.
CHALLENGE_MARKERS = (
    "<title>just a moment...</title>",
    "cf-chl",
    "cf_chl_",  # Cloudflare also writes its tokens with underscores (__cf_chl_f_tk)
    "attention required! | cloudflare",
    "sucuri website firewall",
    "_incapsula_resource",
    "incapsula incident id",
    "captcha-delivery.com",  # DataDome
    "px-captcha",  # PerimeterX
)
SHELL_TEXT_LIMIT = 200
_SPA_ROOT_IDS = {"root", "app", "__next"}
_NOSCRIPT_JS = re.compile(
    r"javascript.{0,40}(enable|required|turn on|need)|enable.{0,20}javascript",
    re.IGNORECASE | re.DOTALL,
)


def looks_like_challenge(headers: dict[str, str], body: str) -> bool:
    """A bot-challenge page, whatever its status code."""
    if headers.get("cf-mitigated", "").lower() == "challenge":
        return True
    # AWS WAF answers a challenge with HTTP 202 and an empty body; only this header says so.
    if headers.get("x-amzn-waf-action", "").lower() in ("challenge", "captcha"):
        return True
    lowered = body[:50_000].lower()  # markers sit near the top; skip huge bodies
    return any(marker in lowered for marker in CHALLENGE_MARKERS)


def is_js_shell(html: str) -> bool:
    """Under 200 visible characters AND an SPA root or a 'please enable JavaScript' notice."""
    page = Page(url="", status=200, html=html)
    if len(page.visible_text) >= SHELL_TEXT_LIMIT:
        return False
    soup = page.soup
    if soup.find(id=lambda value: value in _SPA_ROOT_IDS):
        return True
    if soup.find(attrs={"ng-app": True}) or soup.find(attrs={"data-ng-app": True}):
        return True
    return any(_NOSCRIPT_JS.search(tag.get_text()) for tag in soup.find_all("noscript"))


def retry_after_seconds(value: str | None, now: datetime) -> float | None:
    """Parse Retry-After (seconds or an HTTP date). None if absent or unreadable."""
    if not value:
        return None
    value = value.strip()
    if value.isdigit():
        return float(value)
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    return max(0.0, (when - now).total_seconds())


_DNS_HINTS = (
    "name or service not known",
    "nodename nor servname",
    "name resolution",
    "getaddrinfo",
    "no address associated",
)


def connect_error_kind(exc: Exception) -> str:
    """dns, tls or connect, from the text of a connection error."""
    message = str(exc).lower()
    if any(hint in message for hint in _DNS_HINTS):
        return "dns"
    if "ssl" in message or "certificate" in message:
        return "tls"
    return "connect"
