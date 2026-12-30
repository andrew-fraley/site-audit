"""Inspect a host's TLS certificate with the standard library (SPEC 6, M3).

Records whether the handshake verified and, if not, which kind of failure it
was. It never decides severity; security.cert_valid does that.
"""

import socket
import ssl
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from site_audit.models import TlsError, TlsInfo

# OpenSSL X509_V_ERR_* codes we name. Anything else is recorded as UNTRUSTED.
_VERIFY_CODES = {
    9: TlsError.NOT_YET_VALID,
    10: TlsError.EXPIRED,
    18: TlsError.SELF_SIGNED,  # self-signed leaf
    19: TlsError.SELF_SIGNED,  # self-signed certificate in the chain
    20: TlsError.INCOMPLETE_CHAIN,  # unable to get local issuer certificate
    21: TlsError.INCOMPLETE_CHAIN,  # unable to verify the first certificate
    62: TlsError.HOSTNAME_MISMATCH,
}

Handshake = Callable[[str, int, float], dict[str, Any]]


def handshake(host: str, port: int, timeout: float) -> dict[str, Any]:
    """Open a verified TLS connection and return the peer certificate (the only real I/O)."""
    context = ssl.create_default_context()
    with socket.create_connection((host, port), timeout=timeout) as sock:
        with context.wrap_socket(sock, server_hostname=host) as tls:
            return tls.getpeercert() or {}


def check_tls(
    host: str, now: datetime, timeout: float = 10.0, connect: Handshake = handshake
) -> TlsInfo:
    try:
        cert = connect(host, 443, timeout)
    except ssl.SSLCertVerificationError as exc:
        kind = _VERIFY_CODES.get(exc.verify_code, TlsError.UNTRUSTED)
        if "hostname mismatch" in str(exc).lower():
            kind = TlsError.HOSTNAME_MISMATCH
        return TlsInfo(valid=False, error_kind=kind, error=exc.verify_message or str(exc))
    except ssl.SSLError as exc:
        return TlsInfo(valid=None, error_kind=TlsError.HANDSHAKE_FAILED, error=str(exc))
    except OSError as exc:  # DNS failure, refused, timeout
        return TlsInfo(valid=None, error_kind=TlsError.CONNECT_FAILED, error=str(exc))
    not_after = _not_after(cert)
    days_left = int((not_after - now).total_seconds() // 86400) if not_after else None
    return TlsInfo(valid=True, not_after=not_after, days_left=days_left)


def _not_after(cert: dict[str, Any]) -> datetime | None:
    value = cert.get("notAfter")
    if not value:
        return None
    return datetime.fromtimestamp(ssl.cert_time_to_seconds(value), tz=UTC)
