"""Extract the text of a PDF. Runs as a separate short-lived process.

    python -m openellie.pdf_worker <max_pages> <max_chars>   (PDF on stdin, text on stdout)

Why a separate process: PDFs are complex and often hostile (huge object streams,
compression bombs, deep nesting). Parsing one should never crash, hang or bloat the
assistant itself. The parent applies a timeout, a CPU limit and an empty environment,
and caps how much text it reads back. This is crash isolation, not a security sandbox.

Output: the first line is "<pages read> <total pages> <truncated 0|1>", then the text.
"""

from __future__ import annotations

import io
import logging
import sys

from pypdf import PdfReader
from pypdf.errors import PdfReadError

EXIT_REJECTED = 3  # the PDF was refused; stderr has a message that is safe to show


def extract(data: bytes, max_pages: int, max_chars: int) -> tuple[str, int, int, bool]:
    reader = PdfReader(io.BytesIO(data), strict=False)
    if reader.is_encrypted:
        raise ValueError("That PDF is password-protected, so I cannot read it.")
    total = len(reader.pages)
    parts: list[str] = []
    size = 0
    for index in range(min(total, max_pages)):
        text = (reader.pages[index].extract_text() or "").strip()
        parts.append(f"[Page {index + 1}]\n{text}")
        size += len(text)
        if size >= max_chars:
            break
    if size == 0:
        raise ValueError("That PDF has no text I can read. It may be a scan; text-based PDFs work.")
    body = "\n\n".join(parts)
    read = len(parts)
    truncated = read < total or len(body) > max_chars
    return body[:max_chars], read, total, truncated


def main() -> int:
    logging.disable(logging.CRITICAL)  # pypdf warns on stderr about odd files; stay quiet
    try:
        max_pages, max_chars = int(sys.argv[1]), int(sys.argv[2])
        text, read, total, truncated = extract(sys.stdin.buffer.read(), max_pages, max_chars)
    except ValueError as exc:
        sys.stderr.write(str(exc))
        return EXIT_REJECTED
    except (PdfReadError, RecursionError, KeyError, TypeError, AttributeError, IndexError):
        sys.stderr.write("I could not read that PDF. It may be damaged.")
        return EXIT_REJECTED
    sys.stdout.write(f"{read} {total} {int(truncated)}\n{text}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
