"""The batch runner: resume, interrupt, flags, and the batch output files (BUILD_GUIDE M9)."""

import csv
import hashlib
import re
import shutil
from pathlib import Path

import httpx
import pytest
import respx
from conftest import FIXTURES, REAL_CONFIG_DIR
from fetch_helpers import FakeClock, make_client
from snap_helpers import valid_tls

from site_audit.api import plan_batch
from site_audit.batch import BatchOptions, Tools, run_batch
from site_audit.config import load_config, load_domain_list
from site_audit.db import connect, init_db
from site_audit.store_batch import BatchConflict, batch_statuses

CONFIG = load_config(REAL_CONFIG_DIR)
DIRECTORY = load_domain_list(REAL_CONFIG_DIR / "directory_domains.txt")
SAMPLE = FIXTURES / "batch_sample.csv"
GOOD = (FIXTURES / "html" / "full_seo.html").read_text()
SITES = ("alpha-example.com", "bravo-example.com", "charlie-example.com")


def fake_web(mock: respx.MockRouter, explode_on: str | None = None, blocked: str | None = None):
    """Every site serves the good page; robots and sitemap are 404. Returns homepage routes."""
    mock.get(url__regex=r".*/(robots\.txt|sitemap\.xml)$").mock(return_value=httpx.Response(404))
    mock.head(url__regex=r".*").mock(return_value=httpx.Response(200))
    routes = {}
    for site in SITES:

        def page(request: httpx.Request, site: str = site) -> httpx.Response:
            if site == explode_on:
                raise KeyboardInterrupt  # what a hard Ctrl+C looks like mid-site
            if site == blocked:
                return httpx.Response(403, text="<title>Just a moment...</title>")
            return httpx.Response(200, text=GOOD)

        routes[site] = mock.get(url__regex=rf"https?://(www\.)?{site.replace('.', r'\.')}/.*")
        routes[site].mock(side_effect=page)
    return routes


def run(tmp_path: Path, csv_path: Path = SAMPLE, clock: FakeClock | None = None, **opts):
    clock = clock or FakeClock()
    plan = plan_batch(csv_path, REAL_CONFIG_DIR)
    conn = connect(tmp_path / "db.sqlite")
    init_db(conn)
    tools = Tools(
        make_client(tmp_path / "c", clock), None, clock.now, lambda h, n: valid_tls(), clock.sleep
    )
    should_stop = opts.pop("should_stop", lambda: False)
    options = BatchOptions(name=opts.pop("name", "sample"), **opts)
    result = run_batch(
        plan.rows,
        plan.source_path,
        plan.source_sha256,
        CONFIG,
        conn,
        tmp_path / "out",
        options,
        tools,
        DIRECTORY,
        should_stop,
    )
    return result, conn


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def count(conn, table: str) -> int:
    return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def test_full_run_writes_every_output(tmp_path: Path) -> None:
    with respx.mock(assert_all_called=False) as mock:
        fake_web(mock)
        result, conn = run(tmp_path, with_input=True)
    assert (result.progress.done, result.remaining, result.interrupted) == (3, 0, False)
    out = tmp_path / "out" / "sample"
    names = {p.name for p in out.iterdir()} | {p.name for p in (out / "reports").iterdir()}
    assert {
        "audits.csv",
        "batch-summary.md",
        "batch-summary.csv",
        "batch_sample.audited.csv",
        "alpha-example-com.html",
        "alpha-example-com.internal.html",
        "charlie-example-com.summary.txt",
    } <= names
    assert conn.execute("SELECT finished_at FROM batches").fetchone()[0] is not None


