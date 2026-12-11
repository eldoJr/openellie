import stat

from openellie.allowlist import MAX_PENDING, Allowlist


def test_persists_with_0600(tmp_path):
    p = tmp_path / "a.json"
    a = Allowlist(p)
    a.allow(5)
    assert Allowlist(p).is_allowed(5)
    assert stat.S_IMODE(p.stat().st_mode) == 0o600


def test_deny_and_unknown_user(tmp_path):
    a = Allowlist(tmp_path / "a.json")
    assert not a.is_allowed(1)
    a.allow(1)
    assert a.deny(1) is True
    assert a.deny(1) is False


def test_pending_is_bounded_and_names_are_cleaned(tmp_path):
    a = Allowlist(tmp_path / "a.json")
    for i in range(MAX_PENDING + 5):
        a.note_pending(i, "A\x1b[31m" + "x" * 200, None)
    pend = a.pending()
    assert len(pend) == MAX_PENDING
    assert all("\x1b" not in p["first_name"] and len(p["first_name"]) <= 64 for p in pend)


def test_allowed_user_is_not_listed_pending(tmp_path):
    a = Allowlist(tmp_path / "a.json")
    a.allow(3)
    a.note_pending(3, "x", "y")
    assert a.pending() == []
