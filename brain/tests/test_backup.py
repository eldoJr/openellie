import io
import json
import stat
import tarfile

import pytest
from fastapi.testclient import TestClient

from openellie.api import create_app
from openellie.backup import (
    PENDING,
    RESULT,
    BackupError,
    apply_pending_restore,
    check_archive,
    create_backup,
    due,
    list_backups,
)
from openellie.config import Settings
from openellie.memory import Memory

from .test_api import TOKEN, auth


def populated(state):
    """A state folder with real data in it."""
    state.mkdir(mode=0o700, exist_ok=True)
    memory = Memory(state / "memory.sqlite")
    memory.add_exchange(7, "my dentist is Dr. Okafor", "Noted.")
    (state / "config.toml").write_text('search_url = "http://127.0.0.1:8888"\n')
    (state / "persona.md").write_text("You are Ellie.")
    (state / "devices.json").write_text('{"devices": []}')
    (state / "api_token").write_text("t" * 40)
    (state / "workspace").mkdir(mode=0o700)
    (state / "workspace" / "list.txt").write_text("milk")
    (state / "workspace" / "sub").mkdir()
    (state / "workspace" / "sub" / "deep.txt").write_text("deep")
    (state / "workspace" / "escape").symlink_to("/etc/hosts")
    (state / "logs").mkdir()
    (state / "logs" / "brain.log").write_text("log lines")
    return memory


def names(path):
    with tarfile.open(path) as tar:
        return sorted(m.name for m in tar.getmembers())


def test_a_backup_holds_data_but_no_secrets_or_logs(tmp_path):
    state = tmp_path / "state"
    populated(state)
    path = create_backup(state)
    assert names(path) == sorted(
        [
            "manifest.json",
            "memory.sqlite",
            "config.toml",
            "persona.md",
            "devices.json",
            "workspace/list.txt",
            "workspace/sub/deep.txt",
        ]
    )  # no api_token, no logs, no symlink out of the workspace
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE((state / "backups").stat().st_mode) == 0o700


def test_the_database_copy_is_consistent_while_open(tmp_path):
    state = tmp_path / "state"
    memory = populated(state)
    path = create_backup(state)  # memory still holds its connection
    restored = tmp_path / "restored"
    restored.mkdir(mode=0o700)
    (restored / PENDING).write_bytes(path.read_bytes())
    assert apply_pending_restore(restored)["ok"]
    assert "Dr. Okafor" in Memory(restored / "memory.sqlite").history(7, 10, 1000)[0].content
    del memory


def test_only_the_newest_backups_are_kept(tmp_path):
    state = tmp_path / "state"
    populated(state)
    for day in range(5):
        create_backup(state, keep=3, now=1_800_000_000 + day * 86_400)
    kept = list_backups(state)
    assert len(kept) == 3 and kept[-1].name.startswith("ellie-backup-")


def test_a_backup_is_due_once_a_day(tmp_path):
    state = tmp_path / "state"
    populated(state)
    assert due(state)
    path = create_backup(state)
    assert not due(state, now=path.stat().st_mtime + 3600)
    assert due(state, now=path.stat().st_mtime + 86_401)


def test_restore_swaps_data_and_keeps_the_old_copy(tmp_path):
    state = tmp_path / "state"
    populated(state)
    backup = create_backup(state)
    (state / "persona.md").write_text("changed after the backup")
    (state / "workspace" / "list.txt").write_text("eggs")
    (state / PENDING).write_bytes(backup.read_bytes())
    result = apply_pending_restore(state)
    assert result["ok"] and result["files"] == 6
    assert (state / "persona.md").read_text() == "You are Ellie."
    assert (state / "workspace" / "list.txt").read_text() == "milk"
    aside = next(state.glob("before-restore-*"))
    assert (aside / "persona.md").read_text() == "changed after the backup"
    assert not (state / PENDING).exists()
    assert json.loads((state / RESULT).read_text())["ok"]
    assert (state / "api_token").exists()  # never part of a backup, so left alone


def evil_archive(entries):
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as tar:
        manifest = json.dumps({"format": 1, "files": {}}).encode()
        info = tarfile.TarInfo("manifest.json")
        info.size = len(manifest)
        tar.addfile(info, io.BytesIO(manifest))
        for name, kind in entries:
            info = tarfile.TarInfo(name)
            if kind == "symlink":
                info.type = tarfile.SYMTYPE
                info.linkname = "/etc/passwd"
                tar.addfile(info)
            else:
                info.size = 3
                tar.addfile(info, io.BytesIO(b"bad"))
    return out.getvalue()


@pytest.mark.parametrize(
    "entries",
    [
        [("../outside.txt", "file")],
        [("/etc/evil", "file")],
        [("workspace/../../x", "file")],
        [("api_token", "file")],
        [("workspace/link", "symlink")],
        [("launch_agent.plist", "file")],
    ],
)
def test_hostile_archives_are_refused_and_nothing_changes(tmp_path, entries):
    state = tmp_path / "state"
    populated(state)
    (state / PENDING).write_bytes(evil_archive(entries))
    result = apply_pending_restore(state)
    assert result["ok"] is False and "Not an Ellie backup" in result["error"]
    assert (state / "persona.md").read_text() == "You are Ellie."
    assert not (tmp_path / "outside.txt").exists()
    assert list(state.glob("restore-rejected-*.tar.gz"))
    assert not list(state.glob("before-restore-*"))


def test_a_damaged_backup_is_refused(tmp_path):
    state = tmp_path / "state"
    populated(state)
    path = create_backup(state)
    # Change one file inside but keep the old checksum in the manifest.
    rebuilt = io.BytesIO()
    with tarfile.open(path) as src, tarfile.open(fileobj=rebuilt, mode="w:gz") as dst:
        for m in src.getmembers():
            data = src.extractfile(m).read()
            if m.name == "persona.md":
                data = b"tampered"
                m.size = len(data)
            dst.addfile(m, io.BytesIO(data))
    (state / PENDING).write_bytes(rebuilt.getvalue())
    result = apply_pending_restore(state)
    assert result["ok"] is False and "damaged" in result["error"]
    assert (state / "persona.md").read_text() == "You are Ellie."


def test_garbage_is_not_a_backup(tmp_path):
    bad = tmp_path / "x.tar.gz"
    bad.write_bytes(b"not gzip at all")
    with pytest.raises(BackupError):
        check_archive(bad)


def test_nothing_happens_without_a_queued_restore(tmp_path):
    state = tmp_path / "state"
    populated(state)
    assert apply_pending_restore(state) is None


def test_backup_endpoints_are_for_the_mac_only(tmp_path):
    state = tmp_path / "state"
    populated(state)
    app = create_app(Settings(auto_backup=False), TOKEN, None, state_dir=state)
    c = TestClient(base_url="http://127.0.0.1:8787", app=app)
    assert c.post("/v1/backup").status_code == 401
    made = c.post("/v1/backup", headers=auth()).json()
    assert made["path"].endswith(".tar.gz") and made["bytes"] > 0
    listed = c.get("/v1/backups", headers=auth()).json()["backups"]
    assert listed[0]["path"] == made["path"]
