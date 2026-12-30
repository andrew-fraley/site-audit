"""Config loading: the shipped files validate, and bad files fail loudly."""

from pathlib import Path

import pytest
import yaml
from conftest import REAL_CONFIG_DIR

from site_audit.config import ConfigError, load_config, load_domain_list


def write_config(tmp_path: Path, change: dict) -> Path:
    data = yaml.safe_load((REAL_CONFIG_DIR / "site-audit.yaml").read_text())
    for section, values in change.items():
        data[section].update(values)
    (tmp_path / "site-audit.yaml").write_text(yaml.safe_dump(data))
    return tmp_path


def test_shipped_config_loads() -> None:
    config = load_config(REAL_CONFIG_DIR)
    assert config.input.url_column == "website"
    assert config.summary.min_confidence == "high"


def test_unknown_key_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="min_delay_second"):
        load_config(write_config(tmp_path, {"http": {"min_delay_second": 3}}))


def test_delay_under_two_seconds_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="min_delay_seconds"):
        load_config(write_config(tmp_path, {"http": {"min_delay_seconds": 0.5}}))


def test_missing_config_file(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="not found"):
        load_config(tmp_path)


def test_domain_list_skips_comments_and_lowercases(tmp_path: Path) -> None:
    path = tmp_path / "list.txt"
    path.write_text("# header\n\nFacebook.com  # social\n.GOV\n")
    assert load_domain_list(path) == ["facebook.com", ".gov"]


def test_shipped_lists_have_spec_seeds() -> None:
    assert "facebook.com" in load_domain_list(REAL_CONFIG_DIR / "directory_domains.txt")
    skip = load_domain_list(REAL_CONFIG_DIR / "skip_domains.txt")
    assert {"hrblock.com", "jacksonhewitt.com", ".gov"} <= set(skip)


def test_load_settings_reads_env_file_and_real_env_wins(tmp_path: Path, monkeypatch) -> None:
    from site_audit.config import load_settings

    env = tmp_path / ".env"
    env.write_text("PSI_API_KEY=from-file\n")
    assert load_settings(env).psi_api_key == "from-file"
    monkeypatch.setenv("PSI_API_KEY", "from-shell")
    assert load_settings(env).psi_api_key == "from-shell"
    monkeypatch.delenv("PSI_API_KEY")
    assert load_settings(tmp_path / "missing.env").psi_api_key == ""


def test_skip_list_adds_the_optional_local_file(tmp_path: Path) -> None:
    from site_audit.config import load_skip_list

    (tmp_path / "skip_domains.txt").write_text("hrblock.com\n")
    assert load_skip_list(tmp_path) == ["hrblock.com"]  # no local file: fine
    (tmp_path / "skip_domains.local.txt").write_text("# mine\nlocal-cpa.example\n")
    assert load_skip_list(tmp_path) == ["hrblock.com", "local-cpa.example"]
