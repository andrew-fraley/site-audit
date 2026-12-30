"""Shared pytest setup. pytest loads this file automatically before any test.

RULES: tests never touch the network, never read the real .env,
and never write to the real data/ or output/ folders.
"""

import socket
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from site_audit import paths
from site_audit.models import SiteSnapshot
from site_audit.page import Page

# The repo's shipped config/ folder, for tests that check it on purpose.
REAL_CONFIG_DIR = Path(__file__).resolve().parents[1] / "config"

# Variables .env can set; cleared so a developer's shell can't leak into tests.
ENV_NAMES = ["PSI_API_KEY"]


@pytest.fixture(autouse=True)
def _no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    # Fail loudly instead of silently calling a live site. respx never opens
    # sockets, so mocked HTTP keeps working. Unix sockets stay allowed for tooling.
    real_connect = socket.socket.connect

    def guarded_connect(self: socket.socket, address: Any) -> Any:
        if self.family == socket.AF_UNIX:
            return real_connect(self, address)
        raise RuntimeError(f"Test tried to open a network connection to {address!r}")

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)


@pytest.fixture(autouse=True)
def _isolate_from_real_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Every test gets its own .env, config/, data/ and output/ inside its temp folder,
    # so the real ones are out of reach. The CLI reads these at run time.
    values = {
        "ENV_FILE": tmp_path / ".env",
        "CONFIG_DIR": tmp_path / "config",
        "DATA_DIR": tmp_path / "data",
        "DB_PATH": tmp_path / "data" / "site_audit.db",
        "OUTPUT_DIR": tmp_path / "output",
    }
    for name, value in values.items():
        monkeypatch.setattr(paths, name, value)
    monkeypatch.chdir(tmp_path)


@pytest.fixture(autouse=True)
def _isolate_from_env_vars(monkeypatch: pytest.MonkeyPatch) -> None:
    # setenv first makes monkeypatch remember "was unset", so anything a test's
    # load_dotenv writes is removed afterwards; delenv then starts us clean.
    for name in ENV_NAMES:
        monkeypatch.setenv(name, "")
        monkeypatch.delenv(name)


FIXTURES = Path(__file__).parent / "fixtures"
FIXED_NOW = datetime(2026, 11, 18, 12, 0, tzinfo=UTC)


def make_snapshot(html_file: str | None = None, **page_fields: Any) -> SiteSnapshot:
    """A hand-built snapshot whose homepage is a fixture file (or None for 'not fetched')."""
    homepage = None
    if html_file is not None:
        html = (FIXTURES / "html" / html_file).read_text(encoding="utf-8")
        fields = {"url": "https://example-accounting.com/", "status": 200, "html": html}
        homepage = Page(**(fields | page_fields))
    return SiteSnapshot(site_key="example-accounting.com", fetched_at=FIXED_NOW, homepage=homepage)
