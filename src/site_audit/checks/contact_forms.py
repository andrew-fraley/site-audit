"""Contact checks for forms and pages (SPEC 9, category "contact")."""

import re
from urllib.parse import urlsplit

from bs4 import Tag

from site_audit.checks import Check, register, unreadable_reason
from site_audit.checks.contact import read_pages
from site_audit.models import CheckResult, Confidence, Severity, SiteSnapshot
from site_audit.page import Page

# Lowercase markers of form and booking embeds that render with JavaScript.
FORM_EMBEDS = (
    "gform_wrapper",
    "jotform.com",
    "wufoo.com",
    "js.hsforms.net",
    "hsforms.com",
    "calendly.com",
    "typeform.com",
    "formstack.com",
    "docs.google.com/forms",
    "forms.gle",
    "cognitoforms.com",
    "123formbuilder.com",
    "formsite.com",
    "forms.zohopublic.com",
    "paperform.co",
    "tally.so",
    "acuityscheduling.com",
    "setmore.com",
    "sqs-block-form",  # Squarespace form block
    "wixui-form",  # Wix form
)
# An iframe whose host or path says "form" or "contact" (site-builder forms, for example
# Homestead's /siteapps/contactusform.action). The query string is ignored: map and
# tracking iframes carry long encoded queries that can contain anything.
_FORM_FRAME = re.compile(r"form|contact")
_TEXT_TYPES = {"", "text", "email", "tel"}
_SEARCH_NAMES = {"s", "q", "search", "query"}


def form_kind(page: Page) -> str | None:
    """'form', or the matching embed marker, or None. Search boxes don't count."""
    for form in page.soup.find_all("form"):
        if not _is_search(form) and _has_text_field(form) and _has_submit(form):
            return "form"
    for frame in page.soup.find_all("iframe", src=True):
        parts = urlsplit(str(frame["src"]).strip().lower())
        if parts.hostname and _FORM_FRAME.search(f"{parts.hostname}{parts.path}"):
            return parts.hostname
    html = page.html.lower()
    return next((marker for marker in FORM_EMBEDS if marker in html), None)


def _is_search(form: Tag) -> bool:
    if form.get("role") == "search" or "search" in str(form.get("action") or "").lower():
        return True
    inputs = form.find_all("input")
    names = {str(i.get("name") or "").lower() for i in inputs}
    return any(str(i.get("type") or "").lower() == "search" for i in inputs) or (
        bool(names & _SEARCH_NAMES) and not form.find("textarea")
    )


def _has_text_field(form: Tag) -> bool:
    if form.find("textarea"):
        return True
    return any(str(i.get("type") or "").lower() in _TEXT_TYPES for i in form.find_all("input"))


def _has_submit(form: Tag) -> bool:
    for button in form.find_all("button"):
        if str(button.get("type") or "submit").lower() == "submit":
            return True
    return any(
        str(i.get("type") or "").lower() in ("submit", "image") for i in form.find_all("input")
    )


@register
class ContactForm(Check):
    id = "contact.form"
    category = "contact"
    title = "Contact form"
    severity = Severity.MAJOR
    confidence = Confidence.MEDIUM
    summary_eligible = False  # G4: on the report's "worth checking" list, never emailed

    def run(self, snap: SiteSnapshot) -> CheckResult:
        verify = "Open the homepage and the contact page and look for a message form."
        for page in read_pages(snap):
            if kind := form_kind(page):
                where = "homepage" if page is snap.homepage else "contact page"
                how = "a contact form" if kind == "form" else f"an embedded form ({kind})"
                return self.passed(
                    f"The {where} has {how}.",
                    value=kind,
                    summary_line="the site has a contact form",
                    verify=verify,
                )
        reasons = [unreadable_reason(snap.homepage)]
        if snap.contact_page is not None:
            reasons.append(unreadable_reason(snap.contact_page))
        if reason := next((r for r in reasons if r), None):
            return self.unknown(f"We could not confirm a contact form: {reason}.")
        return self.fail(
            "We did not find a contact form on the homepage or contact page.",
            summary_line="We did not find a contact form on the homepage or the contact page.",
            verify=verify,
        )


@register
class ContactPage(Check):
    id = "contact.contact_page"
    category = "contact"
    title = "Contact page"
    severity = Severity.MINOR
    confidence = Confidence.MEDIUM

    def run(self, snap: SiteSnapshot) -> CheckResult:
        verify = "Look for a 'Contact' link in the homepage menu or footer and open it."
        if snap.contact_link is None:
            if reason := unreadable_reason(snap.homepage):
                return self.unknown(f"We could not confirm a contact page: {reason}.")
            return self.fail("The homepage has no link to a contact page.", verify=verify)
        fetched = snap.contact_fetch if snap.contact_source == "contact" else None
        if fetched is None or fetched.status is None or fetched.blocked:
            return self.unknown(f"We could not confirm that {snap.contact_link} loads.")
        if 200 <= fetched.status < 300:
            return self.passed(f"The contact page loads: {snap.contact_link}.", verify=verify)
        return self.fail(
            f"The contact page link ({snap.contact_link}) returns HTTP {fetched.status}.",
            value=str(fetched.status),
            verify=verify,
        )


@register
class PrivacyPolicy(Check):
    id = "contact.privacy_policy"
    category = "contact"
    title = "Privacy policy link"
    severity = Severity.MINOR
    confidence = Confidence.MEDIUM

    def run(self, snap: SiteSnapshot) -> CheckResult:
        verify = "Look in the homepage footer for a 'Privacy' link."
        for page in read_pages(snap):
            for url, text in page.links():
                if "privacy" in text.lower() or "privacy" in url.lower():
                    return self.passed(f"The site links to a privacy policy: {url}.", verify=verify)
        if reason := unreadable_reason(snap.homepage):
            return self.unknown(f"We could not confirm a privacy policy link: {reason}.")
        return self.fail("We did not find a link to a privacy policy.", verify=verify)
