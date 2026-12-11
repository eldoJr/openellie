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
