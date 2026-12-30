"""Public library surface (SPEC 5, rule 5). The CLI is a thin layer over these functions."""

import hashlib
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from site_audit import paths
from site_audit.batch import BatchOptions, BatchResult, Progress, Tools, run_batch
from site_audit.config import DIRECTORY_LIST, Config, load_config, load_domain_list, load_skip_list
from site_audit.db import connect, init_db
from site_audit.fetch.cache import Cache
from site_audit.fetch.http import PoliteClient
from site_audit.fetch.psi import PsiClient
from site_audit.fetch.tls import check_tls
from site_audit.inputs import (
    Columns,
    InputError,
    InputRow,
    InputStatus,
    classify_rows,
    read_csv,
    resolve_columns,
)
from site_audit.pipeline import SiteAudit, audit_site
from site_audit.reports.write import write_batch_outputs, write_run_reports
from site_audit.snapshot import SiteTarget
from site_audit.store import get_or_create_batch, get_or_create_site, save_oneoff_row, save_run
from site_audit.store_batch import BatchStatus, batch_statuses
from site_audit.urls import matches_entry, normalize_url

ONEOFF_BATCH = "oneoff"  # SPEC 11: single audits belong to this batch


@dataclass
class BatchPlan:
    """What a batch would do, before any network call."""

    source_path: Path
    source_sha256: str
    columns: Columns
    rows: list[InputRow]

    def counts(self) -> Counter[InputStatus]:
        return Counter(row.input_status for row in self.rows)

    def to_audit(self) -> list[InputRow]:
        return [row for row in self.rows if row.input_status is InputStatus.AUDIT]


def plan_batch(
    csv_path: Path,
    config_dir: Path,
    *,
    url_column: str | None = None,
    name_column: str | None = None,
    id_column: str | None = None,
    phone_column: str | None = None,
    include_skipped: bool = False,
) -> BatchPlan:
    """Read the CSV (never writing to it) and classify every row."""
    config = load_config(config_dir)
    data = csv_path.read_bytes()
    header, raw_rows = read_csv(data)
    overrides = {"url": url_column, "name": name_column, "id": id_column, "phone": phone_column}
    columns = resolve_columns(header, config.input, overrides)
    rows = classify_rows(
        raw_rows,
        columns,
        directory=load_domain_list(config_dir / DIRECTORY_LIST),
        skip=load_skip_list(config_dir),
        include_skipped=include_skipped,
    )
    return BatchPlan(csv_path, hashlib.sha256(data).hexdigest(), columns, rows)


@dataclass
class AuditResult:
    site_key: str
    run_id: int
    audit: SiteAudit
    report_paths: list[Path]


def _cache(config: Config) -> Cache:
    return Cache(config.cache.dir, config.cache.ttl_days, now=lambda: datetime.now(UTC))


def make_client(config: Config, refresh: bool) -> PoliteClient:
    """The real client: filesystem cache under config.cache.dir, real clock and sleep."""
    return PoliteClient(config.http, _cache(config), refresh=refresh)


def make_psi(config: Config, api_key: str, refresh: bool) -> PsiClient:
    """The real PageSpeed Insights client (works without a key, at a much lower rate)."""
    return PsiClient(api_key, _cache(config), config.psi.timeout, refresh=refresh)


