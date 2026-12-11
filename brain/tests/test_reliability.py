"""A bad config.toml must not make the brain restart every 30 seconds under launchd."""

import stat

import pytest

from openellie import main


@pytest.fixture
def home(tmp_path, monkeypatch):
    state = tmp_path / "state"
    state.mkdir()
    monkeypatch.setenv("OPENELLIE_HOME", str(state))
    monkeypatch.delenv("OPENELLIE_SERVICE", raising=False)
    monkeypatch.delenv("OPENELLIE_LOG_FILE", raising=False)
    monkeypatch.setattr(main, "configure_logging", lambda path: None)
    return state


def test_check_config_accepts_a_good_file(home, capsys):
    (home / "config.toml").write_text('port = 8787\nsearch_url = "http://127.0.0.1:8888"\n')
    main.run(["--check-config"])
    assert capsys.readouterr().out.strip() == "config ok"


@pytest.mark.parametrize(
    "text",
    [
        "portt = 1\n",
        'host = "0.0.0.0"\n',
        'search_url = "http://example.com"\n',
        "port = \n",  # not valid TOML
        'port = "8787"\n',  # wrong type
        "port = true\n",
        "tools_enabled = 1\n",
        'allowed_origins = "http://localhost:4200"\n',
        "sandbox_timeout_s = []\n",
    ],
)
def test_check_config_rejects_a_bad_file_with_the_reason(home, capsys, text):
    (home / "config.toml").write_text(text)
    with pytest.raises(SystemExit) as exc:
        main.run(["--check-config"])
    assert exc.value.code == 2
    assert "config error" in capsys.readouterr().err


def test_check_config_starts_nothing(home, monkeypatch):
    (home / "config.toml").write_text("port = 8787\n")

    def must_not_run(*a, **k):
        raise AssertionError("the service must not start during a config check")

    monkeypatch.setattr(main, "build_app", must_not_run)
    monkeypatch.setattr(main.uvicorn, "run", must_not_run)
    main.run(["--check-config"])


def test_under_the_service_a_bad_config_stops_once_and_leaves_a_note(home, monkeypatch):
    (home / "config.toml").write_text("portt = 1\n")
    monkeypatch.setenv("OPENELLIE_SERVICE", "1")
    with pytest.raises(SystemExit) as exc:
        main.run([])
    # Exit code 0: launchd's KeepAlive restarts only after a failure, so it does not loop.
    assert exc.value.code == 0
    note = home / main.ERROR_NOTE
    assert "Unknown config keys" in note.read_text()
    assert stat.S_IMODE(note.stat().st_mode) == 0o600


def test_in_a_terminal_a_bad_config_still_fails_loudly(home):
    (home / "config.toml").write_text("portt = 1\n")
    with pytest.raises(SystemExit) as exc:
        main.run([])
    assert exc.value.code == 2
    assert (home / main.ERROR_NOTE).exists()


def test_a_good_start_clears_an_old_note(home, monkeypatch):
    note = home / main.ERROR_NOTE
    note.write_text("config error: old problem")
    started = []
    monkeypatch.setattr(main, "build_app", lambda: (main.load_settings(), object()))
    monkeypatch.setattr(main.uvicorn, "run", lambda *a, **k: started.append(True))
    main.run([])
    assert started == [True] and not note.exists()


def test_whole_numbers_are_accepted_where_decimals_are_expected(home, capsys):
    (home / "config.toml").write_text("sandbox_timeout_s = 12\nconfirm_timeout_s = 90.5\n")
    main.run(["--check-config"])
    assert capsys.readouterr().out.strip() == "config ok"
