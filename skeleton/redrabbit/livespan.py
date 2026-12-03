"""Pure span code of the live drill: find a top-level function, replace its span, apply a diff.

The site builder (the drill page) and the live service (``apps/livedrill``) both need to know which
top-level function of a file a recorded rabbit changes, and the service needs to build a whole new
file by replacing that function's span. This module holds that code once. It reads no file, starts
no process and imports only the standard library, so the skeleton never imports from ``apps/``.

Line numbers follow ``ast``: a line ends at ``\\n``, ``\\r\\n`` or ``\\r`` and at nothing else (not at
form feed, vertical tab or U+2028, which ``str.splitlines`` also treats as line ends).
"""

from __future__ import annotations

import ast
import re
from collections.abc import Mapping
from dataclasses import dataclass

_BREAK = re.compile(r"(\r\n|\r|\n)")
_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


class SpanError(ValueError):
    """The text has no such function, does not parse, or a diff does not fit."""


@dataclass(frozen=True)
class Span:
    """A top-level function: its 1-based first and last line and its exact text (with line ends)."""

    name: str
    start: int
    end: int
    text: str


def split_lines(text: str) -> list[str]:
    """The lines of ``text`` with their line ends kept, split as ``ast`` counts lines."""
    parts = _BREAK.split(text)
    lines = [parts[i] + parts[i + 1] for i in range(0, len(parts) - 1, 2)]
    if parts[-1]:
        lines.append(parts[-1])
    return lines


def _parse(source: str) -> ast.Module:
    try:
        return ast.parse(source)
    except (SyntaxError, ValueError, RecursionError, MemoryError) as exc:
        raise SpanError("the text does not parse") from exc


def _first_line(node: ast.FunctionDef | ast.AsyncFunctionDef) -> int:
    return min([node.lineno, *(d.lineno for d in node.decorator_list)])


def functions(source: str) -> list[tuple[ast.FunctionDef | ast.AsyncFunctionDef, int, int]]:
    """Every top-level function of ``source`` with its first and last line."""
    tree = _parse(source)
    return [(node, _first_line(node), node.end_lineno or node.lineno)
            for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]


def top_level_function(source: str, name: str) -> Span:
    """The span of the one top-level function ``name``; raises ``SpanError`` if there is not one."""
    found = [(node, a, b) for node, a, b in functions(source) if node.name == name]
    if len(found) != 1:
        raise SpanError("the file has no single top-level function of that name")
    _node, start, end = found[0]
    lines = split_lines(source)
    return Span(name, start, end, "".join(lines[start - 1:end]))


