"""How Ellie's messages look in Telegram.

The model writes light Markdown (**bold**, lists, `code`, fenced code). Telegram does not
render Markdown well, so replies are converted to Telegram's HTML subset instead: real bold
and italics, monospace code blocks, tidy bullets, quotes, and tables drawn as aligned text.

Safety rules, all enforced here and tested with random input:
- Every character of model text is escaped, so it can never add a tag. Only tags written
  in this file reach Telegram.
- A link always shows where it goes: "label (host)". Only http and https links are links.
- Half-finished Markdown while a reply streams is closed for display, so a lone "**" never
  flashes on screen.
- A reply too long for one message is split between paragraphs, never inside a code block.
"""

from __future__ import annotations

import html
import re
from urllib.parse import SplitResult, urlsplit

VISIBLE_LIMIT = 3800  # Telegram allows 4096 characters per message; keep room for notices
MAX_ENTITIES = 90  # Telegram ignores formatting beyond 100 entities in one message
MAX_DEPTH = 4
INDENT = "\u2003"  # an em space: Telegram trims leading plain spaces but keeps this
RULE = "\u2500" * 12
TABLE_WIDTH = 56

_TAG = re.compile(r"</?[a-z][^>]*>")
_ESCAPABLE = frozenset("\\`*_{}[]()#+-.!|~>")
_FENCE = re.compile(r"^\s{0,3}(`{3,}|~{3,})\s*([\w+#.-]*)\s*$")
_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+(.*?)\s*#*\s*$")
_RULE_LINE = re.compile(r"^\s{0,3}([-*_])(\s*\1){2,}\s*$")
_BULLET = re.compile(r"^(\s*)[-*+•]\s+(.*)$")
_ORDERED = re.compile(r"^(\s*)(\d{1,3})[.)]\s+(.*)$")
_QUOTE = re.compile(r"^\s{0,3}>\s?(.*)$")
_TABLE_ROW = re.compile(r"^\s*\|.*\|\s*$")
_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")
_LANG = re.compile(r"[a-z0-9+#-]{1,20}")


def esc(text: str) -> str:
    return html.escape(text, quote=False)


def visible_len(markup: str) -> int:
    """Characters Telegram counts toward its limit, in UTF-16 units like Telegram does."""
    text = html.unescape(_TAG.sub("", markup))
    return len(text.encode("utf-16-le")) // 2


# ----- inline text -----


def _wrap(tag: str, inner: str, active: frozenset[str], simple: bool) -> str:
    if not inner.strip() or tag in active or (simple and tag in ("b", "i", "s", "a")):
        return inner
    return f"<{tag}>{inner}</{tag}>"


def _code(text: str) -> str:
    return f"<code>{esc(text)}</code>" if text.strip() else esc(text)


def _closer(s: str, marker: str, start: int, *, single: bool = False) -> int:
    """Where the marker closes, skipping code spans and escapes, or -1."""
    n, j, size = len(s), start, len(marker)
    while j < n:
        ch = s[j]
        if ch == "\\":
            j += 2
            continue
        if ch == "`":
            k = j
            while k < n and s[k] == "`":
                k += 1
            close = s.find(s[j:k], k)
            j = k if close == -1 else close + (k - j)
            continue
        if s.startswith(marker, j) and j > start and not s[j - 1].isspace():
            if single:
                if s.startswith(marker * 2, j):
                    j += 2
                    continue
                if marker == "_" and j + 1 < n and s[j + 1].isalnum():
                    j += 1
                    continue
            return j
        j += size if s.startswith(marker, j) else 1
    return -1


def _bracket_end(s: str, start: int) -> int:
    """The "]" that closes the "[" at start (no nesting), or -1."""
    j = start + 1
    while j < len(s):
        if s[j] == "\\":
            j += 2
            continue
        if s[j] == "]":
            return j
        if s[j] == "[":
            return -1
        j += 1
    return -1


def _paren_end(s: str, start: int) -> int:
    """The ")" that closes the "(" at start, allowing one level of inner parentheses."""
    depth, j = 0, start
    while j < len(s):
        if s[j] == "(":
            depth += 1
        elif s[j] == ")":
            depth -= 1
            if depth == 0:
                return j
        elif s[j] == "\n":
            return -1
        j += 1
    return -1


