"""Run small Python programs in a locked-down macOS sandbox.

How it works: the program runs in a fresh scratch folder, in a separate process, under a
macOS Seatbelt profile (`sandbox-exec`) that starts from "deny everything" and allows only
what the Python interpreter needs to start. The kernel then refuses:

- all network access, including DNS
- reading anything except the interpreter and system libraries (so not your home folder,
  the Keychain, ~/.openellie, or this service's files)
- writing anywhere except the scratch folder
- starting other programs, forking, and signalling other processes

Plus limits the kernel enforces on the process: wall-clock time, CPU time, file size,
open files. Memory is watched from outside (macOS does not enforce address-space limits)
and output is capped.

Honest limits: Seatbelt is a process sandbox, not a virtual machine. Apple marks the
`sandbox-exec` command deprecated, though it still works and Apple's own tools rely on the
same mechanism. A kernel bug could defeat it. That is why running code always asks the user
first by default, and why `selftest()` runs at start-up and the tool stays off if it fails.
"""

from __future__ import annotations

import asyncio
import contextlib
import ctypes
import ctypes.util
import logging
import os
import shutil
import signal
import stat
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger("openellie.sandbox")

SANDBOX_EXEC = "/usr/bin/sandbox-exec"
HARD_OUTPUT_CAP = 2_000_000  # stop the program if it prints more than this in total
MAX_FILE_BYTES = 5_000_000  # largest file the program may create in its scratch folder
MAX_OPEN_FILES = 64
WATCH_INTERVAL_S = 0.02  # memory is polled this often (a cheap system call, not a process)
PROC_PIDTASKINFO = 4
# System settings Python reads while starting. Found by running Python under a deny-all
# profile and reading the kernel's sandbox log. Everything else (host name, hardware model,
# kernel and boot IDs) stays hidden, so a program cannot fingerprint the Mac.
SYSCTLS = (
    "hw.ephemeral_storage",
    "hw.memsize",
    "hw.ncpu",
    "hw.pagesize_compat",
    "kern.bootargs",
    "kern.iossupportversion",
    "kern.osproductversion",
    "kern.osvariant_status",
    "security.mac.lockdown_mode_state",
)
# Paths whose existence and size Python checks while starting (beyond the folders it may
# read, and the parents of those). Other paths cannot even be checked for existence.
EXTRA_METADATA = (
    "/System/Cryptexes/OS",
    "/System/Volumes/Data",
    "/etc",
    "/var",
    "/private/etc/localtime",
    "/private/var/db/timezone/zoneinfo",
    "/usr/share/locale/en_US.UTF-8/LC_CTYPE",
)
# Check the scratch folder's size on every memory poll (20 ms). This is a soft limit: a
# fast writer can still get some tens of MB past it within one 20 ms gap (17 to 31 MB were
# measured), then it is stopped and its folder deleted. macOS has no per-folder quota to
# enforce it in the kernel. A walk of a normal
# scratch folder takes about 0.03 ms, and 15 ms at the 5000-entry limit, in a thread.
DISK_CHECK_EVERY = 1


class SandboxError(Exception):
    """The sandbox cannot run. The message is safe to show."""


@dataclass(frozen=True)
class RunResult:
    stdout: str
    stderr: str
    exit_code: int | None  # None if the program was killed
    killed: str | None  # "timeout", "memory", "output" or "disk", else None
    seconds: float
    truncated: bool


def _quote(path: Path | str) -> str:
    """A path as a quoted string for a Seatbelt profile. Refuses anything that could break out."""
    text = str(path)
    if any(ch in text for ch in '"\\\n\r\x00'):
        raise SandboxError("unsafe character in a sandbox path")
    return f'"{text}"'


def _clean_output(data: bytes, limit: int) -> tuple[str, bool]:
    text = data[:limit].decode("utf-8", errors="replace")
    # Keep newlines and tabs, drop other control characters (terminal tricks, hidden text).
    text = "".join(ch for ch in text if ch.isprintable() or ch in "\n\t")
    return text, len(data) > limit


