from __future__ import annotations

from typer.testing import CliRunner

from alpinist import cli
from alpinist.providers.gemini_provider import ProviderError

runner = CliRunner()


def test_cli_demo_command() -> None:
    result = runner.invoke(cli.app, ["demo"])

    assert result.exit_code == 0
    assert "Running deterministic demo prompts" in result.stdout
    assert "hello alpinist" in result.stdout


def test_cli_run_command_demo_mode(monkeypatch) -> None:
    monkeypatch.setenv("DEMO_MODE", "1")
    result = runner.invoke(cli.app, ["run", "--prompt", "hello alpinist"])

    assert result.exit_code == 0
    assert "Hello from Alpinist demo mode." in result.stdout


def test_cli_run_command_handles_config_error(monkeypatch) -> None:
    monkeypatch.setenv("DEMO_MODE", "0")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    result = runner.invoke(cli.app, ["run", "--prompt", "hi"])

    assert result.exit_code == 1
    assert "Configuration error:" in result.output


def test_cli_run_command_handles_provider_error(monkeypatch) -> None:
    monkeypatch.setenv("DEMO_MODE", "1")

    class FailingAgent:
        def __init__(self, config) -> None:
            self.config = config

        def run_once(self, prompt: str) -> str:
            _ = prompt
            raise ProviderError("Gemini request failed.")

    monkeypatch.setattr(cli, "Agent", FailingAgent)
    result = runner.invoke(cli.app, ["run", "--prompt", "hi"])

    assert result.exit_code == 1
    assert "Provider error: Gemini request failed." in result.output


def test_cli_health_command(monkeypatch) -> None:
    monkeypatch.setenv("DEMO_MODE", "1")
    ok_result = runner.invoke(cli.app, ["health"])
    assert ok_result.exit_code == 0
    assert "status=ok" in ok_result.stdout

    monkeypatch.setenv("DEMO_MODE", "0")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    err_result = runner.invoke(cli.app, ["health"])
    assert err_result.exit_code == 1
    assert "GEMINI_API_KEY is required" in err_result.output


def test_cli_telegram_config_error(monkeypatch) -> None:
    monkeypatch.setenv("DEMO_MODE", "0")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    result = runner.invoke(cli.app, ["telegram"])

    assert result.exit_code == 1
    assert "Configuration error:" in result.output