def audit_url(
    url: str,
    config_dir: Path,
    db_path: Path,
    *,
    name: str | None = None,
    refresh: bool = False,
    probe_links: bool = True,
    run_psi: bool = True,
    psi_api_key: str = "",
    out_root: Path | None = None,
) -> AuditResult:
    """Audit one website now, save it under the `oneoff` batch, and return the result.

    Raises InvalidUrl for an unreadable address and InputError for a directory or
    social-media page (those are never audited, SPEC 2).
    """
    out_root = out_root or paths.OUTPUT_DIR
    config = load_config(config_dir)
    url_info = normalize_url(url)
    directory = load_domain_list(config_dir / DIRECTORY_LIST)
    if any(matches_entry(url_info.host, url_info.path, entry) for entry in directory):
        raise InputError(f"{url_info.host} is a directory or social site, not a business website.")
    target = SiteTarget(site_key=url_info.site_key, host=url_info.host, name=name)
    client = make_client(config, refresh)
    psi = make_psi(config, psi_api_key, refresh) if run_psi else None
    try:
        audit = audit_site(
            target,
            client,
            config,
            now=lambda: datetime.now(UTC),
            tls_check=lambda host, now: check_tls(host, now, config.http.connect_timeout),
            sleep=time.sleep,
            probe_links=probe_links,
            psi=psi,
        )
    finally:
        client.close()
        if psi is not None:
            psi.close()
    conn = connect(db_path)
    try:
        init_db(conn)
        batch_id = get_or_create_batch(conn, ONEOFF_BATCH)
        site_id = get_or_create_site(conn, target.site_key)
        run_id = save_run(
            conn,
            batch_id,
            site_id,
            audit.run,
            audit.results,
            audit.score,
            config.scoring.severity_points,
            fetch_log=client.log + (psi.log if psi else []),
        )
        save_oneoff_row(conn, batch_id, site_id, target.site_key, name, url, url_info.url_norm)
        written = write_run_reports(conn, run_id, config, out_root)
    finally:
        conn.close()
    return AuditResult(target.site_key, run_id, audit, written)


def export_batch(
    batch: str,
    config_dir: Path,
    db_path: Path,
    out_root: Path | None = None,
    with_input: Path | None = None,
) -> list[Path]:
    """Rebuild every file for a batch from SQLite alone: no network (SPEC 5, rule 3)."""
    out_root = out_root or paths.OUTPUT_DIR
    if not db_path.exists():
        raise InputError(f"No database at {db_path}; run an audit first.")
    config = load_config(config_dir)
    conn = connect(db_path)
    try:
        return write_batch_outputs(conn, batch, config, out_root, with_input)
    finally:
        conn.close()


def run_batch_csv(
    csv_path: Path,
    config_dir: Path,
    db_path: Path,
    options: BatchOptions,
    *,
    columns: dict[str, str | None] | None = None,
    include_skipped: bool = False,
    refresh: bool = False,
    psi_api_key: str = "",
    out_root: Path | None = None,
    should_stop: Callable[[], bool] = lambda: False,
    on_progress: Callable[[Progress], None] = lambda progress: None,
) -> BatchResult:
    """Audit every site in a CSV (resumable), then write all batch outputs (SPEC 6.4, 12)."""
    out_root = out_root or paths.OUTPUT_DIR
    columns = columns or {}
    plan = plan_batch(
        csv_path,
        config_dir,
        url_column=columns.get("url"),
        name_column=columns.get("name"),
        id_column=columns.get("id"),
        phone_column=columns.get("phone"),
        include_skipped=include_skipped,
    )
    config = load_config(config_dir)
    client = make_client(config, refresh)
    psi = make_psi(config, psi_api_key, refresh)
    tools = Tools(
        client=client,
        psi=psi,
        now=lambda: datetime.now(UTC),
        tls_check=lambda host, now: check_tls(host, now, config.http.connect_timeout),
        sleep=time.sleep,
    )
    conn = connect(db_path)
    try:
        init_db(conn)
        return run_batch(
            plan.rows,
            plan.source_path,
            plan.source_sha256,
            config,
            conn,
            out_root,
            options,
            tools,
            load_domain_list(config_dir / DIRECTORY_LIST),
            should_stop,
            on_progress,
        )
    finally:
        conn.close()
        client.close()
        psi.close()


def batch_status(db_path: Path, name: str | None = None) -> list[BatchStatus]:
    if not db_path.exists():
        return []
    conn = connect(db_path)
    try:
        return batch_statuses(conn, name)
    finally:
        conn.close()
