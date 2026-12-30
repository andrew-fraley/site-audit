"""M0 smoke tests: the CLI starts, reports its version, and has a doctor command."""

import shutil
from pathlib import Path

from conftest import REAL_CONFIG_DIR
from typer.testing import CliRunner

from site_audit import __version__
from site_audit.cli import app

runner = CliRunner()


def test_version_prints_and_exits() -> None:
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert result.output.strip() == f"site-audit {__version__}"


def test_help_describes_the_tool() -> None:
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "small-business websites" in result.output
    assert "doctor" in result.output


def test_doctor_fails_without_config() -> None:
    result = runner.invoke(app, ["doctor", "--no-psi-call"])
    assert result.exit_code == 1
    assert "FAIL  config" in result.output


def test_doctor_with_config_and_no_key_warns(tmp_path: Path) -> None:
    shutil.copytree(REAL_CONFIG_DIR, tmp_path / "config")
    result = runner.invoke(app, ["doctor"])  # no key, so no PSI call is attempted
    assert result.exit_code == 0, result.output
    assert "ok    config" in result.output
    assert "user agent: still has the CHANGE_ME placeholder contact" in result.output
    assert "warn  PSI key: PSI_API_KEY is not set" in result.output


def _project(tmp_path: Path) -> Path:
    # The CLI reads config/ from the current folder (tmp_path, via conftest).
    shutil.copytree(REAL_CONFIG_DIR, tmp_path / "config")
    return Path(__file__).parent / "fixtures" / "inputs_sample.csv"


def test_batch_dry_run_prints_plan(tmp_path: Path) -> None:
    result = runner.invoke(app, ["batch", str(_project(tmp_path)), "--dry-run"])
    assert result.exit_code == 0, result.output
    assert "Sites to audit: 4" in result.output
    assert "skipped_not_target" in result.output


def test_batch_missing_url_column_exits_1(tmp_path: Path) -> None:
    csv_path = _project(tmp_path)
    result = runner.invoke(app, ["batch", str(csv_path), "--dry-run", "--url-column", "site"])
    assert result.exit_code == 1
    assert "Available columns" in result.output


def test_audit_command_end_to_end(tmp_path: Path, monkeypatch) -> None:
    import httpx
    import respx
    from fetch_helpers import FakeClock
    from fetch_helpers import make_client as fake_client
    from snap_helpers import valid_tls

    from site_audit import api

    shutil.copytree(REAL_CONFIG_DIR, tmp_path / "config")
    clock = FakeClock()
    monkeypatch.setattr(api, "make_client", lambda config, refresh: fake_client(tmp_path, clock))
    monkeypatch.setattr(api, "check_tls", lambda host, now, timeout: valid_tls())
    monkeypatch.setattr(api.time, "sleep", clock.sleep)
    good = (Path(__file__).parent / "fixtures" / "html" / "good.html").read_text()
    with respx.mock(assert_all_called=False) as mock:
        mock.get(url__regex=r".*/(robots\.txt|sitemap\.xml)$").mock(
            return_value=httpx.Response(404)
        )
        mock.get(url__regex=r"https?://(www\.)?cli-example\.com/$").mock(
            return_value=httpx.Response(200, text=good)
        )
        result = runner.invoke(
            app, ["audit", "cli-example.com", "--name", "CLI Example", "--no-psi"]
        )
    assert result.exit_code == 0, result.output
    assert "cli-example.com" in result.output and "security.http_to_https" in result.output
    assert (tmp_path / "data" / "site_audit.db").exists()
    reports = tmp_path / "output" / "oneoff" / "reports"
    assert "Website snapshot: CLI Example" in (reports / "cli-example-com.html").read_text()
    assert (
        (reports / "cli-example-com.summary.txt")
        .read_text()
        .startswith("Quick website snapshot for CLI Example (cli-example.com)")
    )
    (reports / "cli-example-com.html").unlink()
    exported = runner.invoke(app, ["export", "oneoff"])  # rebuilt from SQLite, no network
    assert exported.exit_code == 0 and (reports / "cli-example-com.html").exists()
    assert runner.invoke(app, ["export", "no-such-batch"]).exit_code == 1


def test_export_passes_with_input_to_the_api(tmp_path: Path, monkeypatch) -> None:
    from site_audit import cli

    source = tmp_path / "prospects.csv"
    source.write_text("name,website\n")
    seen: dict = {}

    def fake_export(batch, config_dir, db_path, out, with_input):
        seen.update(batch=batch, with_input=with_input)
        return [out / batch / "prospects.audited.csv"]

    monkeypatch.setattr(cli, "export_batch", fake_export)
    result = runner.invoke(app, ["export", "prospects", "--with-input", str(source)])
    assert result.exit_code == 0, result.output
    assert seen == {"batch": "prospects", "with_input": source}
    missing = runner.invoke(app, ["export", "prospects", "--with-input", "nope.csv"])
    assert missing.exit_code != 0