def test_audits_csv_has_every_input_row_in_order(tmp_path: Path) -> None:
    with respx.mock(assert_all_called=False) as mock:
        fake_web(mock)
        run(tmp_path)
    rows = read_csv(tmp_path / "out" / "sample" / "audits.csv")
    assert [(r["row_key"], r["input_status"]) for r in rows] == [
        ("p1", "audit"),
        ("p2", "audit"),
        ("p3", "no_website"),
        ("p4", "duplicate"),
        ("p5", "not_a_website"),
        ("p6", "audit"),
    ]
    first, dup, blank = rows[0], rows[3], rows[2]
    assert first["sa_status"] == "complete" and first["sa_score"]
    assert {k: v for k, v in dup.items() if k.startswith("sa_")} == {
        k: v for k, v in first.items() if k.startswith("sa_")
    }  # a duplicate shares the result
    assert all(v == "" for k, v in blank.items() if k.startswith("sa_"))
    assert (
        first["sa_https_ok"] == "yes"
        and first["sa_report_path"] == "reports/alpha-example-com.html"
    )


def test_audited_csv_keeps_original_columns_exactly(tmp_path: Path) -> None:
    csv_path = tmp_path / "input.csv"
    shutil.copy(SAMPLE, csv_path)
    before = hashlib.sha256(csv_path.read_bytes()).hexdigest()
    with respx.mock(assert_all_called=False) as mock:
        fake_web(mock)
        run(tmp_path, csv_path=csv_path, with_input=True)
    assert hashlib.sha256(csv_path.read_bytes()).hexdigest() == before  # input untouched
    original = read_csv(csv_path)
    audited = read_csv(tmp_path / "out" / "sample" / "input.audited.csv")
    assert len(audited) == len(original)
    for orig, new in zip(original, audited, strict=True):
        assert {k: new[k] for k in orig} == orig  # every original value, byte for byte
    header = next(csv.reader(open(tmp_path / "out" / "sample" / "input.audited.csv")))
    assert header[:6] == ["tier", "name", "website", "phone", "place_id", "opener"]
    assert header[6] == "sa_status"


def test_interrupt_then_resume_never_refetches_or_duplicates(tmp_path: Path) -> None:
    clock = FakeClock()
    with respx.mock(assert_all_called=False) as mock:
        routes = fake_web(mock, explode_on="charlie-example.com")
        with pytest.raises(KeyboardInterrupt):
            run(tmp_path, clock=clock)
        calls_after_first = {s: r.call_count for s, r in routes.items()}
    conn = connect(tmp_path / "db.sqlite")
    assert count(conn, "audit_runs") == 2  # alpha and bravo were saved before the interrupt
    partial = read_csv(tmp_path / "out" / "sample" / "audits.csv")
    assert partial[5]["sa_status"] == ""  # outputs were still written after the interrupt
    with respx.mock(assert_all_called=False) as mock:
        routes = fake_web(mock)
        result, conn = run(tmp_path, clock=clock)
    assert routes["alpha-example.com"].call_count == 0  # finished sites are not fetched again
    assert routes["bravo-example.com"].call_count == 0
    assert routes["charlie-example.com"].call_count > 0
    assert (result.progress.skipped, result.progress.done, result.remaining) == (2, 1, 0)
    assert count(conn, "audit_runs") == 3 and count(conn, "batch_rows") == 6
    assert calls_after_first["alpha-example.com"] > 0
    md = (tmp_path / "out" / "sample" / "batch-summary.md").read_text()
    assert all(site in md for site in SITES)


def test_graceful_stop_finishes_the_current_site(tmp_path: Path) -> None:
    stops = iter([False, True])  # stop is requested while the first site runs
    with respx.mock(assert_all_called=False) as mock:
        fake_web(mock)
        result, conn = run(tmp_path, should_stop=lambda: next(stops, True))
    assert result.interrupted and result.progress.done == 1 and result.remaining == 2
    assert count(conn, "audit_runs") == 1
    assert conn.execute("SELECT finished_at FROM batches").fetchone()[0] is None


def test_limit_and_retry_failed(tmp_path: Path) -> None:
    with respx.mock(assert_all_called=False) as mock:
        fake_web(mock, blocked="bravo-example.com")
        first, _ = run(tmp_path, limit=2)
        assert (first.progress.done, first.remaining) == (2, 1)
        second, conn = run(tmp_path)
        assert (second.progress.done, second.progress.blocked) == (1, 0)
    statuses = dict(
        conn.execute(
            "SELECT s.host, r.status FROM audit_runs r JOIN sites s ON s.id = r.site_id"
        ).fetchall()
    )
    assert statuses["bravo-example.com"] == "blocked"
    with respx.mock(assert_all_called=False) as mock:
        fake_web(mock)  # bravo lets us in now
        third, conn = run(tmp_path, retry_failed=True)
    assert third.progress.done == 1  # only the blocked one was re-queued
    assert count(conn, "audit_runs") == 3


