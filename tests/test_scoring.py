"""Scoring rules (SPEC 10): weights, unknown exclusion, coverage, provisional, run statuses."""

import pytest

from site_audit.models import CheckResult, Confidence, RunStatus, Severity, Status
from site_audit.scoring import score_run

POINTS = {"critical": 10, "major": 6, "minor": 3, "info": 0}


def r(status: Status, severity: Severity, category: str = "seo") -> CheckResult:
    return CheckResult(
        check_id=f"{category}.{status}.{severity}",
        category=category,
        status=status,
        severity=severity,
        confidence=Confidence.HIGH,
        summary_eligible=False,
        finding="x",
    )


def test_all_pass_is_100() -> None:
    score = score_run(
        [r(Status.PASS, Severity.CRITICAL), r(Status.PASS, Severity.MINOR)],
        RunStatus.COMPLETE,
        POINTS,
    )
    assert (score.score, score.coverage, score.provisional) == (100, 1.0, False)


def test_mixed_uses_weights_and_half_credit_for_warn() -> None:
    # earned = 10 + 3 + 0 = 13 of 10 + 6 + 6 = 22 -> 59.09 -> 59
    results = [
        r(Status.PASS, Severity.CRITICAL),
        r(Status.WARN, Severity.MAJOR),
        r(Status.FAIL, Severity.MAJOR),
    ]
    assert score_run(results, RunStatus.COMPLETE, POINTS).score == 59


def test_unknown_excluded_from_score_but_lowers_coverage() -> None:
    results = [r(Status.PASS, Severity.CRITICAL), r(Status.UNKNOWN, Severity.MAJOR)]
    score = score_run(results, RunStatus.COMPLETE, POINTS)
    assert score.score == 100
    assert score.coverage == pytest.approx(10 / 16)
    assert not score.provisional


def test_info_and_na_ignored_everywhere() -> None:
    results = [
        r(Status.FAIL, Severity.MINOR),
        r(Status.INFO, Severity.INFO),
        r(Status.NA, Severity.CRITICAL),
    ]
    score = score_run(results, RunStatus.COMPLETE, POINTS)
    assert (score.score, score.coverage) == (0, 1.0)


def test_coverage_under_60_percent_is_provisional() -> None:
    results = [r(Status.PASS, Severity.MINOR), r(Status.UNKNOWN, Severity.CRITICAL)]
    score = score_run(results, RunStatus.COMPLETE, POINTS)
    assert score.coverage == pytest.approx(3 / 13)
    assert score.provisional


def test_nothing_known_has_no_score_and_is_provisional() -> None:
    score = score_run([r(Status.UNKNOWN, Severity.MAJOR)], RunStatus.PARTIAL, POINTS)
    assert (score.score, score.coverage, score.provisional) == (None, 0.0, True)


def test_any_critical_fail_caps_score_at_49() -> None:
    # 10 critical fail vs 60 minor pass: 86 uncapped, but a broken site must outrank working ones.
    results = [r(Status.FAIL, Severity.CRITICAL)] + [
        r(Status.PASS, Severity.MINOR, f"c{i}") for i in range(20)
    ]
    assert score_run(results, RunStatus.COMPLETE, POINTS).score == 49


def test_critical_warn_and_major_fail_are_not_capped() -> None:
    results = [r(Status.WARN, Severity.CRITICAL), r(Status.FAIL, Severity.MAJOR)] + [
        r(Status.PASS, Severity.MINOR, f"c{i}") for i in range(20)
    ]
    assert score_run(results, RunStatus.COMPLETE, POINTS).score > 49


def test_unreachable_scores_zero() -> None:
    score = score_run([r(Status.PASS, Severity.MAJOR)], RunStatus.UNREACHABLE, POINTS)
    assert score.score == 0


@pytest.mark.parametrize("status", [RunStatus.BLOCKED, RunStatus.ROBOTS_DISALLOWED])
def test_blocked_and_robots_have_null_score(status: RunStatus) -> None:
    score = score_run([r(Status.PASS, Severity.MAJOR)], status, POINTS)
    assert (score.score, score.coverage) == (None, None)


def test_half_rounds_up_and_categories_scored_separately() -> None:
    # minor warn = 1.5 of 3 -> 50; mobile major pass + minor fail: 6/9 -> 66.67 -> 67
    results = [
        r(Status.WARN, Severity.MINOR, "seo"),
        r(Status.PASS, Severity.MAJOR, "mobile"),
        r(Status.FAIL, Severity.MINOR, "mobile"),
    ]
    score = score_run(results, RunStatus.COMPLETE, POINTS)
    assert score.categories == {"mobile": 67, "seo": 50}
    # overall: 7.5 of 12 = 62.5 -> 63 (banker's rounding would give 62)
    assert score.score == 63