def test_audit_refuses_directory_and_invalid_urls(tmp_path: Path) -> None:
    shutil.copytree(REAL_CONFIG_DIR, tmp_path / "config")
    social = runner.invoke(app, ["audit", "https://www.facebook.com/somebiz"])
    assert social.exit_code == 1 and "not a business website" in social.output
    assert runner.invoke(app, ["audit", "mailto:a@b.com"]).exit_code == 1


def test_doctor_psi_test_call(tmp_path: Path) -> None:
    import httpx
    import respx

    from site_audit.fetch.psi import ENDPOINT

    shutil.copytree(REAL_CONFIG_DIR, tmp_path / "config")
    (tmp_path / ".env").write_text("PSI_API_KEY=abc\n")
    full = (Path(__file__).parent / "fixtures" / "psi_full.json").read_text()
    with respx.mock() as mock:
        mock.get(ENDPOINT).mock(return_value=httpx.Response(200, text=full))
        good = runner.invoke(app, ["doctor"])
    assert good.exit_code == 0 and "ok    PSI key: test call worked" in good.output
    with respx.mock() as mock:
        mock.get(ENDPOINT).mock(
            return_value=httpx.Response(
                400, json={"error": {"code": 400, "message": "API key not valid."}}
            )
        )
        bad = runner.invoke(app, ["doctor"])
    assert bad.exit_code == 1 and "FAIL  PSI key: test call failed" in bad.output


def _batch_env(tmp_path: Path, monkeypatch):
    from fetch_helpers import FakeClock
    from fetch_helpers import make_client as fake_client
    from snap_helpers import valid_tls

    from site_audit import api

    shutil.copytree(REAL_CONFIG_DIR, tmp_path / "config")
    clock = FakeClock()
    monkeypatch.setattr(api, "make_client", lambda config, refresh: fake_client(tmp_path, clock))
    monkeypatch.setattr(api, "check_tls", lambda host, now, timeout: valid_tls())
    return Path(__file__).parent / "fixtures" / "batch_sample.csv"


def _web(mock, blocked: str = "") -> None:
    import httpx

    from site_audit.fetch.psi import ENDPOINT

    good = (Path(__file__).parent / "fixtures" / "html" / "full_seo.html").read_text()
    psi = (Path(__file__).parent / "fixtures" / "psi_full.json").read_text()
    mock.get(ENDPOINT).mock(return_value=httpx.Response(200, text=psi))
    mock.get(url__regex=r".*/(robots\.txt|sitemap\.xml)$").mock(return_value=httpx.Response(404))
    mock.head(url__regex=r".*").mock(return_value=httpx.Response(200))
    if blocked:
        mock.get(url__regex=rf"https?://(www\.)?{blocked}/.*").mock(
            return_value=httpx.Response(403, text="<title>Just a moment...</title>")
        )
    mock.get(url__regex=r"https?://(www\.)?[a-z]+-example\.com/.*").mock(
        return_value=httpx.Response(200, text=good)
    )


def test_batch_command_runs_and_status_reports(tmp_path: Path, monkeypatch) -> None:
    import respx

    csv_path = _batch_env(tmp_path, monkeypatch)
    with respx.mock(assert_all_called=False) as mock:
        _web(mock)
        result = runner.invoke(app, ["batch", str(csv_path), "--with-input"])
    assert result.exit_code == 0, result.output
    assert "audited 3 this run" in result.output
    assert (tmp_path / "output" / "batch_sample" / "batch_sample.audited.csv").exists()
    status = runner.invoke(app, ["status"])
    assert status.exit_code == 0 and "batch_sample" in status.output
    assert runner.invoke(app, ["status", "nope"]).exit_code == 1


def test_batch_command_exits_2_when_a_site_needs_review(tmp_path: Path, monkeypatch) -> None:
    import respx

    csv_path = _batch_env(tmp_path, monkeypatch)
    with respx.mock(assert_all_called=False) as mock:
        _web(mock, blocked=r"bravo-example\.com")
        result = runner.invoke(app, ["batch", str(csv_path), "--name", "run1"])
    assert result.exit_code == 2, result.output
    assert "manual look" in result.output


def test_ctrl_c_handler_stops_gently_then_hard() -> None:
    import signal

    import pytest

    from site_audit.cli_batch import _stop_on_ctrl_c

    stop = _stop_on_ctrl_c()
    try:
        handler = signal.getsignal(signal.SIGINT)
        handler(signal.SIGINT, None)
        assert stop.is_set()  # first Ctrl+C: finish the current site
        with pytest.raises(KeyboardInterrupt):
            handler(signal.SIGINT, None)  # second: stop now
    finally:
        signal.signal(signal.SIGINT, signal.default_int_handler)
