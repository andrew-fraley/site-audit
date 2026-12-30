"""The check framework: base class, @register, and auto-discovery (SPEC 8).

Adding a check = one small class in a category module (checks/seo.py, ...) plus
one test. Every module in this package is imported automatically, so scoring,
the DB, and reports pick a new check up with no other edits.
"""

import importlib
import pkgutil
from typing import Any, ClassVar

from site_audit.models import CheckResult, Confidence, Severity, SiteSnapshot, Status
from site_audit.page import Page

_REGISTRY: dict[str, type["Check"]] = {}


class Check:
    """Base class. Subclasses set the class attributes and implement run()."""

    id: ClassVar[str]  # "category.name", unique
    category: ClassVar[str]
    title: ClassVar[str]
    severity: ClassVar[Severity]
    confidence: ClassVar[Confidence] = Confidence.HIGH  # default; a result may override
    summary_eligible: ClassVar[bool] = False  # may appear in the email summary

    def run(self, snap: SiteSnapshot) -> CheckResult:
        """Pure: read the snapshot, return one result. No network, clock, files, randomness."""
        raise NotImplementedError

    # Result helpers keep every check short and the fields consistent.
    def passed(self, finding: str, **extra: Any) -> CheckResult:
        return self._result(Status.PASS, finding, **extra)

    def warn(self, finding: str, **extra: Any) -> CheckResult:
        return self._result(Status.WARN, finding, **extra)

    def fail(self, finding: str, **extra: Any) -> CheckResult:
        return self._result(Status.FAIL, finding, **extra)

    def info(self, finding: str, **extra: Any) -> CheckResult:
        return self._result(Status.INFO, finding, **extra)

    def na(self, finding: str, **extra: Any) -> CheckResult:
        return self._result(Status.NA, finding, **extra)

    def unknown(self, finding: str, **extra: Any) -> CheckResult:
        return self._result(Status.UNKNOWN, finding, **extra)

    def _result(
        self,
        status: Status,
        finding: str,
        *,
        value: str | None = None,
        summary_line: str | None = None,
        verify: str | None = None,
        evidence: dict[str, Any] | None = None,
        confidence: Confidence | None = None,
        severity: Severity | None = None,  # rare: a check whose weight depends on what it found
    ) -> CheckResult:
        return CheckResult(
            check_id=self.id,
            category=self.category,
            status=status,
            severity=severity or self.severity,
            confidence=confidence or self.confidence,
            summary_eligible=self.summary_eligible,
            finding=finding,
            value=value,
            summary_line=summary_line,
            verify=verify,
            evidence=evidence or {},
        )


def plural(count: int, word: str) -> str:
    """'1 link', '2 links': findings may reach a business owner, so no 'link(s)'."""
    return f"{count} {word}" if count == 1 else f"{count} {word}s"


def unreadable_reason(page: Page | None, shell_ok: bool = False) -> str | None:
    """Why a page cannot support an absence finding, or None if it can (SPEC 6.6).

    Shared by every check that reads page HTML: "not found on the page" is only
    a fact when we actually have the page's real content. `shell_ok` is for facts
    the server always sends in the raw HTML (like <html lang>), even on a JS shell.
    """
    if page is None:
        return "the page could not be fetched"
    if not 200 <= page.status < 300:
        return f"the page returned HTTP {page.status}"
    if not page.html.strip():
        return "the page came back empty"  # e.g. an unrecognized bot check
    if page.is_unrendered_shell and not shell_ok:
        return "the page is built by JavaScript and was not rendered"
    return None


def register(cls: type[Check]) -> type[Check]:
    """Class decorator: add a check to the registry. Ids must be unique."""
    if cls.id in _REGISTRY and _REGISTRY[cls.id] is not cls:
        raise ValueError(f"Duplicate check id: {cls.id}")
    _REGISTRY[cls.id] = cls
    return cls


def unregister(check_id: str) -> None:
    """Remove a check (used by tests that register a throwaway check)."""
    _REGISTRY.pop(check_id, None)


def all_checks() -> list[Check]:
    """One instance of every registered check, sorted by id."""
    _import_check_modules()
    return [_REGISTRY[check_id]() for check_id in sorted(_REGISTRY)]


def run_all(snap: SiteSnapshot) -> list[CheckResult]:
    """Run every check. A crashing check becomes `unknown`, never a guess or a lost site."""
    results = []
    for check in all_checks():
        try:
            results.append(check.run(snap))
        except Exception as exc:  # one buggy check must not sink the whole audit
            results.append(
                check.unknown(
                    "We could not confirm this: the check failed to run.",
                    evidence={"error": f"{type(exc).__name__}: {exc}"},
                )
            )
    return results


def _import_check_modules() -> None:
    # Importing a module runs its @register decorators. Already-imported
    # modules are cached by Python, so this is cheap to call every time.
    for module in pkgutil.iter_modules(__path__):
        importlib.import_module(f"{__name__}.{module.name}")
