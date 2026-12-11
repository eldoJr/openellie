"""Read text from PDFs in a separate, time-limited process (see pdf_worker.py)."""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
from dataclasses import dataclass

from .pdf_worker import EXIT_REJECTED

TIMEOUT_S = 20
CPU_LIMIT_S = 15
MAX_PAGES = 50
# The worker caps its own output; this is a second cap on what is decoded.
MAX_OUTPUT_BYTES = 2_000_000


class PdfError(Exception):
    """A PDF problem with a message that is safe to show to the user."""


@dataclass(frozen=True)
class PdfText:
    text: str
    pages_read: int
    pages_total: int
    truncated: bool

    def note(self) -> str:
        """A line for the model about what it did not see."""
        if not self.truncated:
            return ""
        return (
            f"[Only part of this PDF was read: {self.pages_read} of {self.pages_total} pages, "
            "or the text limit was reached.]"
        )


def _limit_cpu() -> None:  # runs in the child process, before exec
    import resource

    resource.setrlimit(resource.RLIMIT_CPU, (CPU_LIMIT_S, CPU_LIMIT_S))


async def extract_text(data: bytes, max_chars: int, max_pages: int = MAX_PAGES) -> PdfText:
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-P",  # do not put the working folder on the module path
        "-m",
        "openellie.pdf_worker",
        str(max_pages),
        str(max_chars),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env={"PATH": os.defpath},  # nothing from our environment, such as API keys
        cwd=tempfile.gettempdir(),
        preexec_fn=_limit_cpu,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(data), timeout=TIMEOUT_S)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        raise PdfError("Reading that PDF took too long.") from None
    if proc.returncode == EXIT_REJECTED:
        raise PdfError(err.decode("utf-8", "replace")[:200] or "I could not read that PDF.")
    if proc.returncode != 0:
        raise PdfError("I could not read that PDF. It may be damaged.")
    head, _, body = out[:MAX_OUTPUT_BYTES].decode("utf-8", "replace").partition("\n")
    try:
        read, total, truncated = (int(x) for x in head.split())
    except ValueError:
        raise PdfError("I could not read that PDF.") from None
    return PdfText(body[:max_chars], read, total, bool(truncated))