def signature_key(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    """What must stay equal between the pinned function and an edit: kind, name, arguments
    (names, kinds, defaults, annotations), return annotation, decorators and the Python 3.12 type
    parameters (names, order and bounds)."""
    return "|".join((
        type(node).__name__,
        node.name,
        ",".join(ast.dump(t, include_attributes=False) for t in getattr(node, "type_params", ())),
        ast.dump(node.args, annotate_fields=True, include_attributes=False),
        ast.dump(node.returns, include_attributes=False) if node.returns is not None else "",
        ",".join(ast.dump(d, include_attributes=False) for d in node.decorator_list),
    ))


def replace_span(original: str, name: str, new_text: str) -> str:
    """``original`` with the span of the top-level function ``name`` replaced by ``new_text``.

    Every line before and after the span is kept byte for byte. ``new_text`` is written with the
    line ending of the span's last line and ends with exactly one line end.
    """
    span = top_level_function(original, name)
    lines = split_lines(original)
    last = lines[span.end - 1]
    last_ending = last[len(last.rstrip("\r\n")):]  # empty when the span ends the file with no line end
    ending = last_ending or next((ln[len(ln.rstrip("\r\n")):] for ln in lines if ln.endswith(("\n", "\r"))), "\n")
    body = [line.rstrip("\r\n") for line in split_lines(new_text)]
    while body and body[-1] == "":
        body.pop()
    if not body:
        raise SpanError("the new text is empty")
    replaced = "".join(line + ending for line in body[:-1]) + body[-1] + last_ending
    return "".join(lines[:span.start - 1]) + replaced + "".join(lines[span.end:])


def apply_unified_diff(original: str, diff: str) -> str:
    """Apply a one-file unified diff to ``original``, checking every context and removed line.

    Raises ``SpanError`` when a hunk does not fit exactly where it says. The result keeps the
    original's line ends; an added line takes the line end of the nearest original line.
    """
    old = split_lines(original)
    ending = "\n"
    for line in old:
        if line.endswith(("\r\n", "\n", "\r")):
            ending = line[len(line.rstrip("\r\n")):]
            break
    out: list[str] = []
    cursor = 0  # index into ``old`` of the next unread line
    hunks = [i for i, line in enumerate(diff.split("\n")) if _HUNK.match(line)]
    if not hunks:
        raise SpanError("the diff has no hunk")
    rows = diff.split("\n")
    for number, first in enumerate(hunks):
        stop = hunks[number + 1] if number + 1 < len(hunks) else len(rows)
        match = _HUNK.match(rows[first])
        assert match is not None
        start = int(match.group(1))
        want_old = int(match.group(2)) if match.group(2) is not None else 1
        want_new = int(match.group(4)) if match.group(4) is not None else 1
        begin = start - 1 if want_old else start
        if begin < cursor:
            raise SpanError("hunks overlap or are out of order")
        out.extend(old[cursor:begin])
        cursor = begin
        seen_old = seen_new = 0
        for row in rows[first + 1:stop]:
            if row.startswith("\\"):
                continue  # "\ No newline at end of file"
            if row == "" and seen_old >= want_old and seen_new >= want_new:
                continue
            tag, text = (row[:1], row[1:]) if row else (" ", "")
            if tag in " -":
                if cursor >= len(old) or old[cursor].rstrip("\r\n") != text:
                    raise SpanError("a context or removed line of the diff does not match the file")
                if tag == " ":
                    out.append(old[cursor])
                cursor += 1
                seen_old += 1
                seen_new += tag == " "
            elif tag == "+":
                out.append(text + ending)
                seen_new += 1
            else:
                raise SpanError("a diff line has no valid marker")
        if seen_old != want_old or seen_new != want_new:
            raise SpanError("a hunk does not have the line counts of its header")
    out.extend(old[cursor:])
    return "".join(out)


def changed_function(original: str, patched: str) -> str:
    """The name of the one top-level function that holds every changed line of ``patched``.

    Raises ``SpanError`` if the files are equal, or if a changed line lies outside a function, or
    in two functions, or the function is not in both files under the same name.
    """
    a, b = split_lines(original), split_lines(patched)
    if a == b:
        raise SpanError("the diff changes nothing")
    head = 0
    while head < min(len(a), len(b)) and a[head] == b[head]:
        head += 1
    tail = 0
    while tail < min(len(a), len(b)) - head and a[len(a) - 1 - tail] == b[len(b) - 1 - tail]:
        tail += 1
    first, last = head + 1, len(a) - tail  # changed 1-based lines of the original (last may be < first)
    last = max(last, first)
    owners = [node.name for node, start, end in functions(original) if start <= first and last <= end]
    if len(owners) != 1:
        raise SpanError("the diff changes lines outside one top-level function")
    name = owners[0]
    top_level_function(patched, name)  # the function is still there, once
    old_span = top_level_function(original, name)
    new_span = top_level_function(patched, name)
    if replace_span(original, name, new_span.text) != patched or old_span.text == new_span.text:
        raise SpanError("the diff changes lines outside one top-level function")
    return name


def promise_functions(original: str, diffs: Mapping[str, str]) -> dict[str, str]:
    """For each key of ``diffs`` (a promise id), the name of the one top-level function that its
    diff changes in ``original``. Nothing is typed by hand: the map is read from the diffs."""
    return {key: changed_function(original, apply_unified_diff(original, text)) for key, text in diffs.items()}
