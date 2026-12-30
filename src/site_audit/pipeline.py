"""Audit one site: snapshot -> run status -> checks -> score (SPEC 5, 6.5).

Saving is separate (store.save_run), so the same audit can be printed, saved,
or both. Batches (M9) loop over audit_site.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from site_audit.checks import run_all
from site_audit.config import Config
from site_audit.fetch.http import PoliteClient
from site_audit.fetch.psi import PsiClient
from site_audit.models import ACCESS_REFUSED, CheckResult, RunStatus, SiteSnapshot, TlsInfo
from site_audit.scoring import Score, score_run
from site_audit.snapshot import SiteTarget, build_snapshot
from site_audit.store import RunRecord

# Run statuses listed under "Needs manual review" (SPEC 12.2).
MANUAL_REVIEW = {
    RunStatus.BLOCKED,
    RunStatus.ROBOTS_DISALLOWED,
    RunStatus.NEEDS_RENDER,
    RunStatus.UNREACHABLE,
    RunStatus.PARTIAL,
}


@dataclass
class SiteAudit:
    snapshot: SiteSnapshot
    results: list[CheckResult]
    score: Score
    run: RunRecord


def decide_run_status(snap: SiteSnapshot) -> RunStatus:
    """Classify the run from what was fetched (SPEC 6.5, 7).

    Unreachable is a strong claim, and this tool runs from Romania: with no answer at
    all it needs our two failed tries AND PageSpeed Insights saying Google could not
    load the page either. Anything less (PSI loaded it, or we could not ask) is
    `blocked`. A site whose every address answers with an error page is also
    unreachable: there is no website to audit, unless Google's test (from the US)
    got a 2xx page. Then the site is refusing our location, not dead: `blocked`.
    """
    if snap.https is not None and snap.https.error == "robots_disallowed":
        return RunStatus.ROBOTS_DISALLOWED
    if snap.connection_failed_twice:
        return RunStatus.UNREACHABLE if snap.psi_loaded is False else RunStatus.BLOCKED
    if snap.blocked:
        return RunStatus.BLOCKED
    if error_page_everywhere(snap):
        if snap.psi is not None and snap.psi.http_ok:
            snap.notes.append("error pages for us, but Google's test loaded the page: geo-blocked?")
            return RunStatus.BLOCKED
        return RunStatus.UNREACHABLE  # a dead site: the server answers, the website is gone
    if snap.homepage is not None and snap.homepage.is_unrendered_shell:
        return RunStatus.NEEDS_RENDER
    if snap.psi_requested and snap.psi is None:
        return RunStatus.PARTIAL  # SPEC 7: PSI failed, so its checks are unknown
    return RunStatus.COMPLETE


def error_page_everywhere(snap: SiteSnapshot) -> bool:
    """At least one homepage address answered, and every answer was an HTTP error."""
    variants = (snap.https, snap.http, snap.www)
    answered = [v.status for v in variants if v is not None and v.status is not None]
    return bool(answered) and all(400 <= s < 600 and s not in ACCESS_REFUSED for s in answered)


def audit_site(
    target: SiteTarget,
    client: PoliteClient,
    config: Config,
    now: Callable[[], datetime],
    tls_check: Callable[[str, datetime], TlsInfo],
    sleep: Callable[[float], None],
    probe_links: bool = True,
    psi: PsiClient | None = None,
) -> SiteAudit:
    started = now()
    links = config.links if probe_links else None
    snap = build_snapshot(target, client, started, tls_check, sleep, links, psi)
    snap.run_status = decide_run_status(snap)
    results = run_all(snap)
    score = score_run(results, snap.run_status, config.scoring.severity_points)
    run = RunRecord(
        status=snap.run_status,
        started_at=started.isoformat(timespec="seconds"),
        finished_at=now().isoformat(timespec="seconds"),
        final_url=snap.final_url,
        platform=_platform(results),
        needs_manual_review=snap.run_status in MANUAL_REVIEW,
        note="; ".join([*snap.notes, *([f"PSI: {snap.psi_error}"] if snap.psi_error else [])])
        or None,
    )
    return SiteAudit(snap, results, score, run)


def _platform(results: list[CheckResult]) -> str | None:
    # audit_runs.platform mirrors tech.platform's value so reports can sort by it.
    return next((r.value for r in results if r.check_id == "tech.platform" and r.value), None)