def _safe_url(url: str) -> SplitResult | None:
    if not url or len(url) > 500 or any(c.isspace() or not c.isprintable() for c in url):
        return None
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not host or "@" in parts.netloc:
        return None
    return parts


def _link(label: str, target: str, active: frozenset[str], depth: int, simple: bool) -> str:
    url = target.strip().split(" ")[0].strip("<>")
    label_html = _inline(label, active | {"a"}, depth + 1, streaming=False, simple=simple)
    parts = _safe_url(url)
    if parts is None:
        return f"{label_html} ({esc(url[:80])})" if url else label_html
    host = parts.hostname or ""
    shown = html.unescape(_TAG.sub("", label_html)).strip().lower()
    bare = shown.removeprefix("https://").removeprefix("http://").removeprefix("www.").rstrip("/")
    full = (host + parts.path).removeprefix("www.").rstrip("/")
    same = bare in (host.removeprefix("www."), full)
    if simple or "a" in active:
        return label_html if same else f"{label_html} ({esc(host)})"
    anchor = f'<a href="{html.escape(url, quote=True)}">{label_html}</a>'
    return anchor if same else f"{anchor} <i>({esc(host)})</i>"


def _inline(
    s: str, active: frozenset[str] = frozenset(), depth: int = 0, *, streaming: bool, simple: bool
) -> str:
    out: list[str] = []
    n, i = len(s), 0

    def sub(text: str, tag: str) -> str:
        return _inline(text, active | {tag}, depth + 1, streaming=streaming, simple=simple)

    while i < n:
        ch = s[i]
        if ch == "\\" and i + 1 < n and s[i + 1] in _ESCAPABLE:
            out.append(esc(s[i + 1]))
            i += 2
            continue
        if ch == "`":
            k = i
            while k < n and s[k] == "`":
                k += 1
            run = s[i:k]
            close = s.find(run, k)
            if close != -1:
                out.append(_code(s[k:close]))
                i = close + len(run)
            elif streaming:  # still being written: show it as code so far
                out.append(_code(s[k:]))
                i = n
            else:
                out.append(esc(run))
                i = k
            continue
        if depth < MAX_DEPTH:
            marker = next((m for m in ("**", "__", "~~") if s.startswith(m, i)), None)
            if marker:
                tag = "s" if marker == "~~" else "b"
                start = i + 2
                if start >= n:
                    if streaming:  # a lone marker at the very end is not formatting yet
                        i = n
                        continue
                elif not s[start].isspace():
                    close = _closer(s, marker, start)
                    if close != -1:
                        out.append(_wrap(tag, sub(s[start:close], tag), active, simple))
                        i = close + 2
                        continue
                    if streaming:
                        out.append(_wrap(tag, sub(s[start:], tag), active, simple))
                        i = n
                        continue
            elif ch in "*_":
                prev = s[i - 1] if i else " "
                nxt = s[i + 1] if i + 1 < n else ""
                if nxt and not nxt.isspace() and not prev.isalnum():
                    close = _closer(s, ch, i + 1, single=True)
                    if close != -1 and (ch != "_" or close + 1 >= n or not s[close + 1].isalnum()):
                        out.append(_wrap("i", sub(s[i + 1 : close], "i"), active, simple))
                        i = close + 1
                        continue
                    if close == -1 and streaming:
                        out.append(_wrap("i", sub(s[i + 1 :], "i"), active, simple))
                        i = n
                        continue
            elif ch == "[" or s.startswith("![", i):
                open_i = i + 1 if ch == "!" else i
                close_b = _bracket_end(s, open_i)
                if close_b != -1 and close_b + 1 < n and s[close_b + 1] == "(":
                    close_p = _paren_end(s, close_b + 1)
                    label = s[open_i + 1 : close_b]
                    if close_p != -1:
                        out.append(_link(label, s[close_b + 2 : close_p], active, depth, simple))
                        i = close_p + 1
                        continue
                    if streaming:  # the address is still arriving: show the label alone
                        out.append(
                            _inline(label, active, depth + 1, streaming=False, simple=simple)
                        )
                        i = n
                        continue
                elif close_b == -1 and streaming and ch == "[":
                    i += 1  # hide the "[" until it is clear whether this is a link
                    continue
        if streaming and i == n - 1 and ch in "*_~`[":
            i += 1  # a trailing marker that has not found its partner yet
            continue
        out.append(esc(ch))
        i += 1
    return "".join(out)


