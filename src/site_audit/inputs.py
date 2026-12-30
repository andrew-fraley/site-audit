"""Read an input CSV and classify every row (SPEC 4.1, 4.2). No network, no writes.

Each input row ends up with exactly one InputStatus. The CSV is read from bytes
once, so the same bytes give both the rows and the source hash, and the file is
never opened for writing.
"""

import csv
import io
from dataclasses import dataclass, field
from enum import StrEnum

from site_audit.config import InputConfig
from site_audit.urls import InvalidUrl, matches_entry, normalize_url


class InputStatus(StrEnum):
    AUDIT = "audit"
    DUPLICATE = "duplicate"
    NO_WEBSITE = "no_website"
    INVALID_URL = "invalid_url"
    NOT_A_WEBSITE = "not_a_website"
    SKIPPED_NOT_TARGET = "skipped_not_target"


class InputError(Exception):
    """The CSV cannot be used as given (for example, the URL column is missing)."""


@dataclass(frozen=True)
class Columns:
    """Resolved column names; None means the optional column is absent."""

    url: str
    name: str | None
    id: str | None
    phone: str | None


@dataclass
class InputRow:
    row_number: int  # 1-based data row, header excluded
    row_key: str  # place_id, or row-<n> when there is none
    name: str | None
    phone: str | None
    url_raw: str  # the cell exactly as written
    input_status: InputStatus
    input_note: str = ""
    url_norm: str | None = None
    site_key: str | None = None
    homepage: str | None = None
    duplicate_of: str | None = None  # row_key of the earlier row for the same site
    original: dict[str, str] = field(default_factory=dict)  # every column, untouched


def read_csv(data: bytes) -> tuple[list[str], list[dict[str, str]]]:
    """Parse CSV bytes into (header, rows). utf-8-sig drops a BOM from Excel exports."""
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise InputError(f"CSV is not UTF-8 text: {exc}") from exc
    reader = csv.DictReader(io.StringIO(text, newline=""))
    rows = [{k: (v or "") for k, v in row.items() if k is not None} for row in reader]
    return list(reader.fieldnames or []), rows


def resolve_columns(
    header: list[str], defaults: InputConfig, overrides: dict[str, str | None]
) -> Columns:
    """Pick column names: a CLI override wins over the config default.

    The URL column is required. A missing optional column is fine when it is only
    the default, but an explicit override that does not exist is an error.
    """

    def pick(role: str, default: str, required: bool) -> str | None:
        override = overrides.get(role)
        chosen = override or default
        if chosen in header:
            return chosen
        if required or override:
            raise InputError(
                f"{role} column {chosen!r} not found. Available columns: {', '.join(header)}"
            )
        return None

    return Columns(
        url=pick("url", defaults.url_column, required=True) or "",
        name=pick("name", defaults.name_column, required=False),
        id=pick("id", defaults.id_column, required=False),
        phone=pick("phone", defaults.phone_column, required=False),
    )


def classify_rows(
    rows: list[dict[str, str]],
    columns: Columns,
    directory: list[str],
    skip: list[str],
    include_skipped: bool = False,
) -> list[InputRow]:
    """Give every row one InputStatus, in input order."""
    first_by_site: dict[str, InputRow] = {}
    result = []
    for n, original in enumerate(rows, start=1):
        row = _base_row(n, original, columns)
        result.append(row)
        if not row.url_raw.strip():
            row.input_status = InputStatus.NO_WEBSITE
            continue
        try:
            url = normalize_url(row.url_raw)
        except InvalidUrl as exc:
            row.input_status, row.input_note = InputStatus.INVALID_URL, str(exc)
            continue
        row.url_norm, row.site_key, row.homepage = url.url_norm, url.site_key, url.homepage

        # Directory check comes before dedupe: two different businesses' Facebook
        # pages share a host but must never share a result.
        if entry := _first_match(url.host, url.path, directory):
            row.input_status, row.input_note = InputStatus.NOT_A_WEBSITE, f"directory: {entry}"
        elif first := first_by_site.get(url.site_key):
            row.input_status = InputStatus.DUPLICATE
            row.duplicate_of = first.row_key
            row.input_note = f"same site as row {first.row_number}"
        else:
            first_by_site[url.site_key] = row
            entry = _first_match(url.host, url.path, skip)
            if entry and not include_skipped:
                row.input_status = InputStatus.SKIPPED_NOT_TARGET
                row.input_note = f"skip list: {entry}"
            else:
                row.input_status = InputStatus.AUDIT
    return result


def _base_row(n: int, original: dict[str, str], columns: Columns) -> InputRow:
    def cell(column: str | None) -> str | None:
        value = original.get(column, "").strip() if column else ""
        return value or None

    return InputRow(
        row_number=n,
        row_key=cell(columns.id) or f"row-{n}",
        name=cell(columns.name),
        phone=cell(columns.phone),
        url_raw=original.get(columns.url, ""),
        input_status=InputStatus.AUDIT,  # placeholder; classify_rows always sets it
        original=original,
    )


def _first_match(host: str, path: str, entries: list[str]) -> str | None:
    return next((e for e in entries if matches_entry(host, path, e)), None)
