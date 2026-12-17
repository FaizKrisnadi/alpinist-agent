from pathlib import Path

import pytest

from alpinist.config import Config, ConfigError


def _clear_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in (
        "DEMO_MODE",
        "GEMINI_API_KEY",
        "TELEGRAM_BOT_TOKEN",
        "GEMINI_MODEL",
        "LOG_LEVEL",
        "TELEGRAM_ALLOWED_USER_IDS",
        "TELEGRAM_ALLOWED_CHAT_IDS",
        "MAX_HISTORY_TURNS",
    ):
        monkeypatch.delenv(key, raising=False)


def test_default_demo_mode_without_keys(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _clear_env(monkeypatch)
    monkeypatch.chdir(tmp_path)

    config = Config.from_env()

    assert config.demo_mode is True
    assert config.gemini_api_key is None
    assert config.telegram_bot_token is None
    assert config.gemini_model == "gemini-2.5-flash"
    assert config.telegram_allowed_user_ids == frozenset()
    assert config.telegram_allowed_chat_ids == frozenset()
    assert config.max_history_turns == 20
    config.validate_for_agent()


def test_from_env_loads_dotenv_without_overriding_shell(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _clear_env(monkeypatch)
    (tmp_path / ".env").write_text(
        "DEMO_MODE=0\n"
        "GEMINI_API_KEY=dotenv-key\n"
        "GEMINI_MODEL=gemini-2.5-pro\n"
        "TELEGRAM_ALLOWED_USER_IDS=101, 202\n"
        "TELEGRAM_ALLOWED_CHAT_IDS=-100123, 456\n"
        "MAX_HISTORY_TURNS=7\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("GEMINI_MODEL", "shell-override-model")
    monkeypatch.chdir(tmp_path)

    config = Config.from_env()

    assert config.demo_mode is False
    assert config.gemini_api_key == "dotenv-key"
    assert config.gemini_model == "shell-override-model"
    assert config.telegram_allowed_user_ids == frozenset({101, 202})
    assert config.telegram_allowed_chat_ids == frozenset({-100123, 456})
    assert config.max_history_turns == 7


@pytest.mark.parametrize(
    ("env_var", "value"),
    [
        ("DEMO_MODE", "maybe"),
        ("TELEGRAM_ALLOWED_USER_IDS", "123,not-an-id"),
        ("TELEGRAM_ALLOWED_CHAT_IDS", "abc"),
        ("MAX_HISTORY_TURNS", "-1"),
        ("MAX_HISTORY_TURNS", "ten"),
    ],
)
def test_from_env_invalid_values_raise_config_error(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    env_var: str,
    value: str,
) -> None:
    _clear_env(monkeypatch)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(env_var, value)

    with pytest.raises(ConfigError):
        Config.from_env()


def test_validate_requires_keys_in_real_mode() -> None:
    with pytest.raises(ConfigError, match="GEMINI_API_KEY"):
        Config(demo_mode=False, gemini_api_key=None).validate_for_agent()

    with pytest.raises(ConfigError, match="TELEGRAM_BOT_TOKEN"):
        Config(
            demo_mode=False, gemini_api_key="key", telegram_bot_token=None
        ).validate_for_telegram()

    with pytest.raises(ConfigError, match="MAX_HISTORY_TURNS"):
        Config(demo_mode=True, max_history_turns=-1).validate_for_agent()
