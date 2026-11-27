"""Text helpers: the only way a record string reaches markup.

``h`` is the only caller of ``maphtml.esc`` in this package. ``criterion`` renders the two
Markdown spans that a criterion text may hold, ``**strong**`` and inline code, and passes
every fragment of the text through ``h``.
"""

from __future__ import annotations

import re

from redrabbit import maphtml
from redrabbit.report.redact import redact


def h(value: str) -> str:
    """Redact, then escape, a record string for use as HTML text."""
    return maphtml.esc(redact(value))


def pre(value: str, cls: str = "rr-pre") -> str:
    """A preformatted block holding the redacted, escaped ``value``."""
    return f'<pre class="{cls}">' + h(value) + "</pre>"


# ---------------------------------------------------------------------------
# Criterion text: **strong** and `code`, nothing else
# ---------------------------------------------------------------------------

_BACKTICKS = re.compile(r"`+")
_STRONG = "**"


def _code_spans(text: str) -> list[tuple[str, str]]:
    """``text`` as ("text", s) and ("code", s) parts.

    A run of n backticks opens a code span that the next run of exactly n backticks closes; a
    run with no such partner is text. Inside a span a line break reads as a space, and one
    leading and one trailing space are taken off when both are there and the span is not only
    spaces. Nothing inside a span is read as Markdown.
    """
    parts: list[tuple[str, str]] = []
    plain: list[str] = []
    pos = 0
    while True:
        opening = _BACKTICKS.search(text, pos)
        if opening is None:
            plain.append(text[pos:])
            break
        plain.append(text[pos:opening.start()])
        width = len(opening.group())
        closing = next((m for m in _BACKTICKS.finditer(text, opening.end()) if len(m.group()) == width), None)
        if closing is None:
            plain.append(opening.group())
            pos = opening.end()
            continue
        content = text[opening.end():closing.start()].replace("\r\n", " ").replace("\r", " ").replace("\n", " ")
        if len(content) >= 2 and content[0] == " " and content[-1] == " " and content.strip(" "):
            content = content[1:-1]
        if "".join(plain):
            parts.append(("text", "".join(plain)))
        plain = []
        parts.append(("code", content))
        pos = closing.end()
    if "".join(plain):
        parts.append(("text", "".join(plain)))
    return parts


def _segments(text: str) -> list[tuple[str, str]]:
    """``text`` as ("text", s), ("code", s), ("open", "") and ("close", "") segments.

    A ``**`` outside a code span opens strong text when the character after it is not white
    space, and closes the nearest open one when the character before it is not white space and
    the strong text would not be empty. A ``**`` that does neither, and an opening one that is
    never closed, is text. A code span counts as a character that is not white space.
    """
    items: list[tuple[str, str]] = []
    for kind, value in _code_spans(text):
        if kind == "code":
            items.append(("code", value))
            continue
        pieces = value.split(_STRONG)
        for k, piece in enumerate(pieces):
            if k:
                items.append(("delim", _STRONG))
            if piece:
                items.append(("text", piece))

    def neighbour(index: int, step: int) -> str:
        j = index + step
        while 0 <= j < len(items):
            kind, value = items[j]
            if kind == "code":
                return "x"
            if value:
                return value[0] if step > 0 else value[-1]
            j += step
        return " "

    role: dict[int, str] = {}
    openers: list[int] = []
    for index, (kind, _value) in enumerate(items):
        if kind != "delim":
            continue
        can_open = not neighbour(index, 1).isspace()
        can_close = not neighbour(index, -1).isspace()
        # Every item is non-empty, so one item between the two delimiters is strong text.
        if can_close and openers and index - openers[-1] > 1:
            role[openers.pop()] = "open"
            role[index] = "close"
        elif can_open:
            openers.append(index)
    segments: list[tuple[str, str]] = []
    for index, (kind, value) in enumerate(items):
        if kind == "delim":
            if index in role:
                segments.append((role[index], ""))
                continue
            kind = "text"
        if kind == "text" and segments and segments[-1][0] == "text":
            segments[-1] = ("text", segments[-1][1] + value)
        else:
            segments.append((kind, value))
    return segments


def criterion(value: str) -> str:
    """A criterion text as HTML, with its ``**strong**`` and inline code spans as markup.

    The whole text is redacted first, then read for its spans; every fragment then goes
    through ``h``. Raw HTML stays text, and no link, image or attribute is ever made. When
    the text that a reader would see (the fragments without their delimiters), or one of its
    fragments, would change under redaction, a delimiter has split private text; the result
    is then that visible text through ``h``, with no markup.
    """
    segments = _segments(redact(value))
    fragments = [text for kind, text in segments if kind in ("text", "code")]
    visible = "".join(fragments)
    if redact(visible) != visible or any(redact(text) != text for text in fragments):
        return h(visible)
    out: list[str] = []
    for kind, text in segments:
        if kind == "text":
            out.append(h(text))
        elif kind == "code":
            out.append("<code>" + h(text) + "</code>")
        elif kind == "open":
            out.append("<strong>")
        else:
            out.append("</strong>")
    return "".join(out)


class NumberLedger:
    """Passes every number the builder computes through ``count``."""

    def __init__(self) -> None:
        self._entries: list[tuple[int, str]] = []

    def count(self, n: int, source: str) -> str:
        self._entries.append((n, source))
        return str(n)

    def entries(self) -> tuple[tuple[int, str], ...]:
        return tuple(self._entries)
