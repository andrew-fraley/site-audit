"""`site-audit doctor`: check the setup before a real run (SPEC 13). The CLI prints the lines."""

import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from site_audit import __version__
from site_audit.config import ConfigError, Settings, load_config
from site_audit.fetch.cache import Cache
from site_audit.fetch.psi import PsiClient

PSI_TEST_URL = "https://example.com/"  # a neutral page: proves the key works, says nothing else


@dataclass
class DoctorLine:
    name: str
    ok: bool | None  # None: a warning, not a failure
    detail: str


def run_doctor(config_dir: Path, settings: Settings, psi_call: bool = True) -> list[DoctorLine]:
    lines: list[DoctorLine] = []
    try:
        config = load_config(config_dir)
    except ConfigError as exc:
        return [DoctorLine("config", False, str(exc))]
    lines.append(DoctorLine("config", True, f"{config_dir / 'site-audit.yaml'} is valid"))

    if config.http.has_placeholder_contact:
        lines.append(DoctorLine("user agent", None, "still has the CHANGE_ME placeholder contact"))
    else:
        agent = config.http.user_agent.format(version=__version__)  # as actually sent
        lines.append(DoctorLine("user agent", True, agent))

    lines.append(_cache_line(config.cache.dir))

    if not settings.psi_api_key:
        lines.append(
            DoctorLine(
                "PSI key",
                None,
                "PSI_API_KEY is not set in .env; PageSpeed Insights will run at a much lower rate",
            )
        )
    elif psi_call:
        lines.append(_psi_line(settings.psi_api_key, config.psi.timeout))
    else:
        lines.append(DoctorLine("PSI key", True, "set (test call skipped)"))

    return lines


def _cache_line(cache_dir: Path) -> DoctorLine:
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        probe = cache_dir / ".doctor-write-test"
        probe.write_text("ok")
        probe.unlink()
    except OSError as exc:
        return DoctorLine("cache", False, f"{cache_dir} is not writable: {exc}")
    return DoctorLine("cache", True, f"{cache_dir} is writable")


def _psi_line(api_key: str, timeout: float) -> DoctorLine:
    # A throwaway cache, so a cached answer can never hide a broken key.
    with tempfile.TemporaryDirectory() as tmp:
        psi = PsiClient(api_key, Cache(Path(tmp), 1, now=_now), timeout)
        try:
            outcome = psi.run(PSI_TEST_URL)
        finally:
            psi.close()
    if outcome.result is not None:
        return DoctorLine(
            "PSI key",
            True,
            f"test call worked ({PSI_TEST_URL} scored {outcome.result.performance}/100)",
        )
    return DoctorLine("PSI key", False, f"test call failed: {outcome.error}")


def _now() -> datetime:
    return datetime.now(UTC)
