import random
import re

from openellie.telegram_format import (
    MAX_ENTITIES,
    VISIBLE_LIMIT,
    approval_message,
    plain,
    render,
    split_markdown,
    to_html,
    visible_len,
)

ALLOWED = {"b", "i", "s", "code", "pre", "a", "blockquote"}
TAG = re.compile(r"<(/?)([a-z]+)([^>]*)>")


def assert_valid(markup: str) -> None:
    stack: list[str] = []
    for m in TAG.finditer(markup):
        closing, name = m.group(1), m.group(2)
        assert name in ALLOWED, markup
        if closing:
            assert stack and stack.pop() == name, markup
        else:
            stack.append(name)
    assert not stack, markup
    stripped = TAG.sub("", markup)
    assert "<" not in stripped and ">" not in stripped, markup
    assert not re.search(r"&(?!amp;|lt;|gt;|quot;|#)", stripped), markup


def test_basic_inline():
    assert (
        render("**hi** and *there* and `x<y`")
        == "<b>hi</b> and <i>there</i> and <code>x&lt;y</code>"
    )
    assert "**" not in render("a **b** c")


def test_escaping():
    out = render("<script>alert(1)</script> & done")
    assert "<script>" not in out and "&lt;script&gt;" in out and "&amp;" in out


def test_lists_and_headings():
    out = render("# Title\n- one\n- two\n\n1. a\n2. b")
    assert out.startswith("<b>Title</b>\n")
    assert "\u2022 one" in out and "1. a" in out


def test_fence_and_table():
    out = render("```py\nprint('<x>')\n```")
    assert out == "<pre><code class=\"language-py\">print('&lt;x&gt;')</code></pre>"
    table = render("| a | b |\n|---|---|\n| 1 | 2 |")
    assert table.startswith("<pre>") and "\u2502" in table


def test_link_shows_host_and_refuses_bad_schemes():
    out = render("[docs](https://example.com/x)")
    assert 'href="https://example.com/x"' in out and "(example.com)" in out
    bad = render("[click](javascript:alert(1))")
    assert "<a" not in bad


def test_streaming_partials_show_no_markers():
    assert "*" not in render("**bo", streaming=True)
    assert "`" not in render("`co", streaming=True)
    assert "[" not in render("[a](htt", streaming=True)
    assert "```" not in render("```py\nx", streaming=True)
    assert_valid(render("```py\nx", streaming=True))


def test_split_never_cuts_fence_and_fits():
    md = (
        "intro\n\n```\n"
        + "\n".join(f"line {i} " + "x" * 50 for i in range(200))
        + "\n```\n\n"
        + "para\n\n" * 50
    )
    pieces = split_markdown(md)
    assert len(pieces) > 1
    for piece in pieces:
        out = to_html(piece)
        assert_valid(out)
        assert visible_len(out) <= VISIBLE_LIMIT + 200


def test_split_single_huge_line():
    pieces = split_markdown("y" * 20000)
    assert len(pieces) > 1 and all(visible_len(to_html(p)) <= VISIBLE_LIMIT for p in pieces)


def test_entity_cap():
    md = " ".join(f"**w{i}**" for i in range(200))
    out = to_html(md)
    assert out.count("<") // 2 <= MAX_ENTITIES
    assert_valid(out)


def test_plain():
    assert plain("**a** `b` [c](http://d.e)") == "a b c (http://d.e)"


def test_approval_fits_and_escapes():
    msg = approval_message(
        tool="x<y",
        description="d",
        detail="z" * 5000,
        tainted=True,
        sources=("a",),
        warnings=("w" * 500,) * 5,
        seconds=120,
    )
    assert_valid(msg)
    assert "x&lt;y" in msg


def test_fuzz_always_valid():
    rng = random.Random(7)
    atoms = [
        "**",
        "*",
        "_",
        "__",
        "~~",
        "`",
        "```",
        "\n",
        "\n\n",
        "- ",
        "1. ",
        "# ",
        "> ",
        "[",
        "]",
        "(",
        ")",
        "|",
        "---",
        "<b>",
        "&",
        "http://a.b",
        "x",
        "word ",
        "\\",
        "!",
        "  ",
    ]
    for _ in range(3000):
        md = "".join(rng.choice(atoms) for _ in range(rng.randint(1, 40)))
        for streaming in (False, True):
            assert_valid(to_html(md, streaming=streaming))
