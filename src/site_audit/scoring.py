"""Turn check results into a 0-100 score and a coverage figure (SPEC 10).

Only pass/warn/fail earn or lose points. `unknown` is left out of the score
(we never punish a site for what we could not see) but counts against
coverage, so a score built on too little data is flagged provisional.
"""

import math
from dataclasses import dataclass, field

from site_audit.models import CheckResult, RunStatus, Severity, Status

# Bump whenever weights, thresholds, or this formula change, so old and new
# scores are never mixed silently (SPEC 10).
SCORE_VERSION = 3  # 3: broken links count only the site's own links (G4, 2026-11-19)
PROVISIONAL_BELOW = 0.6
# Any critical fail caps the score, so every seriously broken site ranks above every
# working one, however well its other checks do (decided at G4).
CRITICAL_FAIL_CAP = 49

_FRACTION = {Status.PASS: 1.0, Status.WARN: 0.5, Status.FAIL: 0.0}
# Runs where our raw fetch never saw the site: no score, listed for manual review.
_NO_SCORE = {RunStatus.BLOCKED, RunStatus.ROBOTS_DISALLOWED}


@dataclass
class Score:
    score: int | None  # None: not scored (blocked, robots, or nothing known)
    coverage: float | None
    provisional: bool
    categories: dict[str, int | None] = field(default_factory=dict)


def points(result: CheckResult, severity_points: dict[str, int]) -> tuple[float, float]:
    """(earned, possible) for one result. Statuses outside pass/warn/fail give (0, 0)."""
    if result.status not in _FRACTION:
        return 0.0, 0.0
    possible = float(severity_points[result.severity.value])
    return possible * _FRACTION[result.status], possible


def score_run(
    results: list[CheckResult], run_status: RunStatus, severity_points: dict[str, int]
) -> Score:
    if run_status is RunStatus.UNREACHABLE:
        return Score(score=0, coverage=0.0, provisional=False)
    if run_status in _NO_SCORE:
        return Score(score=None, coverage=None, provisional=False)

    score, coverage = _score_and_coverage(results, severity_points)
    if score is not None and any(
        r.severity is Severity.CRITICAL and r.status is Status.FAIL for r in results
    ):
        score = min(score, CRITICAL_FAIL_CAP)
    by_category: dict[str, list[CheckResult]] = {}
    for result in results:
        by_category.setdefault(result.category, []).append(result)
    categories = {
        name: _score_and_coverage(group, severity_points)[0]
        for name, group in sorted(by_category.items())
    }
    provisional = coverage is None or coverage < PROVISIONAL_BELOW
    return Score(score=score, coverage=coverage, provisional=provisional, categories=categories)


def _score_and_coverage(
    results: list[CheckResult], severity_points: dict[str, int]
) -> tuple[int | None, float | None]:
    earned = possible = applicable = 0.0
    for result in results:
        e, p = points(result, severity_points)
        earned, possible = earned + e, possible + p
        # Coverage asks: of the points that could apply, how many could we judge?
        if result.status in (*_FRACTION, Status.UNKNOWN):
            applicable += severity_points[result.severity.value]
    score = _round_half_up(100 * earned / possible) if possible else None
    coverage = possible / applicable if applicable else None
    return score, coverage


def _round_half_up(x: float) -> int:
    # Python's round() rounds 62.5 to 62 (banker's rounding); a report reader expects 63.
    return math.floor(x + 0.5)
