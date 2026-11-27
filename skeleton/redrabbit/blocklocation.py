"""Where a reviewer's block points, checked against the rabbit's own change.

A ``VERDICT: BLOCK <path>:<line> <reason>`` reply is credited only when ``path``
is a file the rabbit's diff changes and ``line`` lies in a new-side hunk range of
that file, widened by ``TOLERANCE`` lines either side. Pure: it reads no file,
environment or git state, apart from the platform name that picks the casing rule.
"""

from __future__ import annotations

import posixpath
import re
import sys
from pathlib import Path, PureWindowsPath

TOLERANCE = 3

_HUNK = re.compile(r"@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
_DEV_NULL = "/dev/null"


_ESCAPES = {
    "a": 7, "b": 8, "t": 9, "n": 10, "v": 11, "f": 12, "r": 13,
    '"': 34, "\\": 92,
}  # fmt: skip


def _unquote(body: str) -> str:
    """Decode the inside of a git C-style quoted path: ``\\t``, ``\\"``, ``\\303`` and so on.

    Git writes every non-ASCII byte as a 3-digit octal escape, so the bytes are
    collected first and decoded as UTF-8 together. A byte that is not valid UTF-8 is kept
    as a lone surrogate (``surrogateescape``), so it never equals a real U+FFFD name.
    An octal escape above 255 is not a byte and raises ``ValueError``.
    """
    out = bytearray()
    i = 0
    while i < len(body):
        ch = body[i]
        if ch != "\\" or i + 1 >= len(body):
            out += ch.encode("utf-8", errors="surrogateescape")
            i += 1
            continue
        nxt = body[i + 1]
        if nxt in "01234567":
            digits = body[i + 1 : i + 4]
            if len(digits) == 3 and all(d in "01234567" for d in digits):
                value = int(digits, 8)
                if value > 0xFF:
                    raise ValueError(f"octal escape \\{digits} is not a byte")
                out.append(value)
                i += 4
                continue
        if nxt in _ESCAPES:
            out.append(_ESCAPES[nxt])
        else:
            out += ("\\" + nxt).encode("utf-8", errors="surrogateescape")
        i += 2
    return out.decode("utf-8", errors="surrogateescape")


def _diff_path(text: str) -> str | None:
    """The path of a ``---`` or ``+++`` header, or None for /dev/null."""
    text = text.rstrip("\r")
    if text.startswith('"'):
        end = text.rfind('"')
        text = _unquote(text[1:end]) if end > 0 else text
    else:
        text = text.split("\t", 1)[0]
    if text == _DEV_NULL:
        return None
    if text[:2] in ("a/", "b/"):
        text = text[2:]
    return text

def normalise_path(
    path: str,
    *,
    root: Path | str | None = None,
    case_insensitive: bool | None = None,
) -> str | None:
    """Forward slashes, relative to the repository root, no ``.`` or ``..`` segments.

    Casing is folded on Windows only (``case_insensitive`` overrides). Returns None
    for a path that leaves the repository root or is empty.
    """
    text = path.replace("\\", "/")
    if root is not None and (text.startswith("/") or PureWindowsPath(path).drive):
        base = str(root).replace("\\", "/").rstrip("/")
        fold = sys.platform == "win32" if case_insensitive is None else case_insensitive
        head = text[: len(base) + 1]
        same = head.casefold() == (base + "/").casefold() if fold else head == base + "/"
        if same:
            text = text[len(base) + 1 :]
    clean = posixpath.normpath(text) if text else ""
    if clean in ("", ".") or clean.startswith("../") or clean == ".." or clean.startswith("/"):
        return None
    if case_insensitive is None:
        case_insensitive = sys.platform == "win32"
    return clean.casefold() if case_insensitive else clean


def changed_ranges(patch: str) -> list[tuple[str, int, int]]:
    """Every new-side hunk range of ``patch`` as ``(path, first, last)``, unwidened.

    A pure deletion (new count 0) is the single line ``newStart``. A deleted file is
    named by its old path. Paths are as the diff writes them, without the a/ b/ prefix.
    """
    ranges: list[tuple[str, int, int]] = []
    old_path: str | None = None
    current: str | None = None
    left_old = left_new = 0  # lines the open hunk still owes; its body may look like a header
    for line in patch.splitlines():
        if line.startswith("diff --git "):
            old_path = current = None
            left_old = left_new = 0
            continue
        match = _HUNK.match(line)
        if match is not None:
            left_old = 1 if match.group(1) is None else int(match.group(1))
            left_new = 1 if match.group(3) is None else int(match.group(3))
            if current is not None:
                start = int(match.group(2))
                ranges.append((current, start, start + max(left_new, 1) - 1))
            continue
        if left_old or left_new:
            if line.startswith("-") and left_old:
                left_old -= 1
                continue
            if line.startswith("+") and left_new:
                left_new -= 1
                continue
            if line.startswith(" ") and left_old and left_new:
                left_old -= 1
                left_new -= 1
                continue
        if line.startswith("--- "):
            try:
                old_path = current = _diff_path(line[4:])
            except ValueError:
                old_path = current = None
        elif line.startswith("+++ "):
            try:
                new_path = _diff_path(line[4:])
            except ValueError:
                current = None  # unreadable name: credit nothing, not the old path
                continue
            current = new_path if new_path is not None else old_path
    return ranges

def block_hits_change(
    patch: str,
    path: str,
    line: int,
    *,
    root: Path | str | None = None,
    case_insensitive: bool | None = None,
) -> bool:
    """True when ``path:line`` lies in a changed hunk of ``patch``, within the tolerance."""
    wanted = normalise_path(path, root=root, case_insensitive=case_insensitive)
    if wanted is None:
        return False
    for changed, first, last in changed_ranges(patch):
        if normalise_path(changed, case_insensitive=case_insensitive) != wanted:
            continue
        if first - TOLERANCE <= line <= last + TOLERANCE:
            return True
    return False
