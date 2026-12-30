"""contact.* checks, including the tricky cases from BUILD_GUIDE M6."""

import pytest
from conftest import FIXED_NOW
from snap_helpers import SITE, fetched, healthy

from site_audit.checks.contact import (
    ClickToCall,
    EmailVisible,
    NapPhoneMatch,
    PhoneVisible,
    phones_in,
)
from site_audit.checks.contact_forms import ContactForm, ContactPage, PrivacyPolicy
from site_audit.models import Confidence, SiteSnapshot, Status
from site_audit.page import Page

CONTACT_URL = f"https://{SITE}/contact"


def site(home: str, contact: str | None = None, **fields) -> SiteSnapshot:
    snap = healthy("good.html", **fields)
    assert snap.homepage is not None
    snap.homepage.html = home
    if contact is not None:
        snap.contact_link, snap.contact_source = CONTACT_URL, "contact"
        snap.contact_fetch = fetched(CONTACT_URL, (CONTACT_URL, 200))
        snap.contact_page = Page(url=CONTACT_URL, status=200, html=contact)
    return snap


def shell_site() -> SiteSnapshot:
    snap = site('<div id="root"></div>')
    assert snap.homepage is not None
    snap.homepage.is_unrendered_shell = True
    return snap


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Call (706) 235-2269 today", ["7062352269"]),
        ("Call 706.235.2269", ["7062352269"]),
        ("Call 706-235-2269 or +1 706 555 0100", ["7062352269", "7065550100"]),
        ("Order #7062352269", []),  # an unformatted 10-digit run is an ID, not a phone
        ("Call 106-235-2269", []),  # area codes never start with 0 or 1
        ("Zip 30161-1234", []),
    ],
)
def test_phone_formats(text: str, expected: list[str]) -> None:
    assert phones_in(text) == expected


def test_phone_visible() -> None:
    result = PhoneVisible().run(site("<p>Call (706) 235-2269</p>"))
    assert (result.status, result.value) == (Status.PASS, "(706) 235-2269")
    on_contact_page = site("<p>Welcome</p>", contact="<p>Phone: 706.235.2269</p>")
    assert PhoneVisible().run(on_contact_page).status is Status.PASS
    in_image = site('<img src="banner.png" alt="Call us at 706-235-2269">')
    assert PhoneVisible().run(in_image).status is Status.PASS
    button_only = site('<a href="tel:+17062352269">Call now</a>')
    assert PhoneVisible().run(button_only).status is Status.WARN
    missing = PhoneVisible().run(site("<p>Welcome</p>"))
    assert (missing.status, missing.confidence) == (Status.FAIL, Confidence.MEDIUM)
    assert PhoneVisible().run(shell_site()).status is Status.UNKNOWN  # could be JS-injected


def test_click_to_call_tel_link_only_in_footer() -> None:
    footer = site("<main>Hi</main><footer><a href='tel:7062352269'>706-235-2269</a></footer>")
    assert ClickToCall().run(footer).status is Status.PASS
    assert ClickToCall().run(site("<p>706-235-2269</p>")).status is Status.FAIL
    assert ClickToCall().run(shell_site()).status is Status.UNKNOWN


@pytest.mark.parametrize(
    ("html", "status"),
    [
        ('<a href="mailto:info@example-accounting.com?subject=Hi">Email</a>', Status.PASS),
        ("<p>Write to office@example-accounting.com</p>", Status.PASS),
        ("<p>info [at] example-accounting [dot] com</p>", Status.PASS),
        ('<a href="/cdn-cgi/l/email-protection#abc">[email protected]</a>', Status.PASS),
        ('<img src="logo@2x.png" alt=""><p>No email here.</p>', Status.FAIL),
    ],
)
def test_email_visible(html: str, status: Status) -> None:
    assert EmailVisible().run(site(html)).status is status


