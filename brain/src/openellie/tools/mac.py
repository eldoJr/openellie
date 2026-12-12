"""Mac control: apps, files, windows and system settings on Eldo's own Mac.

There is no shell tool. Every action is a fixed program call or a fixed AppleScript
written here; the model only supplies values (an app name, a path, a number). Values are
passed to AppleScript as arguments (`on run argv`), never pasted into the script text.

Files: only inside the folders in `mac_folders` (default Desktop, Documents, Downloads).
Paths are checked before the user is asked and again before anything runs: no "..", no
hidden files or folders, no links anywhere on the way, nothing outside those folders.
Deleting means moving to the Trash through Finder, so "Put Back" works.

Approvals: reading never asks, but what is read counts as outside content (file and
window names can come from the internet). Every file change, quitting an app, locking
the screen and sleeping the display always ask. Opening apps, arranging windows and
changing volume or appearance ask after outside content was read.

Some actions need macOS permissions that only the owner can grant (Automation,
Accessibility, Files and Folders). When one is missing, the tool says which one.
"""

from __future__ import annotations

import asyncio
import difflib
import os
import re
import shutil
import sys
import time
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from ..attachments import TEXT_EXTENSIONS
from .base import Confirm, Permission, Tool, ToolContext, ToolError, ToolResult

DEFAULT_FOLDERS = ("Desktop", "Documents", "Downloads")
APP_DIRS = (
    "/Applications",
    "/Applications/Utilities",
    "/System/Applications",
    "/System/Applications/Utilities",
)
# Quitting these would cut Ellie off from you or break the desktop.
PROTECTED_APPS = frozenset({"tailscale", "finder", "dock", "loginwindow", "systemuiserver"})
SERVICE_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"
RUN_TIMEOUT_S = 20
MAX_LISTED = 200
MAX_FOUND = 50
MAX_SCANNED = 20_000
MAX_SEARCH_DEPTH = 6
MAX_READ_BYTES = 2_000_000
MAX_COPY_BYTES = 1_000_000_000
MAX_COPY_FILES = 10_000
MAX_PATH_CHARS = 500
LAYOUTS = ("left", "right", "full", "center")
MENU_BAR = 25  # points kept free at the top of the screen


@dataclass(frozen=True)
class Completed:
    code: int
    out: str
    err: str


Runner = Callable[[list[str], float, str | None], Awaitable[Completed]]


async def run_program(argv: list[str], timeout: float, stdin: str | None = None) -> Completed:
    """Run a fixed program with an empty environment (no keys or tokens)."""
    proc = await asyncio.create_subprocess_exec(
        *argv,
        stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env={"PATH": SERVICE_PATH, "HOME": str(Path.home()), "LANG": "en_US.UTF-8"},
    )
    try:
        out, err = await asyncio.wait_for(
            proc.communicate(stdin.encode() if stdin is not None else None), timeout
        )
    except TimeoutError:
        proc.kill()
        await proc.wait()
        return Completed(-1, "", "timeout")
    return Completed(
        proc.returncode or 0, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")
    )


def applescript(*lines: str) -> list[str]:
    """osascript arguments for a script that reads its values from argv."""
    argv = ["/usr/bin/osascript"]
    for line in ("on run argv", *lines, "end run"):
        argv += ["-e", line]
    return argv


def permission_problem(result: Completed) -> str | None:
    """A plain explanation when macOS refused for lack of a permission."""
    err = result.err
    if result.err == "timeout":
        return (
            "macOS did not answer in time. It may be showing a permission prompt on the Mac: "
            "click Allow, then ask me again."
        )
    if "-1743" in err or "Not authorized to send Apple events" in err:
        return (
            "macOS has not allowed Ellie to control that app. On the Mac: System Settings > "
            "Privacy & Security > Automation, allow Ellie's Python for that app, then try again."
        )
    if "-1719" in err or "-25211" in err or "assistive access" in err.lower():
        return (
            "macOS has not given Ellie Accessibility access, which window and keyboard actions "
            "need. On the Mac: System Settings > Privacy & Security > Accessibility, add and "
            "enable Ellie's Python, then try again."
        )
    return None


