"""Filesystem cache for fetched bodies (SPEC 6.3).

Key = sha256(method + URL + kind). Each entry is two files: the raw body and a
small JSON sidecar with whatever the caller wants to remember (status, headers,
redirect chain) plus `fetched_at`, which drives the TTL.
"""

import hashlib
import json
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any


class Cache:
    def __init__(self, root: Path, ttl_days: int, now: Callable[[], datetime]) -> None:
        self.root = root
        self.ttl = timedelta(days=ttl_days)
        self.now = now  # injected so tests can move time forward

    @staticmethod
    def key(method: str, url: str, kind: str) -> str:
        return hashlib.sha256(f"{method.upper()} {url} {kind}".encode()).hexdigest()

    def get(self, method: str, url: str, kind: str) -> tuple[bytes, dict[str, Any]] | None:
        """(body, meta) if a fresh entry exists, else None."""
        body_path, meta_path = self._paths(method, url, kind)
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            body = body_path.read_bytes()
        except (FileNotFoundError, json.JSONDecodeError):
            return None
        if self.now() - datetime.fromisoformat(meta["fetched_at"]) > self.ttl:
            return None
        return body, meta

    def put(self, method: str, url: str, kind: str, body: bytes, meta: dict[str, Any]) -> None:
        """Store an entry. meta must include an ISO-8601 `fetched_at`."""
        body_path, meta_path = self._paths(method, url, kind)
        body_path.parent.mkdir(parents=True, exist_ok=True)
        body_path.write_bytes(body)
        # Sidecar last: an entry only counts once its metadata exists.
        meta_path.write_text(json.dumps(meta, sort_keys=True), encoding="utf-8")

    def _paths(self, method: str, url: str, kind: str) -> tuple[Path, Path]:
        key = self.key(method, url, kind)
        folder = self.root / key[:2]  # 256 subfolders keep any one folder small
        return folder / f"{key}.body", folder / f"{key}.json"