def _plain_cell(text: str) -> str:
    """A table cell as plain text, for measuring and for the monospace table."""
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"(\*\*|__|~~|`)", "", text)
    return text.strip()


# ----- blocks -----


def _split_row(line: str) -> list[str]:
    inner = line.strip().replace("\\|", "\u0000")
    inner = inner.removeprefix("|").removesuffix("|")
    return [c.replace("\u0000", "|").strip() for c in inner.split("|")]


def _table(rows: list[list[str]]) -> str:
    header, body = rows[0], rows[1:]
    width = len(header)
    body = [(r + [""] * width)[:width] for r in body]
    cells = [[_plain_cell(c) for c in row] for row in [header, *body]]
    sizes = [max(len(row[col]) for row in cells) for col in range(width)]
    if sum(sizes) + 3 * (width - 1) <= TABLE_WIDTH:

        def line(row: list[str]) -> str:
            return " \u2502 ".join(c.ljust(sizes[k]) for k, c in enumerate(row)).rstrip()

        rule = "\u2500\u253c\u2500".join("\u2500" * s for s in sizes)
        lines = [line(cells[0]), rule, *(line(r) for r in cells[1:])]
        return f"<pre>{esc(chr(10).join(lines))}</pre>"
    # Too wide for a phone: one short entry per row instead.
    entries = []
    for row in cells[1:]:
        title = f"<b>{esc(row[0])}</b>" if row and row[0] else ""
        details = [f"{INDENT}{esc(cells[0][k])}: {esc(row[k])}" for k in range(1, width) if row[k]]
        entries.append("\n".join([title, *details]).strip())
    return "\n\n".join(entries)


