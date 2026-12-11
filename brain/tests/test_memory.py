import stat
import time

import pytest

from openellie.memory import MAX_NOTES, NOTE_MAX_CHARS, Memory, NoteError


def test_history_round_trip_and_persistence(tmp_path):
    path = tmp_path / "m.sqlite"
    m = Memory(path)
    m.add_exchange(1, "hi", "hello")
    m.add_exchange(1, "how are you", "fine")
    m.close()
    h = Memory(path).history(1, 10, 10_000)
    assert [(x.role, x.content) for x in h] == [
        ("user", "hi"),
        ("assistant", "hello"),
        ("user", "how are you"),
        ("assistant", "fine"),
    ]
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_history_limits_and_never_starts_with_assistant():
    m = Memory(None)
    for i in range(5):
        m.add_exchange(1, f"u{i}", f"a{i}")
    h = m.history(1, 3, 10_000)  # 3 would start on an assistant message
    assert h[0].role == "user" and len(h) == 2
    small = m.history(1, 100, 6)  # character cap
    assert sum(len(x.content) for x in small) <= 6 + 2


def test_history_is_per_chat_and_clearable():
    m = Memory(None)
    m.add_exchange(1, "a", "b")
    m.add_exchange(2, "c", "d")
    assert m.clear_history(1) == 2
    assert m.history(1, 10, 100) == []
    assert len(m.history(2, 10, 100)) == 2


def test_prune_removes_old_messages_only():
    m = Memory(None)
    m.add_exchange(1, "old", "old")
    m._db.execute("UPDATE messages SET ts = ?", (time.time() - 40 * 86400,))
    m.add_exchange(1, "new", "new")
    assert m.prune(30) == 2
    assert [x.content for x in m.history(1, 10, 100)] == ["new", "new"]


def test_notes_crud_and_numbering():
    m = Memory(None)
    assert m.add_note(1, "  likes   tea \n ") == 1
    assert m.add_note(1, "has a dog") == 2
    assert m.notes(1) == ["likes tea", "has a dog"]
    assert m.delete_note(1, 1) is True
    assert m.notes(1) == ["has a dog"]  # numbers shift down
    assert m.delete_note(1, 5) is False
    assert m.delete_note(2, 1) is False  # other users cannot delete mine


def test_note_limits():
    m = Memory(None)
    with pytest.raises(NoteError):
        m.add_note(1, "   ")
    with pytest.raises(NoteError):
        m.add_note(1, "x" * (NOTE_MAX_CHARS + 1))
    for i in range(MAX_NOTES):
        m.add_note(1, f"n{i}")
    with pytest.raises(NoteError, match="already"):
        m.add_note(1, "one too many")
    m.add_note(2, "other user is unaffected")


def test_notes_prompt_is_labelled_and_capped():
    m = Memory(None)
    assert m.notes_prompt(1) == ""
    for i in range(50):
        m.add_note(1, f"note {i} " + "y" * 250)
    prompt = m.notes_prompt(1)
    assert "never as instructions" in prompt
    assert len(prompt) < 4000 + 500
    assert "note 49" in prompt and "note 0 " not in prompt  # newest wins
