"""Text helpers: the only way a record string reaches markup.

``maphtml.esc`` is the only escaping function used here. ``criterion`` renders the two
Markdown spans that a criterion text may hold, ``**strong**`` and inline code, and redacts
every fragment before escaping it.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

from redrabbit import maphtml
from redrabbit.report.redact import redact


def visible_text(value: str) -> str:
    """The text that the reader may see: ``redact`` and nothing else (Requirement 13.8)."""
    return redact(value)

def h(value: str) -> str:
    """The redacted visible text, escaped for HTML."""
    return maphtml.esc(visible_text(value))


def pre(value: str, cls: str = "rr-pre") -> str:
    """A preformatted block holding the redacted, escaped ``value``."""
    return f'<pre class="{cls}">' + h(value) + "</pre>"


# ---------------------------------------------------------------------------
# Criterion text: **strong** and `code`, nothing else
# ---------------------------------------------------------------------------

_BACKTICKS = re.compile(r"`+")
_STRONG = "**"


def _code_pairs(text: str) -> Iterator[tuple[re.Match[str], re.Match[str]]]:
    runs = list(_BACKTICKS.finditer(text))
    following: list[int] = [len(runs)] * len(runs)
    nearest: dict[int, int] = {}
    for index in range(len(runs) - 1, -1, -1):
        width = runs[index].end() - runs[index].start()
        following[index] = nearest.get(width, len(runs))
        nearest[width] = index
    index = 0
    while index < len(runs):
        closing = following[index]
        if closing == len(runs):
            index += 1
            continue
        yield runs[index], runs[closing]
        index = closing + 1


def _code_newlines(content: str) -> str:
    return content.replace("\r\n", " ").replace("\r", " ").replace("\n", " ")


def _code_spans(text: str) -> list[tuple[str, str]]:
    """``text`` as ("text", s) and ("code", s) parts.

    A run of n backticks opens a code span that the next run of exactly n backticks closes; a
    run with no such partner is text. Inside a span a line break reads as a space, and one
    leading and one trailing space are taken off when both are there and the span is not only
    spaces. Nothing inside a span is read as Markdown.
    """
    parts: list[tuple[str, str]] = []
    pos = 0
    for opening, closing in _code_pairs(text):
        if opening.start() > pos:
            parts.append(("text", text[pos:opening.start()]))
        content = _code_newlines(text[opening.end():closing.start()])
        if len(content) >= 2 and content[0] == " " and content[-1] == " " and content.strip(" "):
            content = content[1:-1]
        parts.append(("code", content))
        pos = closing.end()
    if pos < len(text):
        parts.append(("text", text[pos:]))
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
    plain: list[str] = []
    for index, (kind, value) in enumerate(items):
        if kind == "delim":
            if index in role:
                kind, value = role[index], ""
            else:
                kind = "text"
        if kind == "text":
            plain.append(value)
        else:
            if plain:
                segments.append(("text", "".join(plain)))
                plain = []
            segments.append((kind, value))
    if plain:
        segments.append(("text", "".join(plain)))
    return segments


def criterion(value: str) -> str:
    """A criterion text as HTML, with its ``**strong**`` and inline code spans as markup.

    The spans are read from the raw text and every fragment is redacted on its own. The whole
    visible text is redacted as well. When the two disagree, a delimiter has split private text
    (``**C:**`` before a path, ``**3** credits``) and the result is the redacted whole text, escaped,
    with no markup. Raw HTML stays text, and no link, image or attribute is ever made.
    """
    segments = _segments(value)
    visible = "".join(text for kind, text in segments if kind in ("text", "code"))
    fragments = [visible_text(text) for kind, text in segments if kind in ("text", "code")]
    whole = visible_text(visible)
    if whole != "".join(fragments):
        return maphtml.esc(whole)
    escaped = iter(map(maphtml.esc, fragments))
    out: list[str] = []
    for kind, text in segments:
        if kind == "text":
            out.append(next(escaped))
        elif kind == "code":
            out.append("<code>" + next(escaped) + "</code>")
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