class _TaskInfo(ctypes.Structure):
    """macOS `struct proc_taskinfo` (from <sys/proc_info.h>), as returned by proc_pidinfo."""

    _fields_ = [
        (name, ctypes.c_uint64)
        for name in (
            "virtual_size",
            "resident_size",
            "total_user",
            "total_system",
            "threads_user",
            "threads_system",
        )
    ] + [
        (name, ctypes.c_int32)
        for name in (
            "policy",
            "faults",
            "pageins",
            "cow_faults",
            "messages_sent",
            "messages_received",
            "syscalls_mach",
            "syscalls_unix",
            "csw",
            "threadnum",
            "numrunning",
            "priority",
        )
    ]


class _RusageInfoV0(ctypes.Structure):
    """macOS `struct rusage_info_v0` (from <sys/resource.h>), as filled by proc_pid_rusage."""

    _fields_ = [("ri_uuid", ctypes.c_uint8 * 16)] + [
        (name, ctypes.c_uint64)
        for name in (
            "ri_user_time",
            "ri_system_time",
            "ri_pkg_idle_wkups",
            "ri_interrupt_wkups",
            "ri_pageins",
            "ri_wired_size",
            "ri_resident_size",
            "ri_phys_footprint",
            "ri_proc_start_abstime",
            "ri_proc_exit_abstime",
        )
    ]


def _task_info():
    try:
        libproc = ctypes.CDLL(ctypes.util.find_library("proc"), use_errno=True)
        return libproc, _TaskInfo()
    except (OSError, TypeError):
        return None


def unlock_and_measure(root: Path) -> tuple[int, int]:
    """Disk space used under `root` and the number of entries in it.

    The program inside may make folders unreadable (chmod 0, or mkdir with mode 0) to hide
    files from this count and from cleanup. As the owner we can always open them up again,
    so every real folder is set to 0700 while walking. Links are never followed and never
    changed: `follow_symlinks=False` means a link can only ever affect itself, not a file
    outside the scratch folder.
    """
    used = entries = 0
    pending = [root]
    while pending:
        folder = pending.pop()
        try:
            os.chmod(folder, 0o700, follow_symlinks=False)
            items = list(os.scandir(folder))
        except OSError:
            continue  # vanished while the program runs
        for item in items:
            entries += 1
            try:
                info = item.stat(follow_symlinks=False)
            except OSError:
                continue
            if stat.S_ISDIR(info.st_mode):
                pending.append(Path(item.path))
            else:
                # The larger of the size and the allocated blocks: macOS updates the block
                # count only when data reaches the disk, so blocks alone lag far behind a
                # fast writer. (A sparse file counts at its full size, which errs safe; the
                # 5 MB per-file limit caps it.)
                used += max(info.st_size, info.st_blocks * 512)
    return used, entries


def remove_tree(path: Path) -> None:
    """Delete a scratch folder even if the program inside locked parts of it."""
    if not path.exists():
        return
    unlock_and_measure(path)
    shutil.rmtree(path, ignore_errors=True)
    if path.exists():
        log.warning("could not fully remove sandbox folder %s", path.name)


