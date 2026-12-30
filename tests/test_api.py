"""plan_batch end to end on the fictional fixture CSV, plus the never-modify rule."""

import hashlib
import shutil
from pathlib import Path

from conftest import REAL_CONFIG_DIR

from site_audit.api import plan_batch
from site_audit.inputs import InputStatus

FIXTURE = Path(__file__).parent / "fixtures" / "inputs_sample.csv"


def test_fixture_plan_counts() -> None:
    plan = plan_batch(FIXTURE, REAL_CONFIG_DIR)
    counts = plan.counts()
    assert len(plan.rows) == 15
    assert counts[InputStatus.AUDIT] == 4
    assert counts[InputStatus.DUPLICATE] == 2
    assert counts[InputStatus.NO_WEBSITE] == 1
    assert counts[InputStatus.NOT_A_WEBSITE] == 3
    assert counts[InputStatus.SKIPPED_NOT_TARGET] == 2
    assert counts[InputStatus.INVALID_URL] == 3
    assert [r.site_key for r in plan.to_audit()] == [
        "example-accounting.com",
        "landscaping-example.com",
        "dental-example.com",
        "insure-example.net",
    ]
    assert plan.rows[13].row_key == "row-14"


def test_input_file_is_byte_for_byte_unchanged(tmp_path: Path) -> None:
    csv_path = tmp_path / "input.csv"
    shutil.copy(FIXTURE, csv_path)
    before = hashlib.sha256(csv_path.read_bytes()).hexdigest()
    mtime = csv_path.stat().st_mtime_ns
    plan = plan_batch(csv_path, REAL_CONFIG_DIR, include_skipped=True)
    assert hashlib.sha256(csv_path.read_bytes()).hexdigest() == before == plan.source_sha256
    assert csv_path.stat().st_mtime_ns == mtime
    assert sorted(p.name for p in tmp_path.iterdir()) == ["input.csv"]
