"""Backups of Ellie's data, and restoring one.

A backup is one private .tar.gz in ~/.openellie/backups with:
  memory.sqlite, audit.sqlite, reminders.sqlite   consistent copies (SQLite backup API)
  config.toml, persona.md, telegram_allowlist.json, devices.json
  workspace/                                      the files Ellie can read and write
  manifest.json                                   what is inside, with SHA-256 sums

No secrets: the NVIDIA key and Telegram token stay in the Keychain, and the local API token
is created again on the next start. devices.json holds only hashes of phone tokens.

Restoring happens when the brain starts, before any database is opened: `openellie restore`
puts the archive at ~/.openellie/restore-pending.tar.gz and restarts the brain. The current
data is moved to ~/.openellie/before-restore-<time>/ first, so nothing is lost.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import sqlite3
import stat
import tarfile
import tempfile
import time
from pathlib import Path

from . import __version__

log = logging.getLogger("openellie.backup")

DATABASES = ("memory.sqlite", "audit.sqlite", "reminders.sqlite")
FILES = ("config.toml", "persona.md", "telegram_allowlist.json", "devices.json")
WORKSPACE = "workspace"
MANIFEST = "manifest.json"
PENDING = "restore-pending.tar.gz"
RESULT = "restore-result.json"
PREFIX = "ellie-backup-"
# Restoring refuses archives that would unpack to more than this.
MAX_RESTORE_BYTES = 2_000_000_000
FORMAT = 1


class BackupError(Exception):
    """The message is safe to show."""


def backups_dir(state: Path) -> Path:
    path = state / "backups"
    path.mkdir(mode=0o700, exist_ok=True)
    path.chmod(0o700)
    return path


def list_backups(state: Path) -> list[Path]:
    folder = state / "backups"
    if not folder.is_dir():
        return []
    return sorted(
        (p for p in folder.glob(f"{PREFIX}*.tar.gz") if p.is_file() and not p.is_symlink()),
        key=lambda p: p.name,
    )


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _copy_database(source: Path, target: Path) -> None:
    """A consistent copy, even while the brain is writing to it."""
    src = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
    dst = sqlite3.connect(target)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()


def _regular_files(root: Path):
    """Files under root, skipping symlinks and anything that is not a plain file."""
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        here = Path(dirpath)
        dirnames[:] = [d for d in dirnames if not (here / d).is_symlink()]
        for name in filenames:
            path = here / name
            if path.is_file() and not path.is_symlink():
                yield path


def create_backup(state: Path, keep: int = 7, now: float | None = None) -> Path:
    """Write a new backup and keep only the newest `keep`. Returns its path."""
    now = time.time() if now is None else now
    folder = backups_dir(state)
    name = f"{PREFIX}{time.strftime('%Y%m%d-%H%M%S', time.localtime(now))}.tar.gz"
    target = folder / name
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        staging = Path(tmp)
        entries: dict[str, str] = {}
        for db in DATABASES:
            if (state / db).is_file():
                _copy_database(state / db, staging / db)
                entries[db] = _sha256(staging / db)
        for file in FILES:
            source = state / file
            if source.is_file() and not source.is_symlink():
                shutil.copyfile(source, staging / file)
                entries[file] = _sha256(staging / file)
        workspace = state / WORKSPACE
        if workspace.is_dir() and not workspace.is_symlink():
            for path in _regular_files(workspace):
                rel = path.relative_to(state).as_posix()
                (staging / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, staging / rel)
                entries[rel] = _sha256(staging / rel)
        manifest = {"format": FORMAT, "version": __version__, "created": now, "files": entries}
        (staging / MANIFEST).write_text(json.dumps(manifest, indent=2))
        partial = folder / f".{name}.partial"
        fd = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "wb") as raw, tarfile.open(fileobj=raw, mode="w:gz") as tar:
            for rel in [MANIFEST, *entries]:
                tar.add(staging / rel, arcname=rel, recursive=False)
        os.replace(partial, target)
    for old in list_backups(state)[: max(0, len(list_backups(state)) - keep)]:
        old.unlink()
    return target


def due(state: Path, every_s: float = 86_400, now: float | None = None) -> bool:
    """True if there is no backup yet, or the newest is older than `every_s`."""
    now = time.time() if now is None else now
    latest = list_backups(state)
    return not latest or now - latest[-1].stat().st_mtime >= every_s


# ----- restore -----


def _allowed(name: str) -> bool:
    if name in (MANIFEST, *DATABASES, *FILES):
        return True
    parts = name.split("/")
    return parts[0] == WORKSPACE and len(parts) > 1 and all(p not in ("", ".", "..") for p in parts)


def check_archive(path: Path) -> dict:
    """Validate a backup without unpacking it. Returns its manifest."""
    try:
        with tarfile.open(path, mode="r:gz") as tar:
            members = tar.getmembers()
            total = 0
            for m in members:
                if not (m.isfile() or m.isdir()) or not _allowed(m.name.rstrip("/")):
                    raise BackupError(f"Not an Ellie backup: unexpected entry {m.name[:80]!r}.")
                total += m.size
            if total > MAX_RESTORE_BYTES:
                raise BackupError("That backup is too large to restore.")
            manifest_file = tar.extractfile(MANIFEST)
            if manifest_file is None:
                raise BackupError("Not an Ellie backup: no manifest.")
            manifest = json.loads(manifest_file.read(1_000_000))
    except (tarfile.TarError, OSError, KeyError, ValueError) as exc:
        raise BackupError(f"Not a readable Ellie backup ({type(exc).__name__}).") from None
    if manifest.get("format") != FORMAT or not isinstance(manifest.get("files"), dict):
        raise BackupError("That backup was made by an incompatible version.")
    return manifest


def apply_pending_restore(state: Path, now: float | None = None) -> dict | None:
    """Run at start-up. If a restore is queued, apply it. Writes and returns the result."""
    pending = state / PENDING
    if not pending.exists():
        return None
    now = time.time() if now is None else now
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now))
    result: dict = {"ok": False, "error": "The restore stopped unexpectedly."}
    try:
        if pending.is_symlink() or not stat.S_ISREG(pending.lstat().st_mode):
            raise BackupError("The queued restore is not a plain file.")
        manifest = check_archive(pending)
        with tempfile.TemporaryDirectory(dir=state) as tmp:
            unpacked = Path(tmp)
            with tarfile.open(pending, mode="r:gz") as tar:
                # The "data" filter refuses absolute paths, "..", links and device files.
                tar.extractall(unpacked, filter="data")
            for rel, digest in manifest["files"].items():
                if not _allowed(rel) or _sha256(unpacked / rel) != digest:
                    raise BackupError(f"The backup is damaged ({rel[:80]} does not match).")
            aside = state / f"before-restore-{stamp}"
            aside.mkdir(mode=0o700)
            for name in (*DATABASES, *FILES, WORKSPACE):
                for suffix in ("", "-wal", "-shm") if name in DATABASES else ("",):
                    current = state / f"{name}{suffix}"
                    if current.exists() or current.is_symlink():
                        current.rename(aside / current.name)
            for name in (*DATABASES, *FILES, WORKSPACE):
                if (unpacked / name).exists():
                    (unpacked / name).rename(state / name)
            for path in [state / n for n in (*DATABASES, *FILES)]:
                if path.exists():
                    path.chmod(0o600)
            if (state / WORKSPACE).is_dir():
                (state / WORKSPACE).chmod(0o700)
        result = {
            "ok": True,
            "restored": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(manifest["created"])),
            "files": len(manifest["files"]),
            "previous_data": str(aside),
        }
        log.warning("restored backup from %s; previous data kept in %s", result["restored"], aside)
    except BackupError as exc:
        result = {"ok": False, "error": str(exc)}
        log.error("restore refused: %s", exc)
    except OSError as exc:
        result = {
            "ok": False,
            "error": f"The restore failed ({type(exc).__name__}). Your data is in before-restore-{stamp} if it was moved.",
        }
        log.error("restore failed: %s", type(exc).__name__)
    finally:
        if pending.exists() and not pending.is_symlink():
            if result.get("ok"):
                pending.unlink()  # applied; your own copy of the backup is untouched
            else:
                rejected = state / f"restore-rejected-{stamp}.tar.gz"
                pending.rename(rejected)
                rejected.chmod(0o600)
        elif pending.is_symlink():
            pending.unlink()
    fd = os.open(state / RESULT, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump({**result, "at": now}, f)
    return result
