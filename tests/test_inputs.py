"""Column resolution and row classification (SPEC 4.1, 4.2)."""

import pytest

from site_audit.config import InputConfig
from site_audit.inputs import Columns, InputError, InputStatus, classify_rows, resolve_columns

DEFAULTS = InputConfig(
    url_column="website", name_column="name", id_column="place_id", phone_column="phone"
)
COLUMNS = Columns(url="website", name="name", id="place_id", phone="phone")
DIRECTORY = ["facebook.com", "google.com/maps"]
SKIP = ["hrblock.com", ".gov"]


def classify(*urls: str, include_skipped: bool = False) -> list[InputStatus]:
    rows = [{"website": u, "name": f"biz {i}", "place_id": f"p{i}"} for i, u in enumerate(urls)]
    result = classify_rows(rows, COLUMNS, DIRECTORY, SKIP, include_skipped)
    return [r.input_status for r in result]


def test_resolve_uses_defaults_and_allows_missing_optional_columns() -> None:
    cols = resolve_columns(["website", "name"], DEFAULTS, {})
    assert cols == Columns(url="website", name="name", id=None, phone=None)


def test_missing_url_column_lists_available_columns() -> None:
    with pytest.raises(InputError, match="Available columns: name, phone"):
        resolve_columns(["name", "phone"], DEFAULTS, {})


def test_override_wins_and_a_missing_override_is_an_error() -> None:
    cols = resolve_columns(["site", "name"], DEFAULTS, {"url": "site"})
    assert cols.url == "site"
    with pytest.raises(InputError, match="'biz'"):
        resolve_columns(["website", "name"], DEFAULTS, {"name": "biz"})


def test_each_status() -> None:
    assert classify(
        "https://a-example.com/",
        "",
        "not a url",
        "https://www.facebook.com/x",
        "https://www.hrblock.com/1",
        "https://www.a-example.com/contact",
    ) == [
        InputStatus.AUDIT,
        InputStatus.NO_WEBSITE,
        InputStatus.INVALID_URL,
        InputStatus.NOT_A_WEBSITE,
        InputStatus.SKIPPED_NOT_TARGET,
        InputStatus.DUPLICATE,
    ]


def test_two_facebook_pages_are_never_duplicates() -> None:
    assert classify("https://facebook.com/a", "https://facebook.com/b") == [
        InputStatus.NOT_A_WEBSITE,
        InputStatus.NOT_A_WEBSITE,
    ]


def test_duplicate_points_at_first_row_even_when_first_is_skipped() -> None:
    rows = [
        {"website": "https://hrblock.com/1", "place_id": "first"},
        {"website": "https://www.hrblock.com/2", "place_id": "second"},
    ]
    first, second = classify_rows(rows, COLUMNS, DIRECTORY, SKIP)
    assert first.input_status is InputStatus.SKIPPED_NOT_TARGET
    assert second.input_status is InputStatus.DUPLICATE
    assert second.duplicate_of == "first"


def test_include_skipped_audits_skip_list_hosts() -> None:
    assert classify("https://tax.county.gov/", include_skipped=True) == [InputStatus.AUDIT]


def test_maps_path_entry_only_matches_maps() -> None:
    assert classify("https://www.google.com/maps/place/x", "https://sites.google.com/view/x") == [
        InputStatus.NOT_A_WEBSITE,
        InputStatus.AUDIT,
    ]


def test_row_key_falls_back_to_row_number_and_original_is_kept() -> None:
    rows = [{"website": "https://a-example.com/", "place_id": "", "tier": "A"}]
    (row,) = classify_rows(rows, COLUMNS, DIRECTORY, SKIP)
    assert row.row_key == "row-1"
    assert row.original == rows[0]
    assert row.homepage == "https://a-example.com/"
