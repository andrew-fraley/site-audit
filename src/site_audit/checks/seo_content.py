"""Homepage content checks (SPEC 9, category "seo"): sharing tags, structured data, images, text."""

import json
from typing import Any

from site_audit.checks import Check, plural, register, unreadable_reason
from site_audit.models import CheckResult, Confidence, Severity, SiteSnapshot

OG_TAGS = ("og:title", "og:description", "og:image")
ALT_FAIL_SHARE = 0.30
THIN_WORDS = 150
# schema.org LocalBusiness and the subtypes small local businesses usually use.
LOCAL_BUSINESS_TYPES = {
    "localbusiness",
    "professionalservice",
    "accountingservice",
    "financialservice",
    "legalservice",
    "attorney",
    "notary",
    "insuranceagency",
    "realestateagent",
    "homeandconstructionbusiness",
    "electrician",
    "generalcontractor",
    "hvacbusiness",
    "housepainter",
    "locksmith",
    "movingcompany",
    "plumber",
    "roofingcontractor",
    "automotivebusiness",
    "autorepair",
    "autodealer",
    "medicalbusiness",
    "dentist",
    "physician",
    "optician",
    "pharmacy",
    "medicalclinic",
    "healthandbeautybusiness",
    "beautysalon",
    "hairsalon",
    "dayspa",
    "nailsalon",
    "foodestablishment",
    "restaurant",
    "cafeorcoffeeshop",
    "bakery",
    "store",
    "childcare",
    "drycleaningorlaundry",
    "emergencyservice",
    "employmentagency",
    "entertainmentbusiness",
    "lodgingbusiness",
    "sportsactivitylocation",
    "travelagency",
    "animalshelter",
    "veterinarycare",
}


@register
class OpenGraph(Check):
    id = "seo.open_graph"
    category = "seo"
    title = "Social sharing tags (Open Graph)"
    severity = Severity.MINOR

    def run(self, snap: SiteSnapshot) -> CheckResult:
        page = snap.homepage
        if reason := unreadable_reason(page):
            return self.unknown(f"We could not confirm the sharing tags: {reason}.")
        assert page is not None
        present = [tag for tag in OG_TAGS if page.meta(tag)]
        missing = [tag for tag in OG_TAGS if tag not in present]
        verify = 'View the homepage source and search for property="og:.'
        if not missing:
            return self.passed(
                "The homepage has og:title, og:description and og:image.", verify=verify
            )
        if present:
            return self.warn(
                f"The homepage is missing {', '.join(missing)}.",
                verify=verify,
                evidence={"present": present},
            )
        return self.fail(
            "The homepage has no Open Graph tags (used for link previews).", verify=verify
        )


@register
class StructuredData(Check):
    id = "seo.structured_data"
    category = "seo"
    title = "LocalBusiness structured data"
    severity = Severity.MINOR
    confidence = Confidence.MEDIUM

    def run(self, snap: SiteSnapshot) -> CheckResult:
        page = snap.homepage
        if reason := unreadable_reason(page):
            return self.unknown(f"We could not confirm structured data: {reason}.")
        assert page is not None
        verify = "Paste the homepage address into Google's Rich Results Test."
        types, invalid = set(), 0
        for tag in page.soup.find_all("script", type="application/ld+json"):
            try:
                types |= _types(json.loads(tag.get_text()))
            except json.JSONDecodeError:
                invalid += 1
        for tag in page.soup.find_all(attrs={"itemtype": True}):  # microdata also counts
            types.add(str(tag["itemtype"]).rstrip("/").rsplit("/", 1)[-1].lower())
        local = sorted(types & LOCAL_BUSINESS_TYPES)
        evidence = {"types": sorted(types), "invalid_blocks": invalid}
        if local:
            return self.passed(
                f"The homepage has {local[0]} structured data.",
                value=local[0],
                verify=verify,
                evidence=evidence,
            )
        if invalid:
            return self.fail(
                f"The homepage has {plural(invalid, 'structured-data block')} that "
                f"{'is' if invalid == 1 else 'are'} not valid JSON.",
                verify=verify,
                evidence=evidence,
            )
        if types:
            return self.warn(
                "The homepage has structured data, but no LocalBusiness type.",
                verify=verify,
                evidence=evidence,
            )
        return self.fail(
            "The homepage has no structured data describing the business.", verify=verify
        )


@register
class ImageAlt(Check):
    id = "seo.image_alt"
    category = "seo"
    title = "Image alt text"
    severity = Severity.MINOR

    def run(self, snap: SiteSnapshot) -> CheckResult:
        page = snap.homepage
        if reason := unreadable_reason(page):
            return self.unknown(f"We could not confirm image alt text: {reason}.")
        assert page is not None
        images = [img for img in page.images() if not _is_pixel(img)]
        if not images:
            return self.na("Not applicable: the homepage has no content images.")
        missing = sum(1 for img in images if not img.has_attr("alt"))  # alt="" counts as present
        share = missing / len(images)
        value = f"{missing} of {len(images)}"
        verify = "View the homepage source and look for <img> tags without an alt attribute."
        if share > ALT_FAIL_SHARE:
            return self.fail(
                f"{value} homepage images have no alt attribute.", value=value, verify=verify
            )
        return self.passed(
            f"{value} homepage images lack an alt attribute.", value=value, verify=verify
        )


@register
class ThinContent(Check):
    id = "seo.thin_content"
    category = "seo"
    title = "Amount of homepage text"
    severity = Severity.MINOR
    confidence = Confidence.LOW

    def run(self, snap: SiteSnapshot) -> CheckResult:
        page = snap.homepage
        if reason := unreadable_reason(page):
            return self.unknown(f"We could not confirm the amount of text: {reason}.")
        assert page is not None
        words = len(page.visible_text.split())
        if words < THIN_WORDS:
            return self.fail(
                f"The homepage has about {words} words of visible text.", value=str(words)
            )
        return self.passed(
            f"The homepage has about {words} words of visible text.", value=str(words)
        )


def _types(data: Any) -> set[str]:
    """Every @type in a JSON-LD value, including inside @graph and nested objects."""
    found: set[str] = set()
    if isinstance(data, list):
        for item in data:
            found |= _types(item)
    elif isinstance(data, dict):
        kind = data.get("@type")
        for name in kind if isinstance(kind, list) else [kind]:
            if isinstance(name, str):
                found.add(name.rsplit("/", 1)[-1].lower())
        for value in data.values():
            if isinstance(value, dict | list):
                found |= _types(value)
    return found


def _is_pixel(img: Any) -> bool:
    # 1x1 tracking pixels are not content images.
    return str(img.get("width")) in ("0", "1") or str(img.get("height")) in ("0", "1")
