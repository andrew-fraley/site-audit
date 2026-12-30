"""Contact checks for phone and email (SPEC 9). Forms and pages are in contact_forms.py.

These look at the homepage and the one contact (or about) page. A number shown
only in an image or injected by JavaScript is invisible to us, which is why the
default confidence is medium and why an unrendered JS shell gives `unknown`.
"""

import re

from site_audit.checks import Check, register, unreadable_reason
from site_audit.models import CheckResult, Confidence, Severity, SiteSnapshot
from site_audit.page import Page

# US numbers with separators: (706) 235-2269, 706-235-2269, 706.235.2269, +1 706 235 2269.
# Unformatted 10-digit runs are skipped on purpose: they are usually IDs, not phones.
_PHONE = re.compile(
    r"(?<![\d-])(?:\+?1[\s.-]?)?(?:\((\d{3})\)\s?|(\d{3})[\s.-])(\d{3})[\s.-](\d{4})(?![\d-])"
)
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_NOT_EMAIL_ENDINGS = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg")  # logo@2x.png
_OBFUSCATED_EMAIL = re.compile(
    r"[\w.+-]+\s*[\[(]\s*at\s*[\])]\s*[\w-]+(?:\s*[\[(]\s*dot\s*[\])]\s*[\w-]+)+", re.IGNORECASE
)
_CLOUDFLARE_EMAIL = ("__cf_email__", "/cdn-cgi/l/email-protection")


def read_pages(snap: SiteSnapshot) -> list[Page]:
    """The homepage and the contact page, whichever were actually read (2xx)."""
    return [p for p in (snap.homepage, snap.contact_page) if p and 200 <= p.status < 300]


def phones_in(text: str) -> list[str]:
    """Valid-looking US numbers in text, 10 digits each, in order, without repeats."""
    found: list[str] = []
    for match in _PHONE.finditer(text):
        area = match.group(1) or match.group(2)
        number = f"{area}{match.group(3)}{match.group(4)}"
        # North American numbers never start an area code or exchange with 0 or 1.
        if area[0] in "01" or match.group(3)[0] in "01" or number in found:
            continue
        found.append(number)
    return found


def tel_links(page: Page) -> list[str]:
    hrefs = (str(a["href"]).strip() for a in page.soup.find_all("a", href=True))
    return [h for h in hrefs if h.lower().startswith("tel:")]


def site_phones(snap: SiteSnapshot) -> list[str]:
    """Every number on the read pages: visible text, image alt text, and tel: links."""
    found: list[str] = []
    for page in read_pages(snap):
        alts = " ".join(str(img.get("alt") or "") for img in page.images())
        digits = [re.sub(r"\D", "", t)[-10:] for t in tel_links(page)]
        for number in [*phones_in(page.visible_text), *phones_in(alts), *digits]:
            if len(number) == 10 and number not in found:
                found.append(number)
    return found


def _shell_reason(snap: SiteSnapshot) -> str | None:
    """Why an absence on these pages can't be trusted, or None if it can."""
    return unreadable_reason(snap.homepage)


def _display(number: str) -> str:
    return f"({number[:3]}) {number[3:6]}-{number[6:]}"


@register
class PhoneVisible(Check):
    id = "contact.phone_visible"
    category = "contact"
    title = "Phone number visible"
    severity = Severity.MAJOR
    confidence = Confidence.MEDIUM
    summary_eligible = False  # G4: on the report's "worth checking" list, never emailed

    def run(self, snap: SiteSnapshot) -> CheckResult:
        verify = "Open the homepage and the contact page and look for a phone number."
        pages = read_pages(snap)
        for page in pages:
            if numbers := phones_in(page.visible_text):
                return self.passed(
                    f"A phone number is shown: {_display(numbers[0])}.",
                    value=_display(numbers[0]),
                    summary_line="a phone number is shown on the site",
                    verify=verify,
                )
        for page in pages:
            alts = " ".join(str(img.get("alt") or "") for img in page.images())
            if numbers := phones_in(alts):
                return self.passed(
                    f"A phone number is shown in an image: {_display(numbers[0])}.",
                    value=_display(numbers[0]),
                    verify=verify,
                )
        if reason := _shell_reason(snap):
            return self.unknown(f"We could not confirm a visible phone number: {reason}.")
        if any(tel_links(page) for page in pages):
            return self.warn(
                "The site has a click-to-call link, but the phone number is not written out "
                "on the page.",
                verify=verify,
            )
        return self.fail(
            "We did not find a phone number on the homepage or contact page.",
            summary_line="We did not find a phone number written on the homepage or the "
            "contact page.",
            verify=verify,
        )


