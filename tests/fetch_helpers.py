"""Shared test doubles for the fetch layer: a fake clock and a ready-made client."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

from site_audit.config import HttpConfig
from site_audit.fetch.cache import Cache
from site_audit.fetch.http import PoliteClient

BASE_TIME = datetime(2026, 11, 18, 12, 0, tzinfo=UTC)
TEST_UA = "site-audit/{version} (+https://example.org/bot; mailto:test@example.org)"


class FakeClock:
    """Monotonic seconds that only move when the client sleeps (or a test says so)."""

    def __init__(self) -> None:
        self.t = 1000.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.t += seconds

    def now(self) -> datetime:
        return BASE_TIME + timedelta(seconds=self.t - 1000.0)


class NoJitter:
    def uniform(self, low: float, high: float) -> float:
        return low


def http_config(**overrides: object) -> HttpConfig:
    values: dict[str, object] = {
        "user_agent": TEST_UA,
        "min_delay_seconds": 2.0,
        "connect_timeout": 10,
        "read_timeout": 20,
        "max_redirects": 8,
        "max_body_bytes": 2_000_000,
    }
    return HttpConfig(**(values | overrides))  # type: ignore[arg-type]


def make_client(
    tmp_path: Path, clock: FakeClock, refresh: bool = False, **config: object
) -> PoliteClient:
    cache = Cache(tmp_path / "cache", ttl_days=7, now=clock.now)
    return PoliteClient(
        http_config(**config),
        cache,
        refresh=refresh,
        clock=clock,
        sleep=clock.sleep,
        now=clock.now,
        rng=NoJitter(),
    )  # type: ignore[arg-type]
