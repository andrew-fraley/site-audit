"""The check framework: discovery, uniqueness, crash safety, and 'one class + one test'."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from conftest import make_snapshot

from site_audit.checks import Check, all_checks, register, run_all, unregister
from site_audit.db import connect, init_db
from site_audit.models import CheckResult, RunStatus, Severity, SiteSnapshot, Status
from site_audit.scoring import score_run
from site_audit.store import (
    RunRecord,
    get_or_create_batch,
    get_or_create_site,
    load_results,
    save_run,
)

POINTS = {"critical": 10, "major": 6, "minor": 3, "info": 0}


@pytest.fixture
def dummy_check() -> Iterator[type[Check]]:
    """A brand-new check defined here and nowhere else, removed after the test."""

    @register
    class Dummy(Check):
        id = "zz_test.dummy"
        category = "zz_test"
        title = "Dummy"
        severity = Severity.MINOR

        def run(self, snap: SiteSnapshot) -> CheckResult:
            return self.fail("The dummy always fails.")

    yield Dummy
    unregister(Dummy.id)


def test_category_modules_are_discovered_without_imports() -> None:
    ids = {check.id for check in all_checks()}
    assert {"mobile.viewport", "seo.title"} <= ids


def test_new_check_flows_through_run_score_and_db(dummy_check, tmp_path: Path) -> None:
    # Proves rule 4: registering a class is the only edit needed.
    results = run_all(make_snapshot("good.html"))
    dummy = next(res for res in results if res.check_id == "zz_test.dummy")
    assert dummy.status is Status.FAIL

    score = score_run(results, RunStatus.COMPLETE, POINTS)
    assert score.categories["zz_test"] == 0

    conn = connect(tmp_path / "t.db")
    init_db(conn)
    run = RunRecord(RunStatus.COMPLETE, "2026-11-18T12:00:00+00:00", "2026-11-18T12:01:00+00:00")
    run_id = save_run(
        conn,
        get_or_create_batch(conn, "oneoff"),
        get_or_create_site(conn, "example-accounting.com"),
        run,
        results,
        score,
        POINTS,
    )
    assert "zz_test.dummy" in {res.check_id for res in load_results(conn, run_id)}


def test_duplicate_id_is_rejected(dummy_check) -> None:
    with pytest.raises(ValueError, match="Duplicate check id"):

        @register
        class Clash(Check):
            id = "zz_test.dummy"


def test_crashing_check_becomes_unknown() -> None:
    @register
    class Boom(Check):
        id = "zz_test.boom"
        category = "zz_test"
        title = "Boom"
        severity = Severity.MAJOR

        def run(self, snap: SiteSnapshot) -> CheckResult:
            raise RuntimeError("bug")

    try:
        result = next(res for res in run_all(make_snapshot(None)) if res.check_id == Boom.id)
    finally:
        unregister(Boom.id)
    assert result.status is Status.UNKNOWN
    assert "RuntimeError" in result.evidence["error"]
