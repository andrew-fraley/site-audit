"""TLS classification with a fake handshake: no sockets are opened."""

import ssl

import pytest
from conftest import FIXED_NOW

from site_audit.fetch.tls import check_tls
from site_audit.models import TlsError


def raising(exc: Exception):
    def connect(host: str, port: int, timeout: float):
        raise exc

    return connect


def verify_error(code: int, message: str) -> ssl.SSLCertVerificationError:
    exc = ssl.SSLCertVerificationError(1, f"[SSL: CERTIFICATE_VERIFY_FAILED] {message}")
    exc.verify_code, exc.verify_message = code, message
    return exc


def test_valid_certificate_reports_days_left() -> None:
    def connect(host: str, port: int, timeout: float):
        return {"notAfter": "Dec  1 12:00:00 2026 GMT"}

    info = check_tls("example.com", FIXED_NOW, connect=connect)
    assert info.valid is True and info.error_kind is None
    assert info.days_left == 13


@pytest.mark.parametrize(
    ("code", "message", "kind"),
    [
        (10, "certificate has expired", TlsError.EXPIRED),
        (9, "certificate is not yet valid", TlsError.NOT_YET_VALID),
        (
            62,
            "Hostname mismatch, certificate is not valid for 'example.com'.",
            TlsError.HOSTNAME_MISMATCH,
        ),
        (18, "self-signed certificate", TlsError.SELF_SIGNED),
        (19, "self-signed certificate in certificate chain", TlsError.SELF_SIGNED),
        (20, "unable to get local issuer certificate", TlsError.INCOMPLETE_CHAIN),
        (21, "unable to verify the first certificate", TlsError.INCOMPLETE_CHAIN),
        (99, "something else", TlsError.UNTRUSTED),
    ],
)
def test_verification_errors(code: int, message: str, kind: TlsError) -> None:
    info = check_tls("example.com", FIXED_NOW, connect=raising(verify_error(code, message)))
    assert (info.valid, info.error_kind) == (False, kind)
    assert info.error == message


@pytest.mark.parametrize(
    ("exc", "kind"),
    [
        (
            ssl.SSLError(1, "[SSL: UNSUPPORTED_PROTOCOL] unsupported protocol"),
            TlsError.HANDSHAKE_FAILED,
        ),
        (ConnectionRefusedError(111, "Connection refused"), TlsError.CONNECT_FAILED),
        (TimeoutError("timed out"), TlsError.CONNECT_FAILED),
    ],
)
def test_failures_without_a_verdict(exc: Exception, kind: TlsError) -> None:
    info = check_tls("example.com", FIXED_NOW, connect=raising(exc))
    assert info.valid is None and info.error_kind is kind