@register
class ClickToCall(Check):
    id = "contact.click_to_call"
    category = "contact"
    title = "Click-to-call link"
    severity = Severity.MAJOR
    confidence = Confidence.MEDIUM
    summary_eligible = False  # G4: on the report's "worth checking" list, never emailed

    def run(self, snap: SiteSnapshot) -> CheckResult:
        verify = 'View the page source and search for href="tel:.'
        for page in read_pages(snap):
            if links := tel_links(page):
                return self.passed(
                    "The site has a click-to-call (tel:) link.",
                    value=links[0],
                    summary_line="the phone number is a tap-to-call link",
                    verify=verify,
                )
        if reason := _shell_reason(snap):
            return self.unknown(f"We could not confirm a click-to-call link: {reason}.")
        return self.fail(
            "We did not find a click-to-call (tel:) link on the homepage or contact page.",
            summary_line="The phone number is not a tap-to-call link, so mobile visitors have "
            "to copy it by hand.",
            verify=verify,
        )


@register
class EmailVisible(Check):
    id = "contact.email_visible"
    category = "contact"
    title = "Email address visible"
    severity = Severity.MINOR
    confidence = Confidence.MEDIUM

    def run(self, snap: SiteSnapshot) -> CheckResult:
        verify = "Open the homepage and the contact page and look for an email address."
        for page in read_pages(snap):
            mailto = [
                str(a["href"])[7:].split("?")[0]
                for a in page.soup.find_all("a", href=True)
                if str(a["href"]).lower().startswith("mailto:")
            ]
            text = [
                e
                for e in _EMAIL.findall(page.visible_text)
                if not e.lower().endswith(_NOT_EMAIL_ENDINGS)
            ]
            if found := mailto + text:
                return self.passed(
                    f"An email address is shown: {found[0]}.", value=found[0], verify=verify
                )
            if _OBFUSCATED_EMAIL.search(page.visible_text) or any(
                marker in page.html for marker in _CLOUDFLARE_EMAIL
            ):
                return self.passed(
                    "An email address is shown (written to deter spam bots).", verify=verify
                )
        if reason := _shell_reason(snap):
            return self.unknown(f"We could not confirm a visible email address: {reason}.")
        return self.fail(
            "We did not find an email address on the homepage or contact page.", verify=verify
        )


@register
class NapPhoneMatch(Check):
    id = "contact.nap_phone_match"
    category = "contact"
    title = "Site phone matches the listing"
    severity = Severity.MINOR
    confidence = Confidence.MEDIUM

    def run(self, snap: SiteSnapshot) -> CheckResult:
        listing = re.sub(r"\D", "", snap.maps_phone or "")[-10:]
        if len(listing) != 10:
            return self.na("Not applicable: no listing phone number to compare with.")
        found = site_phones(snap)
        if not found:
            return self.unknown(
                "We could not confirm the phone numbers match: none was found on the site."
            )
        verify = "Compare the phone number on the website with the Google Business listing."
        evidence = {"listing": listing, "site": found}
        if listing in found:
            return self.passed(
                f"The site shows the listing's phone number, {_display(listing)}.",
                verify=verify,
                evidence=evidence,
            )
        shown = ", ".join(_display(n) for n in found[:3])
        return self.fail(
            f"The site shows {shown}, which differs from the listing's {_display(listing)}.",
            verify=verify,
            evidence=evidence,
        )
