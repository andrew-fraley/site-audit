"""Certificate checks (SPEC 9, category "security"), split from security.py for size.

Both read the TLS record that fetch/tls.py made from a real handshake.
"""

from site_audit.checks import Check, register
from site_audit.models import (
    CheckResult,
    Confidence,
    RunStatus,
    Severity,
    SiteSnapshot,
    TlsError,
)

EXPIRY_FAIL_DAYS, EXPIRY_WARN_DAYS = 14, 30
_TLS_WORDS = {
    TlsError.EXPIRED: "has expired",
    TlsError.NOT_YET_VALID: "is not valid yet",
    TlsError.HOSTNAME_MISMATCH: "is issued for a different domain name",
    TlsError.SELF_SIGNED: "is self-signed (not issued by a trusted authority)",
    TlsError.UNTRUSTED: "is not trusted by standard certificate stores",
}


@register
class CertValid(Check):
    id = "security.cert_valid"
    category = "security"
    title = "Valid certificate"
    severity = Severity.CRITICAL
    summary_eligible = True

    def run(self, snap: SiteSnapshot) -> CheckResult:
        tls = snap.tls
        verify = "Open the https:// address and click the padlock to view the certificate."
        if tls is None or tls.valid is None:
            return self.unknown("We could not confirm the certificate: no TLS handshake completed.")
        if tls.valid:
            return self.passed(
                "The site's certificate is trusted and matches its name.",
                summary_line="the security certificate is valid",
                verify=verify,
            )
        if snap.run_status is RunStatus.BLOCKED:
            # A blocked (often geo-blocked) site can hand us a different certificate than
            # its real visitors get, so an invalid one proves nothing (G6 review).
            return self.unknown("We could not confirm the certificate: the site blocked our check.")
        if tls.error_kind is TlsError.INCOMPLETE_CHAIN:
            # Browsers usually repair a missing intermediate; some clients don't.
            return self.warn(
                "The server does not send its full certificate chain; most browsers repair "
                "this, some apps and older devices show an error.",
                value=str(tls.error_kind),
                summary_line="The server does not send its full certificate chain, which some "
                "phones and apps report as a security error.",
                verify="Run the domain through an SSL checker (for example SSL Labs) and look "
                "for 'chain issues'.",
                confidence=Confidence.MEDIUM,
                evidence={"error": tls.error},
            )
        words = _TLS_WORDS.get(tls.error_kind or TlsError.UNTRUSTED, _TLS_WORDS[TlsError.UNTRUSTED])
        return self.fail(
            f"The site's security certificate {words}.",
            value=str(tls.error_kind),
            summary_line=f"The site's security certificate {words}, so browsers show a warning.",
            verify=verify,
            evidence={"error": tls.error},
        )


@register
class CertExpiry(Check):
    id = "security.cert_expiry"
    category = "security"
    title = "Certificate expiry"
    severity = Severity.MAJOR
    summary_eligible = True

    def run(self, snap: SiteSnapshot) -> CheckResult:
        tls = snap.tls
        if tls is not None and tls.valid is False and snap.run_status is RunStatus.BLOCKED:
            return self.unknown(
                "We could not confirm the certificate expiry date: the site blocked our check."
            )
        if tls is not None and tls.valid is False:
            return self.na(
                "Not applicable: the certificate is not valid (see the certificate check)."
            )
        if tls is None or tls.days_left is None or tls.not_after is None:
            return self.unknown("We could not confirm the certificate expiry date.")
        days, date = tls.days_left, tls.not_after.strftime("%b %d, %Y").replace(" 0", " ")
        verify = "Click the padlock in the browser and view the certificate's 'valid to' date."
        line = f"The site's security certificate expires on {date} ({days} days after our check)."
        if days <= EXPIRY_FAIL_DAYS:
            return self.fail(line, value=f"{days} days", summary_line=line, verify=verify)
        if days <= EXPIRY_WARN_DAYS:
            return self.warn(line, value=f"{days} days", summary_line=line, verify=verify)
        return self.passed(line, value=f"{days} days", verify=verify)
