"""Mobile checks (SPEC 9): viewport now; PSI-based checks arrive in M7."""

import re

from site_audit.checks import Check, register, unreadable_reason
from site_audit.models import CheckResult, Severity, SiteSnapshot

_DEVICE_WIDTH = re.compile(r"width\s*=\s*device-width", re.IGNORECASE)
_FIXED_WIDTH = re.compile(r"\bwidth\s*=\s*\d", re.IGNORECASE)


@register
class Viewport(Check):
    id = "mobile.viewport"
    category = "mobile"
    title = "Mobile viewport tag"
    severity = Severity.MAJOR
    summary_eligible = True

    def run(self, snap: SiteSnapshot) -> CheckResult:
        page = snap.homepage
        if reason := unreadable_reason(page):
            return self.unknown(f"We could not confirm the viewport tag: {reason}.")
        assert page is not None  # narrowed by unreadable_reason
        verify = 'View the homepage source and search for name="viewport".'
        content = page.meta("viewport")
        if content is None:
            return self.fail(
                "The homepage has no viewport meta tag.",
                summary_line=(
                    "The homepage has no mobile viewport tag, so phones show it as a "
                    "shrunken desktop page."
                ),
                verify=verify,
            )
        if _FIXED_WIDTH.search(content):  # width=1024 and the like force a desktop layout
            return self.fail(
                f'The homepage viewport tag sets a fixed width (it says "{content}").',
                value=content,
                summary_line=(
                    "The homepage viewport tag sets a fixed desktop width, so phones show a "
                    "desktop-width layout."
                ),
                verify=verify,
            )
        if not _DEVICE_WIDTH.search(content):
            # A warn with no email line (G4): most phones still fit a page whose tag only
            # sets the zoom, so "phones show a desktop layout" would often be false.
            return self.warn(
                f'The homepage viewport tag does not set width=device-width (it says "{content}").',
                value=content,
                verify=verify,
            )
        return self.passed(
            "The homepage has a mobile viewport tag with width=device-width.",
            value=content,
            summary_line="the homepage is set up for phone screens",
            verify=verify,
        )