def test_changed_csv_needs_fresh_and_fresh_keeps_history(tmp_path: Path) -> None:
    csv_path = tmp_path / "input.csv"
    shutil.copy(SAMPLE, csv_path)
    with respx.mock(assert_all_called=False) as mock:
        fake_web(mock)
        run(tmp_path, csv_path=csv_path)
        csv_path.write_text(SAMPLE.read_text().replace("Alpha Tax", "Alpha Tax LLC"))
        with pytest.raises(BatchConflict):
            run(tmp_path, csv_path=csv_path)
        result, conn = run(tmp_path, csv_path=csv_path, fresh=True)
    names = [row[0] for row in conn.execute("SELECT name FROM batches ORDER BY id")]
    assert names[1] == "sample" and re.fullmatch(r"sample-\d{4}-\d{2}-\d{2}T\d{6}Z", names[0])
    assert result.progress.done == 3  # the new batch audits everything again


def test_redirect_into_directory_host_is_reclassified(tmp_path: Path) -> None:
    with respx.mock(assert_all_called=False) as mock:
        routes = fake_web(mock)
        to_facebook = httpx.Response(301, headers={"Location": "https://www.facebook.com/c"})
        routes["charlie-example.com"].mock(return_value=to_facebook)
        mock.get(url__regex=r"https://www\.facebook\.com/.*").mock(
            return_value=httpx.Response(200, text=GOOD)
        )
        run(tmp_path)
    rows = read_csv(tmp_path / "out" / "sample" / "audits.csv")
    assert rows[5]["input_status"] == "not_a_website" and rows[5]["sa_status"] == ""


def test_batch_summary_sections_and_ranking(tmp_path: Path) -> None:
    with respx.mock(assert_all_called=False) as mock:
        fake_web(mock, blocked="bravo-example.com")
        _, conn = run(tmp_path)
    md = (tmp_path / "out" / "sample" / "batch-summary.md").read_text()
    sections = [
        "## 1. Ranked audits",
        "## 2. Needs manual review (1)",
        "## 3. No website (1)",
        "## 4. Not audited (2)",
    ]
    positions = [md.index(s) for s in sections]
    assert positions == sorted(positions)
    ranked = md.split(sections[0])[1].split(sections[1])[0]
    assert "alpha-example.com" in ranked and "bravo-example.com" not in ranked  # blocked: unscored
    assert "bravo-example.com" in md.split(sections[1])[1].split(sections[2])[0]
    assert "duplicate; same site as row 1" in md
    rows = read_csv(tmp_path / "out" / "sample" / "batch-summary.csv")
    assert [r["rank"] for r in rows] == ["1", "2"]


def test_provisional_scores_are_marked_and_sorted_last() -> None:
    from site_audit.reports.batch_summary import ranked

    class V:
        def __init__(self, score: int, provisional: bool) -> None:
            self.score, self.provisional = score, provisional

    class R:
        def __init__(self, name: str, score: int, provisional: bool) -> None:
            self.name, self.input_status, self.view = name, "audit", V(score, provisional)

    rows = [R("a", 20, True), R("b", 80, False), R("c", 40, False)]
    assert [r.name for r in ranked(rows)] == ["c", "b", "a"]  # type: ignore[arg-type]


def test_status_counts(tmp_path: Path) -> None:
    with respx.mock(assert_all_called=False) as mock:
        fake_web(mock)
        run(tmp_path, limit=1)
    conn = connect(tmp_path / "db.sqlite")
    (status,) = batch_statuses(conn, "sample")
    assert status.rows == {"audit": 3, "duplicate": 1, "no_website": 1, "not_a_website": 1}
    assert status.runs == {"complete": 1} and status.remaining == 2
