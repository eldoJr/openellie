import stat

import pytest

from openellie.config import ConfigError, load_settings
from openellie.secrets import load_or_create_api_token, redact


def test_unknown_config_key_rejected(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text("portt = 1\n")
    with pytest.raises(ConfigError):
        load_settings(p)


def test_http_base_url_rejected(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text('base_url = "http://insecure.example/v1"\n')
    with pytest.raises(ConfigError):
        load_settings(p)


def test_missing_config_uses_defaults(tmp_path):
    assert load_settings(tmp_path / "nope.toml").host == "127.0.0.1"


def test_api_token_is_persisted_with_0600(tmp_path):
    t1 = load_or_create_api_token(tmp_path)
    t2 = load_or_create_api_token(tmp_path)
    assert t1 == t2 and len(t1) >= 32
    assert stat.S_IMODE((tmp_path / "api_token").stat().st_mode) == 0o600


def test_redact():
    assert "abc" not in redact("key=abc and nvapi-ZZZZZZZZZZ", "abc")
    assert "nvapi-ZZZZ" not in redact("nvapi-ZZZZZZZZZZ")


def test_telegram_can_be_switched_off_without_touching_the_keychain(tmp_path, monkeypatch):
    from openellie import main

    home = tmp_path / "home"
    home.mkdir()
    (home / "config.toml").write_text("telegram_enabled = false\n")
    monkeypatch.setenv("OPENELLIE_HOME", str(home))
    monkeypatch.setattr(main, "get_nvidia_api_key", lambda: None)
    monkeypatch.setattr(main, "make_sandbox", lambda settings, state: None)

    def must_not_be_called():
        raise AssertionError("the Telegram token must not be read when Telegram is off")

    monkeypatch.setattr(main, "get_telegram_bot_token", must_not_be_called)
    settings, _app = main.build_app()
    assert settings.telegram_enabled is False
