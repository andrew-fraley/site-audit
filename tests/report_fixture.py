"""A fictional audit saved to a temp DB: the fixed input for report golden tests and examples/."""

import sqlite3
from pathlib import Path

from conftest import FIXED_NOW, FIXTURES, REAL_CONFIG_DIR
from snap_helpers import SITE, fetched, healthy

from site_audit.checks import run_all
from site_audit.config import Config, load_config
from site_audit.db import connect, init_db
from site_audit.models import LinkProbe, PsiResult, RunStatus, SiteSnapshot
from site_audit.page import Page
from site_audit.scoring import score_run
from site_audit.store import (
    RunRecord,
    get_or_create_batch,
    get_or_create_site,
    save_oneoff_row,
    save_run,
)

NAME = "Example Accounting LLC"
CONFIG: Config = load_config(REAL_CONFIG_DIR)


def example_snapshot() -> SiteSnapshot:
    """A fictional small-firm site: HTTPS fine, no viewport, slow on mobile, stale footer."""
    html = (FIXTURES / "html" / "full_seo.html").read_text()
    html = html.replace('<meta name="viewport" content="width=device-width, initial-scale=1">', "")
    html = html.replace(
        "</body>", "<footer>© 2022 Example Accounting LLC · Call (706) 555-0142</footer></body>"
    )
    snap = healthy("full_seo.html", maps_phone="(706) 555-0142", run_status=RunStatus.COMPLETE)
    assert snap.homepage is not None
    snap.homepage.html = html
    robots = f"https://{SITE}/robots.txt"
    snap.robots_fetch, snap.robots_txt = fetched(robots, (robots, 200)), "User-agent: *\nAllow: /"
    sitemap = f"https://{SITE}/sitemap.xml"
    snap.sitemap_fetch = fetched(sitemap, (sitemap, 404))
    contact = f"https://{SITE}/contact"
    snap.contact_link, snap.contact_source = contact, "contact"
    snap.contact_fetch = fetched(contact, (contact, 200))
    snap.contact_page = Page(
        url=contact,
        status=200,
        html=(
            "<h1>Contact</h1><p>Call (706) 555-0142 or email office@example-accounting.com.</p>"
            "<form><input name='name'><textarea name='message'></textarea>"
            "<button>Send</button></form>"
        ),
    )
    snap.link_probes = [LinkProbe(contact, True, 200)]
    snap.psi_requested = True
    snap.psi = PsiResult(
        fetched_at=FIXED_NOW,
        performance=49,
        accessibility=82,
        best_practices=96,
        seo=91,
        lcp_ms=5234.0,
        cls=0.04,
        tbt_ms=410.0,
        total_bytes=3_412_345,
    )
    return snap


def build_db(
    path: Path, snap: SiteSnapshot | None = None, name: str | None = NAME
) -> tuple[sqlite3.Connection, int]:
    """Save the example (or a given snapshot) as one run in the oneoff batch."""
    snap = snap or example_snapshot()
    results = run_all(snap)
    score = score_run(results, snap.run_status, CONFIG.scoring.severity_points)
    conn = connect(path)
    init_db(conn)
    batch, site = get_or_create_batch(conn, "oneoff"), get_or_create_site(conn, snap.site_key)
    stamp = FIXED_NOW.isoformat(timespec="seconds")
    run = RunRecord(snap.run_status, stamp, stamp, final_url=snap.final_url)
    run_id = save_run(conn, batch, site, run, results, score, CONFIG.scoring.severity_points)
    save_oneoff_row(conn, batch, site, snap.site_key, name, snap.site_key, f"https://{SITE}/")
    return conn, run_id