def render(md: str, *, streaming: bool = False, simple: bool = False) -> str:
    """Telegram HTML for a Markdown reply. `simple` drops inline formatting (used when a
    message would carry too many entities)."""
    lines = md.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    blocks: list[tuple[str, str]] = []  # (html, kind)
    para: list[str] = []
    gap = True  # was there a blank line before the next block?
    after_heading = False
    n, i = len(lines), 0

    def inline(text: str, active: frozenset[str] = frozenset()) -> str:
        return _inline(text, active, 0, streaming=streaming, simple=simple)

    def push(markup: str, kind: str) -> None:
        nonlocal gap, after_heading
        if markup.strip():
            joiner = "\n" if (not gap or after_heading) and blocks else "\n\n"
            blocks.append((joiner + markup if blocks else markup, kind))
            after_heading = kind == "heading"
        gap = False

    def flush() -> None:
        if para:
            push(inline("\n".join(para)), "para")
            para.clear()

    while i < n:
        line = lines[i]
        fence = _FENCE.match(line)
        if fence:
            flush()
            char, size, lang = fence.group(1)[0], len(fence.group(1)), fence.group(2).lower()
            closing = re.compile(rf"^\s{{0,3}}{re.escape(char)}{{{size},}}\s*$")
            j, code = i + 1, []
            while j < n and not closing.match(lines[j]):
                code.append(lines[j])
                j += 1
            text = "\n".join(code)
            if text.strip():
                body = esc(text)
                cls = f' class="language-{lang}"' if _LANG.fullmatch(lang) else ""
                push(
                    f"<pre><code{cls}>{body}</code></pre>" if cls else f"<pre>{body}</pre>", "code"
                )
            i = j + 1
            continue
        if not line.strip():
            flush()
            gap = True
            i += 1
            continue
        if _RULE_LINE.match(line):
            flush()
            push(RULE, "rule")
            i += 1
            continue
        heading = _HEADING.match(line)
        if heading:
            flush()
            inner = inline(heading.group(1), frozenset({"b"}))
            push(f"<b>{inner}</b>" if inner.strip() else "", "heading")
            i += 1
            continue
        if _QUOTE.match(line):
            flush()
            quoted = []
            while i < n and (m := _QUOTE.match(lines[i])):
                quoted.append(m.group(1))
                i += 1
            body = "\n".join(inline(q) for q in quoted)
            tag = "blockquote expandable" if len(quoted) > 5 else "blockquote"
            push(f"<{tag}>{body}</blockquote>", "quote")
            continue
        if _TABLE_ROW.match(line) and i + 1 < n and _TABLE_SEP.match(lines[i + 1]):
            flush()
            rows = [_split_row(line)]
            i += 2
            while i < n and _TABLE_ROW.match(lines[i]):
                rows.append(_split_row(lines[i]))
                i += 1
            push(_table(rows), "table")
            continue
        if _BULLET.match(line) or _ORDERED.match(line):
            flush()
            items: list[str] = []
            while i < n:
                bullet, ordered = _BULLET.match(lines[i]), _ORDERED.match(lines[i])
                if not (bullet or ordered):
                    if items and lines[i].startswith("  ") and lines[i].strip():
                        items[-1] += "\n" + INDENT + inline(lines[i].strip())
                        i += 1
                        continue
                    break
                m = bullet or ordered
                assert m is not None
                level = min(len(m.group(1).replace("\t", "    ")) // 2, 3)
                body = m.group(2) if bullet else m.group(3)
                mark = ("\u2022" if level == 0 else "\u25e6") if bullet else f"{m.group(2)}."
                if bullet and body[:4] in ("[ ] ", "[x] ", "[X] "):
                    mark, body = ("\u2610" if body[1] == " " else "\u2611"), body[4:]
                items.append(f"{INDENT * level}{mark} {inline(body)}")
                i += 1
            push("\n".join(items), "list")
            continue
        para.append(line)
        i += 1
    flush()
    return "".join(markup for markup, _kind in blocks).strip()


def to_html(md: str, *, streaming: bool = False) -> str:
    """The message body: Telegram HTML, with formatting reduced if it would exceed
    Telegram's limit on entities."""
    out = render(md, streaming=streaming)
    if out.count("<") // 2 > MAX_ENTITIES:
        out = render(md, streaming=streaming, simple=True)
    return out


def plain(md: str) -> str:
    """Readable text without Markdown marks: the fallback if Telegram refuses the HTML,
    and the text read aloud."""
    text = re.sub(r"^\s{0,3}(`{3,}|~{3,})[\w+#.-]*\s*$", "", md, flags=re.MULTILINE)
    text = re.sub(r"!?\[([^\]]*)\]\(([^)\s]*)[^)]*\)", r"\1 (\2)", text)
    text = re.sub(r"^\s{0,3}#{1,6}\s+", "", text, flags=re.MULTILINE)
    text = re.sub(r"^(\s*)[-*+]\s+", lambda m: m.group(1) + "\u2022 ", text, flags=re.MULTILINE)
    text = re.sub(r"(\*\*|__|~~|`)", "", text)
    text = re.sub(r"(?<![\w*])\*(?=\S)([^*\n]+?)(?<=\S)\*(?!\w)", r"\1", text)
    text = re.sub(r"(?<![\w_])_(?=\S)([^_\n]+?)(?<=\S)_(?![\w_])", r"\1", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


# ----- splitting long replies -----


def _blocks(md: str) -> list[str]:
    """Markdown cut at blank lines, never inside a fenced code block."""
    blocks: list[str] = []
    current: list[str] = []
    in_fence = False
    for line in md.split("\n"):
        if _FENCE.match(line):
            in_fence = not in_fence
        if not line.strip() and not in_fence:
            if current:
                blocks.append("\n".join(current))
                current = []
            continue
        current.append(line)
    if current:
        blocks.append("\n".join(current))
    return blocks


def _fits(md: str, limit: int) -> bool:
    return visible_len(to_html(md, streaming=True)) <= limit


def _split_big(block: str, limit: int) -> list[str]:
    """One block too long for a message, cut between lines (code blocks keep their fence)."""
    lines = block.split("\n")
    fence = _FENCE.match(lines[0])
    head, tail = ("", "") if not fence else (lines[0], "```")
    body = lines[1:] if fence else lines
    if fence and body and _FENCE.match(body[-1]):
        body = body[:-1]
    width = max(200, limit // 3)
    body = [line[k : k + width] for line in body for k in range(0, max(len(line), 1), width)]
    pieces: list[str] = []
    current: list[str] = []
    for line in body:
        if current and not _fits("\n".join([head, *current, line, tail]).strip(), limit):
            pieces.append("\n".join([head, *current, tail]).strip())
            current = []
        current.append(line)
    if current:
        pieces.append("\n".join([head, *current, tail]).strip())
    return pieces


def split_markdown(md: str, limit: int = VISIBLE_LIMIT) -> list[str]:
    """The reply cut into messages that each fit Telegram's limit, between paragraphs."""
    if _fits(md, limit):
        return [md]
    pieces: list[str] = []
    current = ""
    for block in _blocks(md):
        candidate = f"{current}\n\n{block}" if current else block
        if _fits(candidate, limit):
            current = candidate
            continue
        if current:
            pieces.append(current)
            current = ""
        if _fits(block, limit):
            current = block
        else:
            pieces.extend(_split_big(block, limit))
    if current:
        pieces.append(current)
    return pieces or [md[:limit]]


# ----- fixed messages -----


def approval_message(
    *,
    tool: str,
    description: str,
    detail: str,
    tainted: bool,
    sources: tuple[str, ...],
    warnings: tuple[str, ...],
    seconds: int,
    status: str | None = None,
) -> str:
    """The approval request. The action itself (description and detail) is always shown in
    full; if the extra notes would not fit in one message, they are shortened instead."""

    def build(extra_sources: bool, warn_chars: int, taint_text: str) -> str:
        parts = [f"<b>Approval needed</b> \u00b7 <code>{esc(tool)}</code>", esc(description)]
        if detail:
            parts.append(f"<pre>{esc(detail)}</pre>")
        notes = [f"\u2022 {esc(w[:warn_chars])}" for w in warnings]
        if tainted and taint_text:
            notes.append(f"\u2022 {esc(taint_text)}")
        if notes:
            care = "\u26a0 <b>Check this first</b>\n" + "\n".join(notes)
            if tainted and extra_sources and sources:
                care += f"\n<i>Read before this: {esc(', '.join(sources))}.</i>"
            parts.append(care)
        parts.append(_status_line(status, seconds))
        return "\n\n".join(parts)

    taint = (
        "This involves content from outside (a web page, search result, file, photo or "
        "forwarded message). Approve only if this is what you asked for."
    )
    for sources_on, chars, text in (
        (True, 200, taint),
        (False, 120, taint),
        (False, 80, "Involves outside content."),
    ):
        message = build(sources_on, chars, text)
        if visible_len(message) <= 4000:
            return message
    return build(False, 60, "")


def _status_line(status: str | None, seconds: int) -> str:
    if status == "approved":
        return "\u2705 <b>Approved</b>"
    if status == "cancelled":
        return "\u274c <b>Cancelled.</b> Nothing was done."
    if status == "expired":
        return "\u231b <b>Expired.</b> Nothing was done."
    wait = f"{seconds // 60} min" if seconds >= 60 else f"{seconds} s"
    return f"\u23f3 <i>Expires in {wait}</i>"


def help_message(greeting: str) -> str:
    return (
        "<b>ELLIE</b> <i>\u00b7 Eldo's Loyal Learning Intelligence Engine</i>\n"
        f"{esc(greeting)}\n\n"
        "Ask me anything, or send a photo, a file, a PDF or a voice note.\n\n"
        "<b>Commands</b>\n"
        "/deep <i>question</i> \u00b7 the big model, slower\n"
        "/remember <i>text</i> \u00b7 save a note about you\n"
        "/notes \u00b7 list your notes\n"
        "/forget <i>number</i> \u00b7 delete a note\n"
        "/reset \u00b7 clear this conversation\n"
        "/cancel \u00b7 decline a waiting approval"
    )


def notes_message(notes: list[str], *, limit: int = 3500) -> str:
    lines, used = [], 0
    for number, note in enumerate(notes, 1):
        line = f"{number}. {note}"
        if used + len(line) > limit:
            lines.append(f"\u2026and {len(notes) - number + 1} more")
            break
        lines.append(f"<b>{number}.</b> {esc(note)}")
        used += len(line)
    return "<b>Your notes</b>\n\n" + "\n".join(lines)


def transcript_message(text: str) -> str:
    return f"\U0001f3a4 <i>{esc(text)}</i>"


def reminder_message(text: str) -> str:
    return f"\u23f0 <b>Reminder</b>\n{esc(text)}"


def visible_fits(md: str, limit: int = VISIBLE_LIMIT) -> bool:
    """True if this Markdown, shown as one message, stays within the limit."""
    return _fits(md, limit)
