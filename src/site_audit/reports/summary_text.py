"""The 3-5 line plain-text block to paste into an email (SPEC 12.5). Deterministic; no LLM."""

from site_audit.config import Config
from site_audit.models import RunStatus
from site_audit.reports.load import RunView
from site_audit.reports.select import strengths, top_findings

# Runs where we never read the real pages: say so instead of "nothing stood out".
UNREAD_REASONS = {
    RunStatus.BLOCKED: "the site did not let our automated check read its pages",
    RunStatus.ROBOTS_DISALLOWED: "the site's robots.txt asks automated tools not to read it",
    RunStatus.NEEDS_RENDER: "the site is built with JavaScript that our checker does not run",
}
NOTHING_STOOD_OUT = "Nothing in the automated checks stood out as a high-confidence issue."


def heading(view: RunView) -> str:
    who = f"{view.name} ({view.site_key})" if view.name else view.site_key
    return f"Quick website snapshot for {who}, checked {view.checked_on}"


def render_summary(view: RunView, config: Config) -> str:
    if reason := UNREAD_REASONS.get(view.status):
        return f"{heading(view)}: {reason}, so there is nothing to report from it.\n"
    points = config.scoring.severity_points
    findings = top_findings(
        view.results,
        points,
        config.summary.min_confidence,
        config.summary.max_findings,
        summary_only=True,
    )
    lines = [f"{heading(view)}:"]
    lines += [f"- {f.summary_line}" for f in findings] or [f"- {NOTHING_STOOD_OUT}"]
    good = [s.summary_line or "" for s in strengths(view.results, points, 2, phrases=True)]
    if good:
        lines.append(f"Working well: {join_phrases(good)}.")
    return "\n".join(lines) + "\n"


def join_phrases(phrases: list[str]) -> str:
    """'a', 'a, and b', 'a, b, and c' (the style of the SPEC 12.5 example)."""
    if len(phrases) == 1:
        return phrases[0]
    return f"{', '.join(phrases[:-1])}, and {phrases[-1]}"