def test_nap_phone_match() -> None:
    page = "<p>Call 706.235.2269</p>"
    assert NapPhoneMatch().run(site(page, maps_phone="(706) 235-2269")).status is Status.PASS
    assert NapPhoneMatch().run(site(page, maps_phone="+1 706-555-0100")).status is Status.FAIL
    assert NapPhoneMatch().run(site(page, maps_phone=None)).status is Status.NA
    no_phone = site("<p>hi</p>", maps_phone="(706) 235-2269")
    assert NapPhoneMatch().run(no_phone).status is Status.UNKNOWN


@pytest.mark.parametrize(
    ("html", "status"),
    [
        (
            '<form><input name="email" type="email"><textarea name="msg"></textarea>'
            "<button>Send</button></form>",
            Status.PASS,
        ),
        ('<form><input name="name"><input type="submit" value="Go"></form>', Status.PASS),
        ('<iframe src="https://form.jotform.com/123"></iframe>', Status.PASS),
        ('<div class="gform_wrapper">loading</div>', Status.PASS),
        # Seen in the real batch: a site-builder form in an iframe on the contact page.
        (
            '<iframe src="https://sitebuilder.homestead.com/~site/siteapps/'
            'contactusform.action?&amp;LIVE=true"></iframe>',
            Status.PASS,
        ),
        # Map and tag-manager iframes are not forms, whatever their query strings hold.
        ('<iframe src="https://www.google.com/maps/embed?pb=!1m18!2sform"></iframe>', Status.FAIL),
        ('<iframe src="https://www.googletagmanager.com/ns.html?id=GTM-X"></iframe>', Status.FAIL),
        ('<iframe src="about:blank"></iframe>', Status.FAIL),
        ('<form role="search"><input name="s"><button>Search</button></form>', Status.FAIL),
        ('<form action="/search"><input name="q"><button>Go</button></form>', Status.FAIL),
        (
            '<form><input type="text"><button type="button">Not a submit</button></form>',
            Status.FAIL,
        ),
    ],
)
def test_contact_form(html: str, status: Status) -> None:
    assert ContactForm().run(site(html)).status is status


def test_contact_form_on_contact_page_and_unknown_on_shell() -> None:
    form = "<form><textarea></textarea><button>Send</button></form>"
    assert ContactForm().run(site("<p>hi</p>", contact=form)).status is Status.PASS
    assert ContactForm().run(shell_site()).status is Status.UNKNOWN


def test_empty_page_never_supports_an_absence() -> None:
    # Seen in the real batch: an unrecognized bot check returned HTTP 202 with no body,
    # and every "we did not find" finding was false.
    empty = site("")
    for check in (PhoneVisible, ClickToCall, ContactForm, PrivacyPolicy):
        result = check().run(empty)
        assert result.status is Status.UNKNOWN, check.id
        assert "came back empty" in result.finding


def test_contact_page() -> None:
    assert ContactPage().run(site("<p>hi</p>", contact="<p>Contact us</p>")).status is Status.PASS
    broken = site("<p>hi</p>", contact="<p>gone</p>")
    broken.contact_fetch = fetched(CONTACT_URL, (CONTACT_URL, 404))
    assert ContactPage().run(broken).status is Status.FAIL
    assert ContactPage().run(site("<p>no links</p>")).status is Status.FAIL
    assert ContactPage().run(shell_site()).status is Status.UNKNOWN


def test_privacy_policy() -> None:
    assert PrivacyPolicy().run(site('<a href="/privacy-policy">Privacy</a>')).status is Status.PASS
    assert PrivacyPolicy().run(site('<a href="/legal">Privacy Notice</a>')).status is Status.PASS
    assert PrivacyPolicy().run(site('<a href="/about">About</a>')).status is Status.FAIL
    assert PrivacyPolicy().run(shell_site()).status is Status.UNKNOWN


def test_fixed_now_is_used() -> None:
    assert FIXED_NOW.year == 2026  # copyright tests below rely on this
