"""Which results lead the report and the email summary, and in what order (SPEC 12.4, 12.5).

Only fail/warn results at or above `summary.min_confidence` can be top findings.
They are ordered by severity points (fails before warns), with at most two per
category so one weak area doesn't crowd out everything else.
"""

from site_audit.models import CheckResult, Confidence, Status

_CONFIDENCE_RANK = {Confidence.HIGH: 3, Confidence.MEDIUM: 2, Confidence.LOW: 1}
PER_CATEGORY = 2


def top_findings(
    results: list[CheckResult],
    severity_points: dict[str, int],
    min_confidence: str,
    limit: int,
    summary_only: bool = False,
) -> list[CheckResult]:
    """The problems worth leading with; summary_only also requires summary_eligible."""
    floor = _CONFIDENCE_RANK[Confidence(min_confidence)]
    candidates = [
        r
        for r in results
        if r.status in (Status.FAIL, Status.WARN)
        and _CONFIDENCE_RANK[r.confidence] >= floor
        and (r.summary_eligible or not summary_only)
        and (r.summary_line or not summary_only)
    ]
    candidates.sort(
        key=lambda r: (-severity_points[r.severity.value], r.status != Status.FAIL, r.check_id)
    )
    return _with_variety(candidates, limit)


def strengths(
    results: list[CheckResult], severity_points: dict[str, int], limit: int, phrases: bool = False
) -> list[CheckResult]:
    """High-confidence passes, weightiest first; phrases=True keeps those with a short phrase."""
    passes = [
        r
        for r in results
        if r.status is Status.PASS
        and r.confidence is Confidence.HIGH
        and (r.summary_line or not phrases)
    ]
    # Passes with a plain-language phrase lead: "valid certificate" beats "returned HTTP 200".
    passes.sort(key=lambda r: (not r.summary_line, -severity_points[r.severity.value], r.check_id))
    return _with_variety(passes, limit)


def _with_variety(ordered: list[CheckResult], limit: int) -> list[CheckResult]:
    chosen: list[CheckResult] = []
    per_category: dict[str, int] = {}
    for result in ordered:
        if per_category.get(result.category, 0) >= PER_CATEGORY:
            continue
        chosen.append(result)
        per_category[result.category] = per_category.get(result.category, 0) + 1
        if len(chosen) == limit:
            break
    return chosen
