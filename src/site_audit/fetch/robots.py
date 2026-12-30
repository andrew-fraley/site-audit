"""robots.txt parsing and matching per RFC 9309 (SPEC 6.2).

Written here instead of using urllib.robotparser because the stdlib parser
ignores `*`/`$` wildcards and applies the first matching rule rather than the
most specific one, which could let us fetch a page a site asked us to skip.
"""

import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit

AGENT_TOKEN = "site-audit"  # the product token our user agent starts with


@dataclass
class Robots:
    """One host's robots.txt as fetched. Rules are kept per lowercase user-agent token."""

    status: int | None  # None: the request itself failed (no HTTP response)
    error: str | None = None  # why it failed (dns, timeout, ...) when status is None
    groups: dict[str, list[tuple[bool, str]]] = field(default_factory=dict)  # (allow?, pattern)
    sitemaps: list[str] = field(default_factory=list)

    def allows(self, url: str, agent: str = AGENT_TOKEN) -> bool:
        """May we fetch this URL?

        A 4xx or 5xx means no usable rules: allow all. (RFC 9309 treats 5xx as
        disallow-all; it is treated like a 404.) With no
        response at all, nothing is allowed; the client reports the real error instead.
        """
        parts = urlsplit(url)
        path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        if path == "/robots.txt":
            return True
        if self.status is None:
            return False
        if self.status >= 400:
            return True
        rules = self.groups.get(agent.lower(), self.groups.get("*", []))
        best: tuple[int, bool] | None = None  # (pattern length, allow?)
        for allow, pattern in rules:
            if _matches(pattern, path):
                candidate = (len(pattern), allow)
                # Longest pattern wins; on a tie, allow wins (RFC 9309 2.2.2).
                if best is None or candidate > best:
                    best = candidate
        return best is None or best[1]


def parse_robots(status: int | None, body: str, error: str | None = None) -> Robots:
    """Build Robots from a response. Only a 2xx body is parsed."""
    robots = Robots(status=status, error=error)
    if status is None or not 200 <= status < 300:
        return robots
    agents: list[str] = []
    last_was_rule = False
    for raw in body.splitlines():
        line = raw.split("#", 1)[0].strip()
        key, sep, value = line.partition(":")
        if not sep:
            continue
        key, value = key.strip().lower(), value.strip()
        if key == "user-agent":
            if last_was_rule:  # a user-agent after rules starts a new group
                agents, last_was_rule = [], False
            agents.append(value.lower())
        elif key in ("allow", "disallow"):
            last_was_rule = True
            if value:  # an empty Disallow means "nothing disallowed"
                for agent in agents:
                    robots.groups.setdefault(agent, []).append((key == "allow", value))
            else:
                for agent in agents:
                    robots.groups.setdefault(agent, [])
        elif key == "sitemap" and value:
            robots.sitemaps.append(value)
    return robots


def _matches(pattern: str, path: str) -> bool:
    anchored = pattern.endswith("$")
    body = pattern[:-1] if anchored else pattern
    regex = ".*".join(re.escape(piece) for piece in body.split("*"))
    return re.match(regex + ("$" if anchored else ""), path) is not None
