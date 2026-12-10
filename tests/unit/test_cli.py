from __future__ import annotations

import pytest

from taglinc_gtm_mcp import __version__
from taglinc_gtm_mcp.cli import EXIT_CONFIG, EXIT_OK, main


def test_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    assert __version__ in capsys.readouterr().out


def test_doctor_reports_setup(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["doctor"]) == EXIT_OK
    out = capsys.readouterr().out
    assert "taglinc-gtm-mcp" in out
    assert "capabilities  analyze,read" in out


def test_http_transport_without_token_explains_next_step(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["serve", "--transport", "http"]) == EXIT_CONFIG
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "http-token create" in captured.err


def test_config_error_exits_cleanly(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("TAGLINC_GTM_CAPABILITIES", "read,deploy")
    assert main(["doctor"]) == EXIT_CONFIG
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "deploy" in captured.err


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "TAGLINC_GTM_CAPABILITIES",
        "TAGLINC_GTM_PROFILE",
        "TAGLINC_GTM_DEMO",
        "TAGLINC_GTM_DEFAULT_CONTAINER",
        "TAGLINC_LOG_LEVEL",
    ):
        monkeypatch.delenv(name, raising=False)