class Sandbox:
    def __init__(
        self,
        base_dir: Path,
        *,
        timeout_s: float = 10.0,
        max_output_bytes: int = 20_000,
        max_memory_mb: int = 512,
        max_scratch_mb: int = 50,
        max_scratch_entries: int = 5000,
        python: Path | None = None,
    ):
        self._base = base_dir
        self._timeout = timeout_s
        self._max_output = max_output_bytes
        self._max_memory_kb = max_memory_mb * 1024
        self._max_scratch_bytes = max_scratch_mb * 1024 * 1024
        self._max_scratch_entries = max_scratch_entries
        # Always the real interpreter, never the virtual environment's copy: the venv's
        # packages (this service's own dependencies) must not be importable from the sandbox.
        real = Path(os.path.realpath(python or sys._base_executable))
        self._python = real
        self._prefix = Path(os.path.realpath(sys.base_prefix))
        self._launcher = self._prefix / "Resources/Python.app/Contents/MacOS/Python"
        self._one_at_a_time = asyncio.Semaphore(1)

    @staticmethod
    def available() -> bool:
        return sys.platform == "darwin" and Path(SANDBOX_EXEC).exists()

    def _profile(self, workdir: Path) -> str:
        readable_dirs = [self._prefix, Path("/usr/lib"), Path("/System/Library")]
        readable = [
            *(f"(subpath {_quote(d)})" for d in readable_dirs),  # interpreter, stdlib, system libs
            '(subpath "/private/var/db/dyld")',
            '(literal "/System/Volumes/Preboot/Cryptexes/OS/System/Library/dyld")',
            '(literal "/dev/urandom")',
            '(literal "/dev/random")',
            '(literal "/dev/null")',
        ]
        # Existence checks only on the way down to the readable folders and the scratch
        # folder, plus the few paths Python looks at while starting.
        parents = {
            str(parent)
            for folder in (*readable_dirs, Path("/private/var/db/dyld"), workdir)
            for parent in Path(folder).parents
        }
        metadata = " ".join(f"(literal {_quote(p)})" for p in sorted(parents | set(EXTRA_METADATA)))
        sysctls = " ".join(f'(sysctl-name "{name}")' for name in SYSCTLS)
        rules = [
            "(version 1)",
            "(deny default)",
            f"(allow process-exec (literal {_quote(self._python)}))",
            f"(allow sysctl-read {sysctls})",
            f"(allow file-read-metadata {metadata})",
            '(allow file-read-data (literal "/"))',
            f"(allow file-read* {' '.join(readable)})",
            f"(allow file-read* file-write* (subpath {_quote(workdir)}))",
            "(deny network*)",
        ]
        if self._launcher.exists():  # Homebrew's python starts through this app launcher
            rules.append(f"(allow process-exec (literal {_quote(self._launcher)}))")
        return "\n".join(rules)

    def _limits(self):
        import resource

        cpu = int(self._timeout) + 2

        def apply() -> None:  # runs in the child, before the sandbox starts
            resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu))
            resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_FILE_BYTES, MAX_FILE_BYTES))
            resource.setrlimit(resource.RLIMIT_NOFILE, (MAX_OPEN_FILES, MAX_OPEN_FILES))
            resource.setrlimit(resource.RLIMIT_CORE, (0, 0))

        return apply

    async def run(self, code: str) -> RunResult:
        if not self.available():
            raise SandboxError("The sandbox is not available on this machine.")
        async with self._one_at_a_time:  # one program at a time keeps the Mac responsive
            self._base.mkdir(parents=True, exist_ok=True)
            self._base.chmod(0o700)
            await asyncio.to_thread(self._sweep)  # leftovers from a crash or a killed service
            workdir = Path(tempfile.mkdtemp(dir=self._base)).resolve()
            try:
                script = workdir / "job.py"
                script.write_text(code, encoding="utf-8")
                return await self._execute(workdir, script)
            finally:
                await asyncio.to_thread(remove_tree, workdir)

    def _sweep(self) -> None:
        """Delete everything left in the sandbox folder. Only runs while no program runs."""
        for child in self._base.iterdir():
            if child.is_symlink() or not child.is_dir():
                child.unlink(missing_ok=True)
            else:
                remove_tree(child)

    async def _execute(self, workdir: Path, script: Path) -> RunResult:
        env = {  # nothing from our environment: no keys, no tokens
            "PATH": "/usr/bin:/bin",
            "HOME": str(workdir),
            "TMPDIR": str(workdir),
            "LANG": "en_US.UTF-8",
            "PYTHONIOENCODING": "utf-8",
        }
        started = time.monotonic()
        proc = await asyncio.create_subprocess_exec(
            SANDBOX_EXEC,
            "-p",
            self._profile(workdir),
            str(self._python),
            "-I",  # isolated: ignore environment variables and the user's site folder
            "-S",  # no site module: standard library only, no installed packages
            "-B",  # do not write .pyc files
            str(script),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=workdir,
            env=env,
            start_new_session=True,  # its own process group, so one kill reaches everything
            preexec_fn=self._limits(),
        )
        killed: list[str] = []

        def kill(reason: str) -> None:
            if not killed:
                killed.append(reason)
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(proc.pid, signal.SIGKILL)

        total = 0

        async def collect(stream: asyncio.StreamReader) -> bytes:
            nonlocal total
            kept = bytearray()
            while chunk := await stream.read(65536):
                total += len(chunk)
                if len(kept) <= self._max_output:
                    kept += chunk[: self._max_output + 1 - len(kept)]
                if total > HARD_OUTPUT_CAP:
                    kill("output")
                    break
            return bytes(kept)

        async def watch() -> None:
            polls = 0
            while proc.returncode is None:
                if time.monotonic() - started > self._timeout:
                    kill("timeout")
                    return
                if await self._rss_kb(proc.pid) > self._max_memory_kb:
                    kill("memory")
                    return
                polls += 1
                if polls % DISK_CHECK_EVERY == 0:
                    used, entries = await asyncio.to_thread(unlock_and_measure, workdir)
                    if used > self._max_scratch_bytes or entries > self._max_scratch_entries:
                        kill("disk")
                        return
                await asyncio.sleep(WATCH_INTERVAL_S)

        watcher = asyncio.create_task(watch())
        try:
            out, err = await asyncio.gather(collect(proc.stdout), collect(proc.stderr))
            await proc.wait()
        finally:
            watcher.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await watcher
            kill_after = proc.returncode is None
            if kill_after:
                kill("timeout")
                await proc.wait()
        stdout, cut_out = _clean_output(out, self._max_output)
        stderr, cut_err = _clean_output(err, self._max_output)
        reason = killed[0] if killed else None
        return RunResult(
            stdout=stdout,
            stderr=stderr,
            exit_code=None if reason else proc.returncode,
            killed=reason,
            seconds=round(time.monotonic() - started, 2),
            truncated=cut_out or cut_err,
        )

    @staticmethod
    async def _rss_kb(pid: int) -> int:
        """Memory used by a process in KB, or 0 if it cannot be read.

        The larger of resident memory and the "physical footprint". The footprint is what
        macOS itself charges the process (it matches the `footprint` tool) and it includes
        compressed memory, which resident size leaves out, so a program cannot slip under
        the limit by letting macOS compress what it holds.
        """
        info = _task_info()
        if info is None:
            return 0
        libproc, task = info
        size = ctypes.sizeof(task)
        resident = 0
        if libproc.proc_pidinfo(pid, PROC_PIDTASKINFO, 0, ctypes.byref(task), size) == size:
            resident = int(task.resident_size // 1024)
        usage = _RusageInfoV0()
        footprint = 0
        if libproc.proc_pid_rusage(pid, 0, ctypes.byref(usage)) == 0:  # 0 = RUSAGE_INFO_V0
            footprint = int(usage.ri_phys_footprint // 1024)
        return max(resident, footprint)  # 0 if the process already exited

    async def selftest(self) -> bool:
        """Prove, with real attempts, that the sandbox does what we rely on. False if not."""
        canary = self._base.parent / f"selftest-canary-{os.getpid()}"
        outside = self._base.parent / f"selftest-outside-{os.getpid()}"
        probes = f"""
import os, socket
def blocked(fn):
    try:
        fn()
    except OSError:
        return True
    return False
print(6 * 7)
print("net", blocked(lambda: socket.create_connection(("1.1.1.1", 80), timeout=2)))
print("system", blocked(lambda: open("/etc/passwd").read(1)))
print("canary", blocked(lambda: open({str(canary)!r}).read(1)))
print("write", blocked(lambda: open({str(outside)!r}, "w").write("x")))
"""
        try:
            self._base.parent.mkdir(parents=True, exist_ok=True)
            canary.write_text("secret")  # exists, so only the sandbox can be why it is unreadable
            result = await self.run(probes)
        except (SandboxError, OSError) as exc:
            log.warning("sandbox self-test could not run: %s", type(exc).__name__)
            return False
        finally:
            for path in (canary, outside):
                with contextlib.suppress(OSError):
                    path.unlink()
        ok = (
            result.exit_code == 0
            and result.stdout.split()[:1] == ["42"]
            and all(f"{n} True" in result.stdout for n in ("net", "system", "canary", "write"))
            and not outside.exists()
        )
        if not ok:
            log.warning("sandbox self-test failed: %r", (result.stdout or result.stderr)[:200])
        return ok