class MacControl:
    """The allowed folders, the installed apps, and a way to run fixed programs."""

    def __init__(
        self,
        folders: Iterable[str] = DEFAULT_FOLDERS,
        *,
        home: Path | None = None,
        app_dirs: Iterable[str] = APP_DIRS,
        runner: Runner = run_program,
    ):
        self.home = (home or Path.home()).resolve()
        self.roots = [self.home / f for f in folders]
        self.app_dirs = [Path(d) for d in app_dirs] + [self.home / "Applications"]
        self._runner = runner

    async def run(self, argv: list[str], timeout: float = RUN_TIMEOUT_S) -> Completed:
        return await self._runner(argv, timeout, None)

    async def run_ok(self, argv: list[str], what: str) -> str:
        result = await self.run(argv)
        if result.code != 0:
            problem = permission_problem(result)
            raise ToolError(problem or f"Could not {what} ({first_line(result.err)}).")
        return result.out.strip()

    # ----- paths -----

    def show(self, path: Path) -> str:
        try:
            return "~/" + path.relative_to(self.home).as_posix()
        except ValueError:
            return path.as_posix()

    def resolve(self, raw: object, *, must_exist: bool = True) -> Path:
        """A model-supplied path as a safe absolute path inside an allowed folder."""
        text = raw.strip() if isinstance(raw, str) else ""
        if not text or len(text) > MAX_PATH_CHARS:
            raise ToolError("Give a path such as ~/Documents/report.pdf.")
        if any(not ch.isprintable() for ch in text):
            raise ToolError("That path has invisible or control characters.")
        if text.startswith("~/") or text == "~":
            path = self.home / text[2:]
        elif text.startswith("/"):
            path = Path(text)
        else:
            path = self.home / text
        parts = PurePosixPath(path).parts
        if any(p in (".", "..") for p in parts):
            raise ToolError('Paths may not contain "." or "..".')
        root = next((r for r in self.roots if path == r or path.is_relative_to(r)), None)
        if root is None:
            raise ToolError(f"I can only work in {self.allowed()}.")
        rest = path.relative_to(root).parts
        if any(p.startswith(".") for p in rest):
            raise ToolError("Hidden files and folders are off limits.")
        current = root
        if current.is_symlink() or not current.is_dir():
            raise ToolError(f"{self.show(root)} is not available.")
        for index, part in enumerate(rest):
            current = current / part
            if current.is_symlink():
                raise ToolError("Links are not followed, for safety.")
            if not os.path.lexists(current):
                last = index == len(rest) - 1
                if must_exist or not last:
                    raise ToolError(f"{self.show(current)} does not exist.")
        return current

    def allowed(self) -> str:
        names = [self.show(r) for r in self.roots]
        return ", ".join(names[:-1]) + (" and " if len(names) > 1 else "") + names[-1]

    def is_root(self, path: Path) -> bool:
        return path in self.roots

    # ----- apps -----

    def installed_apps(self) -> dict[str, Path]:
        apps: dict[str, Path] = {}
        for folder in self.app_dirs:
            try:
                entries = list(folder.iterdir())
            except OSError:
                continue
            for entry in entries:
                if entry.suffix == ".app" and not entry.name.startswith("."):
                    apps.setdefault(entry.stem.lower(), entry)
        return apps

    def find_app(self, raw: object) -> Path:
        name = raw.strip() if isinstance(raw, str) else ""
        name = name.removesuffix(".app").strip()
        if not name or len(name) > 100 or any(not ch.isprintable() for ch in name):
            raise ToolError("Give the app's name, such as Safari or Calculator.")
        apps = self.installed_apps()
        found = apps.get(name.lower())
        if found is None:
            close = difflib.get_close_matches(name.lower(), apps, n=3, cutoff=0.6)
            hint = f" Did you mean {', '.join(apps[c].stem for c in close)}?" if close else ""
            raise ToolError(f"No app called {name!r} is installed.{hint}")
        return found


def first_line(text: str) -> str:
    line = text.strip().splitlines()[-1] if text.strip() else "no details"
    return line[:160]


def size_text(n: int) -> str:
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1000 or unit == "GB":
            return f"{n} {unit}" if unit == "bytes" else f"{n:.1f} {unit}"
        n /= 1000
    return str(n)


# ----- the tools -----


def make_mac_tools(mac: MacControl) -> list[Tool]:
    def checked(*keys: str, exist: tuple[bool, ...] | None = None):
        exist = exist or tuple(True for _ in keys)

        def check(args: dict[str, Any]) -> None:
            for key, must in zip(keys, exist, strict=True):
                mac.resolve(args.get(key), must_exist=must)

        return check

    # --- apps ---

    async def list_apps(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        if args.get("running"):
            out = await mac.run_ok(
                applescript(
                    'tell application "System Events" to get name of '
                    "(every application process whose background only is false)"
                ),
                "list the running apps",
            )
            names = sorted({n.strip() for n in out.split(",") if n.strip()}, key=str.lower)
            text = "Running apps: " + ", ".join(names) if names else "No apps are running."
        else:
            names = sorted((p.stem for p in mac.installed_apps().values()), key=str.lower)
            text = f"Installed apps ({len(names)}): " + ", ".join(names)
        return ToolResult(text, untrusted=True, audit={"apps": len(names)})

    async def open_app(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        app = mac.find_app(args["name"])
        await mac.run_ok(["/usr/bin/open", str(app)], f"open {app.stem}")
        return ToolResult(f"Opened {app.stem}.", audit={"app": app.stem[:40]})

    def check_quit(args: dict[str, Any]) -> None:
        app = mac.find_app(args.get("name"))
        if app.stem.lower() in PROTECTED_APPS:
            raise ToolError(f"I will not quit {app.stem}: it would break the Mac or cut me off.")

    async def quit_app(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        check_quit(args)
        app = mac.find_app(args["name"])
        out = await mac.run_ok(
            applescript(
                "if application (item 1 of argv) is running then",
                "tell application (item 1 of argv) to quit",
                'return "quit"',
                "end if",
                'return "not running"',
            )
            + [app.stem],
            f"quit {app.stem}",
        )
        text = (
            f"{app.stem} was not running." if "not running" in out else f"Asked {app.stem} to quit."
        )
        return ToolResult(text, audit={"app": app.stem[:40]})

    # --- files ---

    async def list_folder(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        folder = mac.resolve(args.get("path") or "~/" + mac.roots[0].name)
        if not folder.is_dir():
            raise ToolError(f"{mac.show(folder)} is not a folder.")
        try:
            entries = [e for e in os.scandir(folder) if not e.name.startswith(".")]
        except PermissionError:
            raise ToolError(folder_permission(mac, folder)) from None
        entries.sort(key=lambda e: (not e.is_dir(follow_symlinks=False), e.name.lower()))
        lines = []
        for entry in entries[:MAX_LISTED]:
            info = entry.stat(follow_symlinks=False)
            stamp = time.strftime("%Y-%m-%d", time.localtime(info.st_mtime))
            if entry.is_symlink():
                lines.append(f"- {entry.name} (link, not followed)")
            elif entry.is_dir(follow_symlinks=False):
                lines.append(f"- {entry.name}/ (folder, {stamp})")
            else:
                lines.append(f"- {entry.name} ({size_text(info.st_size)}, {stamp})")
        more = f"\n…and {len(entries) - MAX_LISTED} more." if len(entries) > MAX_LISTED else ""
        body = "\n".join(lines) or "(empty)"
        return ToolResult(
            f"{mac.show(folder)}:\n{body}{more}", untrusted=True, audit={"entries": len(entries)}
        )

    async def find_files(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        query = " ".join(str(args["query"]).lower().split())
        starts = [mac.resolve(args["path"])] if args.get("path") else list(mac.roots)
        found: list[str] = []
        scanned = 0

        def walk(top: Path) -> None:
            nonlocal scanned
            base_depth = len(top.parts)
            for dirpath, dirnames, filenames in os.walk(top, followlinks=False):
                here = Path(dirpath)
                dirnames[:] = [
                    d
                    for d in dirnames
                    if not d.startswith(".")
                    and not (here / d).is_symlink()
                    and len(here.parts) - base_depth < MAX_SEARCH_DEPTH
                ]
                for name in [*dirnames, *filenames]:
                    scanned += 1
                    if query in name.lower() and not name.startswith("."):
                        found.append(mac.show(here / name) + ("/" if name in dirnames else ""))
                    if len(found) >= MAX_FOUND or scanned >= MAX_SCANNED:
                        return

        for top in starts:
            if top.is_dir():
                await asyncio.to_thread(walk, top)
        if not found:
            text = f"Nothing named like {query!r} in {', '.join(mac.show(s) for s in starts)}."
        else:
            text = f"Found {len(found)}:\n" + "\n".join(f"- {f}" for f in found)
            if len(found) >= MAX_FOUND or scanned >= MAX_SCANNED:
                text += "\n(Stopped early; narrow the search for more.)"
        return ToolResult(text, untrusted=True, audit={"results": len(found)})

    async def read_file(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        path = mac.resolve(args["path"])
        if not path.is_file():
            raise ToolError(f"{mac.show(path)} is not a file.")
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
            with os.fdopen(fd, "rb") as fh:
                data = fh.read(MAX_READ_BYTES + 1)
        except PermissionError:
            raise ToolError(folder_permission(mac, path)) from None
        if len(data) > MAX_READ_BYTES:
            raise ToolError("That file is too large to read (limit 2 MB).")
        if path.suffix.lower() == ".pdf" or data[:1024].lstrip().startswith(b"%PDF-"):
            from ..pdf import PdfError, extract_text

            try:
                pdf = await extract_text(data, ctx.settings.max_tool_result_chars)
            except PdfError as exc:
                raise ToolError(str(exc)) from None
            text = "\n".join(filter(None, [pdf.text, pdf.note()]))
        elif path.suffix.lower() in TEXT_EXTENSIONS and b"\x00" not in data:
            text = data.decode("utf-8", errors="replace")
        else:
            raise ToolError("I can read text files and PDFs, not this kind of file.")
        return ToolResult(f"{mac.show(path)}:\n{text}", untrusted=True, audit={"bytes": len(data)})

    def destination(args: dict[str, Any]) -> tuple[Path, Path]:
        source = mac.resolve(args.get("source"))
        target = mac.resolve(args.get("destination"), must_exist=False)
        if target.is_dir():
            target = target / source.name
        if mac.is_root(source):
            raise ToolError(f"I will not move or copy {mac.show(source)} itself.")
        if os.path.lexists(target):
            raise ToolError(f"{mac.show(target)} already exists. Nothing is overwritten.")
        if source.is_dir() and target.is_relative_to(source):
            raise ToolError("A folder cannot go inside itself.")
        if not target.parent.is_dir():
            raise ToolError(f"{mac.show(target.parent)} is not a folder.")
        return source, target

    async def create_folder(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        path = mac.resolve(args["path"], must_exist=False)
        if os.path.lexists(path):
            raise ToolError(f"{mac.show(path)} already exists.")
        path.mkdir()
        return ToolResult(f"Created {mac.show(path)}/.", audit={})

    async def move(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        source, target = destination(args)
        await asyncio.to_thread(shutil.move, source, target)
        return ToolResult(f"Moved {mac.show(source)} to {mac.show(target)}.", audit={})

    def copy_size(source: Path) -> tuple[int, int]:
        if source.is_file():
            return source.stat().st_size, 1
        total = files = 0
        for dirpath, _dirs, names in os.walk(source, followlinks=False):
            for name in names:
                p = Path(dirpath) / name
                if not p.is_symlink():
                    total += p.stat().st_size
                files += 1
        return total, files

    async def copy(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        source, target = destination(args)
        total, files = await asyncio.to_thread(copy_size, source)
        if total > MAX_COPY_BYTES or files > MAX_COPY_FILES:
            raise ToolError("That is too much to copy at once (limit 1 GB or 10,000 files).")
        if source.is_dir():
            await asyncio.to_thread(shutil.copytree, source, target, symlinks=True)
        else:
            await asyncio.to_thread(shutil.copy2, source, target, follow_symlinks=False)
        return ToolResult(
            f"Copied {mac.show(source)} to {mac.show(target)} ({size_text(total)}).",
            audit={"bytes": total},
        )

    def check_trash(args: dict[str, Any]) -> None:
        if mac.is_root(mac.resolve(args.get("path"))):
            raise ToolError("I will not move one of the main folders to the Trash.")

    async def trash(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        check_trash(args)
        path = mac.resolve(args["path"])
        await mac.run_ok(
            applescript(
                'tell application "Finder" to delete (POSIX file (item 1 of argv) as alias)'
            )
            + [str(path)],
            "move it to the Trash",
        )
        return ToolResult(
            f"Moved {mac.show(path)} to the Trash. It can be put back from there.",
            audit={},
        )

    # --- windows ---

    async def list_windows(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        out = await mac.run_ok(
            applescript(
                'set out to ""',
                'tell application "System Events"',
                "repeat with p in (every application process whose visible is true)",
                "try",
                "repeat with w in (windows of p)",
                "set out to out & (name of p) & tab & (name of w) & linefeed",
                "end repeat",
                "end try",
                "end repeat",
                "end tell",
                "return out",
            ),
            "list the windows",
        )
        rows = [line.split("\t", 1) for line in out.splitlines() if "\t" in line]
        text = "\n".join(f"- {app}: {title or '(untitled)'}" for app, title in rows[:MAX_LISTED])
        return ToolResult(
            text or "No windows are open.", untrusted=True, audit={"windows": len(rows)}
        )

    async def arrange_window(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        app = mac.find_app(args["app"])
        bounds = await mac.run_ok(
            applescript('tell application "Finder" to get bounds of window of desktop'),
            "read the screen size",
        )
        try:
            _x0, _y0, width, height = (int(v) for v in bounds.replace(" ", "").split(","))
        except ValueError:
            raise ToolError("Could not read the screen size.") from None
        top, usable = MENU_BAR, height - MENU_BAR
        layout = args["layout"]
        frame = {
            "left": (0, top, width // 2, usable),
            "right": (width // 2, top, width - width // 2, usable),
            "full": (0, top, width, usable),
            "center": (width // 6, top + usable // 8, width * 2 // 3, usable * 3 // 4),
        }[layout]
        await mac.run_ok(["/usr/bin/open", str(app)], f"open {app.stem}")
        await mac.run_ok(
            applescript(
                'tell application "System Events" to tell application process (item 1 of argv)',
                "set frontmost to true",
                "set position of window 1 to {(item 2 of argv) as integer, (item 3 of argv) as integer}",
                "set size of window 1 to {(item 4 of argv) as integer, (item 5 of argv) as integer}",
                "end tell",
            )
            + [app.stem, *(str(v) for v in frame)],
            f"arrange {app.stem}",
        )
        return ToolResult(f"Arranged {app.stem}: {layout}.", audit={"app": app.stem[:40]})

    # --- system ---

    async def status(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        lines = []
        batt = await mac.run(["/usr/bin/pmset", "-g", "batt"])
        match = re.search(r"(\d+)%;\s*([^;]+);", batt.out)
        if match:
            lines.append(f"Battery: {match.group(1)}%, {match.group(2).strip()}")
        elif "AC Power" in batt.out:
            lines.append("Power: on mains, no battery")
        disk = shutil.disk_usage(mac.home)
        lines.append(f"Disk: {size_text(disk.free)} free of {size_text(disk.total)}")
        volume = await mac.run(
            applescript(
                'return (output volume of (get volume settings) as text) & "," & (output muted of (get volume settings) as text)'
            )
        )
        if volume.code == 0 and "," in volume.out:
            level, muted = volume.out.strip().split(",", 1)
            lines.append(f"Volume: {level}%" + (", muted" if muted.strip() == "true" else ""))
        dark = await mac.run(["/usr/bin/defaults", "read", "-g", "AppleInterfaceStyle"])
        lines.append("Appearance: " + ("dark" if "Dark" in dark.out else "light"))
        return ToolResult("\n".join(lines), audit={})

    async def set_volume(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        done = []
        if "level" in args:
            await mac.run_ok(
                applescript("set volume output volume ((item 1 of argv) as integer)")
                + [str(args["level"])],
                "set the volume",
            )
            done.append(f"volume {args['level']}%")
        if "muted" in args:
            await mac.run_ok(
                applescript('set volume output muted ((item 1 of argv) is "true")')
                + [str(bool(args["muted"])).lower()],
                "change mute",
            )
            done.append("muted" if args["muted"] else "unmuted")
        if not done:
            raise ToolError("Say a volume level, or whether to mute.")
        return ToolResult("Set " + " and ".join(done) + ".", audit={})

    async def set_dark_mode(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        on = bool(args["dark"])
        await mac.run_ok(
            applescript(
                'tell application "System Events" to tell appearance preferences '
                'to set dark mode to ((item 1 of argv) is "true")'
            )
            + [str(on).lower()],
            "change the appearance",
        )
        return ToolResult(f"Appearance set to {'dark' if on else 'light'}.", audit={})

    async def lock_screen(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        await mac.run_ok(
            applescript(
                'tell application "System Events" to keystroke "q" using {control down, command down}'
            ),
            "lock the screen",
        )
        return ToolResult("Locked the screen. I keep running in the background.", audit={})

    async def sleep_display(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        await mac.run_ok(["/usr/bin/pmset", "displaysleepnow"], "sleep the display")
        return ToolResult("The display is asleep. I keep running.", audit={})

    def p(raw: object, *, exist: bool = True) -> str:
        try:
            return mac.show(mac.resolve(raw, must_exist=exist))
        except ToolError:
            return str(raw)

    def move_text(verb: str):
        def describe(a: dict[str, Any]) -> str:
            try:
                source, target = destination(a)
                return f"{verb} {mac.show(source)} to {mac.show(target)}"
            except ToolError:
                return f"{verb} {a.get('source')} to {a.get('destination')}"

        return describe

    path_prop = {"type": "string", "minLength": 1, "maxLength": MAX_PATH_CHARS}
    app_prop = {"type": "string", "minLength": 1, "maxLength": 100}
    where = mac.allowed()
    return [
        Tool(
            name="mac_list_apps",
            description="List the apps installed on the Mac, or with running=true the apps open now.",
            parameters={"type": "object", "properties": {"running": {"type": "boolean"}}},
            permission=Permission.READ,
            confirm=Confirm.NEVER,
            handler=list_apps,
            describe=lambda a: "List apps",
        ),
        Tool(
            name="mac_open_app",
            description="Open an installed Mac app by name (e.g. Safari, Notes), or bring it to the front.",
            parameters={"type": "object", "properties": {"name": app_prop}, "required": ["name"]},
            permission=Permission.WRITE,
            confirm=Confirm.WHEN_TAINTED,
            handler=open_app,
            describe=lambda a: f"Open the app {a.get('name', '')}",
            check=lambda a: mac.find_app(a.get("name")) and None,
        ),
        Tool(
            name="mac_quit_app",
            description="Quit a Mac app by name. The app may ask to save unsaved work.",
            parameters={"type": "object", "properties": {"name": app_prop}, "required": ["name"]},
            permission=Permission.WRITE,
            confirm=Confirm.ALWAYS,
            handler=quit_app,
            describe=lambda a: f"Quit the app {a.get('name', '')}",
            check=check_quit,
        ),
        Tool(
            name="mac_list_folder",
            description=f"List a folder on the Mac. Allowed: {where}. Paths look like ~/Documents/Taxes.",
            parameters={"type": "object", "properties": {"path": path_prop}},
            permission=Permission.READ,
            confirm=Confirm.NEVER,
            handler=list_folder,
            describe=lambda a: f"List {a.get('path', '')}",
        ),
        Tool(
            name="mac_find_files",
            description=f"Find files and folders by name in {where}, or inside one folder (path).",
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "minLength": 2, "maxLength": 100},
                    "path": path_prop,
                },
                "required": ["query"],
            },
            permission=Permission.READ,
            confirm=Confirm.NEVER,
            handler=find_files,
            describe=lambda a: f"Find files named like {a.get('query', '')}",
        ),
        Tool(
            name="mac_read_file",
            description="Read a text file or PDF on the Mac (up to 2 MB).",
            parameters={"type": "object", "properties": {"path": path_prop}, "required": ["path"]},
            permission=Permission.READ,
            confirm=Confirm.NEVER,
            handler=read_file,
            describe=lambda a: f"Read {a.get('path', '')}",
        ),
        Tool(
            name="mac_create_folder",
            description="Create a new folder on the Mac.",
            parameters={"type": "object", "properties": {"path": path_prop}, "required": ["path"]},
            permission=Permission.WRITE,
            confirm=Confirm.ALWAYS,
            handler=create_folder,
            describe=lambda a: f"Create the folder {p(a.get('path'), exist=False)}",
            check=checked("path", exist=(False,)),
        ),
        Tool(
            name="mac_move",
            description=(
                "Move or rename a file or folder on the Mac. If destination is an existing "
                "folder, the item goes inside it. Never overwrites."
            ),
            parameters={
                "type": "object",
                "properties": {"source": path_prop, "destination": path_prop},
                "required": ["source", "destination"],
            },
            permission=Permission.WRITE,
            confirm=Confirm.ALWAYS,
            handler=move,
            describe=move_text("Move"),
            check=lambda a: destination(a) and None,
        ),
        Tool(
            name="mac_copy",
            description="Copy a file or folder on the Mac. Never overwrites.",
            parameters={
                "type": "object",
                "properties": {"source": path_prop, "destination": path_prop},
                "required": ["source", "destination"],
            },
            permission=Permission.WRITE,
            confirm=Confirm.ALWAYS,
            handler=copy,
            describe=move_text("Copy"),
            check=lambda a: destination(a) and None,
            timeout_s=120,
        ),
        Tool(
            name="mac_trash",
            description="Move a file or folder on the Mac to the Trash (it can be put back).",
            parameters={"type": "object", "properties": {"path": path_prop}, "required": ["path"]},
            permission=Permission.WRITE,
            confirm=Confirm.ALWAYS,
            handler=trash,
            describe=lambda a: f"Move {p(a.get('path'))} to the Trash",
            check=check_trash,
        ),
        Tool(
            name="mac_list_windows",
            description="List the open windows on the Mac, by app.",
            parameters={"type": "object", "properties": {}},
            permission=Permission.READ,
            confirm=Confirm.NEVER,
            handler=list_windows,
            describe=lambda a: "List windows",
        ),
        Tool(
            name="mac_arrange_window",
            description="Bring an app to the front and place its front window: left or right half, full or center.",
            parameters={
                "type": "object",
                "properties": {
                    "app": app_prop,
                    "layout": {"type": "string", "enum": list(LAYOUTS)},
                },
                "required": ["app", "layout"],
            },
            permission=Permission.WRITE,
            confirm=Confirm.WHEN_TAINTED,
            handler=arrange_window,
            describe=lambda a: f"Place {a.get('app', '')}'s window: {a.get('layout', '')}",
            check=lambda a: mac.find_app(a.get("app")) and None,
        ),
        Tool(
            name="mac_status",
            description="The Mac's battery, free disk space, volume and light or dark appearance.",
            parameters={"type": "object", "properties": {}},
            permission=Permission.READ,
            confirm=Confirm.NEVER,
            handler=status,
            describe=lambda a: "Read the Mac's status",
        ),
        Tool(
            name="mac_set_volume",
            description="Set the Mac's output volume (0-100) and/or mute it.",
            parameters={
                "type": "object",
                "properties": {
                    "level": {"type": "integer", "minimum": 0, "maximum": 100},
                    "muted": {"type": "boolean"},
                },
            },
            permission=Permission.WRITE,
            confirm=Confirm.WHEN_TAINTED,
            handler=set_volume,
            describe=describe_volume,
        ),
        Tool(
            name="mac_set_dark_mode",
            description="Switch the Mac between dark and light appearance.",
            parameters={
                "type": "object",
                "properties": {"dark": {"type": "boolean"}},
                "required": ["dark"],
            },
            permission=Permission.WRITE,
            confirm=Confirm.WHEN_TAINTED,
            handler=set_dark_mode,
            describe=lambda a: (
                f"Switch the Mac to {'dark' if a.get('dark') else 'light'} appearance"
            ),
        ),
        Tool(
            name="mac_lock_screen",
            description="Lock the Mac's screen. Ellie keeps running.",
            parameters={"type": "object", "properties": {}},
            permission=Permission.WRITE,
            confirm=Confirm.ALWAYS,
            handler=lock_screen,
            describe=lambda a: "Lock the Mac's screen",
        ),
        Tool(
            name="mac_sleep_display",
            description="Turn the Mac's display off now. Ellie keeps running.",
            parameters={"type": "object", "properties": {}},
            permission=Permission.WRITE,
            confirm=Confirm.ALWAYS,
            handler=sleep_display,
            describe=lambda a: "Turn the Mac's display off",
        ),
    ]


def describe_volume(args: dict[str, Any]) -> str:
    parts = []
    if "level" in args:
        parts.append(f"set the volume to {args['level']}%")
    if "muted" in args:
        parts.append("mute the sound" if args["muted"] else "unmute the sound")
    return (" and ".join(parts) or "change the volume").capitalize()


def folder_permission(mac: MacControl, path: Path) -> str:
    return (
        f"macOS has not let Ellie into {mac.show(path)}. On the Mac: System Settings > Privacy & "
        "Security > Files and Folders (or Full Disk Access), allow Ellie's Python, then try again."
    )


def available() -> bool:
    return sys.platform == "darwin"
