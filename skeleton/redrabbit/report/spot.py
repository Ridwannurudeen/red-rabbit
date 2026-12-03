"""The rounds of "spot the rabbit": parse a patch, pick a decoy. Pure given an injected blob reader.

A round shows two blocks of the same file as it reads: the hunk after the patch (the rabbit)
and an unchanged hunk of the same size (the decoy). ``build_round`` reads the file once
through ``read_blob`` and decides everything else from the rabbit id, the patch and the text.
Nothing here reads a file, starts a process or uses the clock.

Decoy rule (Requirement 11.4): a run of consecutive lines of the base file, as many as the
rabbit's after-image, that overlaps no old-side line range of any hunk of the file's patch,
that begins with a non-blank line and holds at least half (rounded up) non-blank lines. Among
the candidates in ascending order the one at ``sha256("decoy:<id>:<path>") % count`` is taken.
The option order is ``sha256("order:<id>")``, a function of the rabbit id alone.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Callable

from redrabbit.report.gitblob import plain_relative_path

MIN_LINES = 3
MAX_LINES = 40

_HUNK = re.compile(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
_DEV_NULL = "/dev/null"


@dataclass(frozen=True)
class Hunk:
    old_start: int
    old_len: int
    new_start: int
    new_len: int
    lines: tuple[tuple[str, str], ...]  # (tag, text): tag is " ", "+" or "-"

    def after(self) -> tuple[str, ...]:
        """The lines as they read after the patch: context and added lines, without a mark."""
        return tuple(text for tag, text in self.lines if tag in (" ", "+"))


@dataclass(frozen=True)
class FilePatch:
    path: str  # the new-side path
    hunks: tuple[Hunk, ...]
    old_path: str = ""  # the path in the base commit (the same as ``path`` unless renamed)


@dataclass(frozen=True)
class Round:
    rabbit_id: str
    path: str  # the path read at the base commit
    rabbit_lines: tuple[str, ...]
    decoy_lines: tuple[str, ...]
    rabbit_is_a: bool


@dataclass(frozen=True)
class Skip:
    reason: str


class _Open:
    """A file block of a patch while it is being read."""

    def __init__(self) -> None:
        self.old: str | None = None
        self.new: str | None = None
        self.new_file = False
        self.deleted = False
        self.binary = False
        self.hunks: list[Hunk] = []

    def finish(self) -> FilePatch | None:
        if self.binary or self.new_file or self.deleted or not self.hunks:
            return None
        if self.old in (None, _DEV_NULL) or self.new in (None, _DEV_NULL):
            return None
        return FilePatch(path=self.new, hunks=tuple(self.hunks), old_path=self.old)


def _side_path(text: str, prefix: str) -> str:
    """The path of a ``---`` or ``+++`` line: the part before a tab, without the ``a/`` or ``b/``."""
    value = text.split("\t", 1)[0].strip("\r")
    if value == _DEV_NULL:
        return value
    return value[len(prefix):] if value.startswith(prefix) else value


def parse_patch(patch: str) -> tuple[FilePatch, ...]:
    """The files of a unified or git-style patch, each with its hunks.

    A new file, a deleted file, a binary patch and a file with no hunk are left out. The
    ``\\ No newline at end of file`` marker is not a line of a hunk. Raises ``ValueError`` for a
    hunk header that does not parse and for a hunk that ends before the lines its header counts.
    """
    return _parse_patch(patch)[0]


def _parse_patch(patch: str) -> tuple[tuple[FilePatch, ...], dict[str, list[range]]]:
    """Selectable files and every old-side range, including unselectable file sections."""
    lines = patch.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    files: list[FilePatch] = []
    forbidden: dict[str, list[range]] = {}
    current: _Open | None = None

    def close() -> None:
        nonlocal current
        if current is not None:
            if current.old is not None:
                forbidden.setdefault(current.old, []).extend(
                    range(h.old_start - 1, h.old_start - 1 + h.old_len) for h in current.hunks
                )
            done = current.finish()
            if done is not None:
                files.append(done)
        current = None

    i = 0
    while i < len(lines):
        line = lines[i].rstrip("\r") if not lines[i].startswith((" ", "+", "-", "\\")) else lines[i]
        if line.startswith("diff --git "):
            close()
            current = _Open()
        elif line.startswith("new file mode"):
            if current is not None:
                current.new_file = True
        elif line.startswith("deleted file mode"):
            if current is not None:
                current.deleted = True
        elif line.startswith("Binary files ") or line.startswith("GIT binary patch"):
            if current is not None:
                current.binary = True
        elif line.startswith("--- "):
            old = _side_path(line[4:], "a/")
            plain_after_mode = (
                current is not None and (current.new_file or current.deleted)
                and old != _DEV_NULL and i + 1 < len(lines) and lines[i + 1].startswith("+++ ")
                and _side_path(lines[i + 1][4:], "b/") != _DEV_NULL
            )
            if current is None or current.hunks or current.binary or current.old is not None or plain_after_mode:
                close()
                current = _Open()
            current.old = old
        elif line.startswith("+++ "):
            if current is None:
                current = _Open()
            current.new = _side_path(line[4:], "b/")
        elif line.startswith("@@"):
            match = _HUNK.match(line)
            if match is None or current is None:
                raise ValueError("a hunk header does not parse")
            old_start, old_len = int(match.group(1)), 1 if match.group(2) is None else int(match.group(2))
            new_start, new_len = int(match.group(3)), 1 if match.group(4) is None else int(match.group(4))
            body: list[tuple[str, str]] = []
            seen_old = seen_new = 0
            while seen_old < old_len or seen_new < new_len:
                i += 1
                if i >= len(lines):
                    raise ValueError("a hunk ends before the lines its header counts")
                row = lines[i]
                if row.startswith("\\"):
                    continue
                tag, text = (row[0], row[1:]) if row else (" ", "")
                if tag not in (" ", "+", "-"):
                    raise ValueError("a hunk line does not start with a space, a plus or a minus")
                if tag in (" ", "-"):
                    seen_old += 1
                if tag in (" ", "+"):
                    seen_new += 1
                body.append((tag, text.rstrip("\r")))
            if seen_old != old_len or seen_new != new_len:
                raise ValueError("a hunk holds more lines than its header counts")
            current.hunks.append(Hunk(old_start, old_len, new_start, new_len, tuple(body)))
        i += 1
    close()
    return tuple(files), forbidden


def _blob_lines(blob: str) -> list[str]:
    lines = [line[:-1] if line.endswith("\r") else line for line in blob.split("\n")]
    if lines and lines[-1] == "":
        lines.pop()
    return lines


def option_order_is_a(rabbit_id: str) -> bool:
    """Whether the rabbit is option A. A function of the rabbit id alone."""
    return int(hashlib.sha256(f"order:{rabbit_id}".encode("utf-8")).hexdigest()[:2], 16) % 2 == 0


def candidates(lines: list[str], length: int, forbidden: list[range]) -> list[int]:
    """The start indices (ascending) of every window that satisfies the decoy rule."""
    size = len(lines)
    blocked = [0] * (size + 1)
    for span in forbidden:
        start, stop = max(0, span.start), min(size, span.stop)
        if span and start < stop:
            blocked[start] += 1
            blocked[stop] -= 1
    nonblank = [0] * (size + 1)
    active = covered = 0
    for i, line in enumerate(lines):
        active += blocked[i]
        blocked[i] = covered
        covered += active > 0
        nonblank[i + 1] = nonblank[i] + (line.strip() != "")
    blocked[size] = covered
    need = -(-length // 2)  # ceil(length / 2)
    found: list[int] = []
    for start in range(0, size - length + 1):
        stop = start + length
        if nonblank[start + 1] == nonblank[start]:
            continue
        if blocked[stop] != blocked[start]:
            continue
        if nonblank[stop] - nonblank[start] < need:
            continue
        found.append(start)
    return found


def build_round(rabbit_id: str, patch: str, read_blob: Callable[[str], str | None]) -> Round | Skip:
    """One round for a rabbit, or the reason that none can be built."""
    try:
        files, forbidden = _parse_patch(patch)
    except ValueError:
        return Skip("patch not readable")
    chosen: tuple[FilePatch, Hunk] | None = None
    for file in files:
        if not plain_relative_path(file.path) or not plain_relative_path(file.old_path):
            continue
        for hunk in file.hunks:
            if MIN_LINES <= len(hunk.after()) <= MAX_LINES and any(tag == "+" for tag, _ in hunk.lines):
                chosen = (file, hunk)
                break
        if chosen is not None:
            break
    if chosen is None:
        return Skip("no hunk of 3 to 40 lines")
    file, hunk = chosen
    blob = read_blob(file.old_path)
    if blob is None:
        return Skip("source file not readable")
    lines = _blob_lines(blob)
    after = hunk.after()
    options = candidates(lines, len(after), forbidden[file.old_path])
    if not options:
        return Skip("no unchanged hunk of the same size")
    pick = int(hashlib.sha256(f"decoy:{rabbit_id}:{file.old_path}".encode("utf-8")).hexdigest(), 16) % len(options)
    start = options[pick]
    decoy = tuple(lines[start:start + len(after)])
    if decoy == after:
        return Skip("the unchanged hunk reads the same as the changed one")
    return Round(rabbit_id, file.old_path, after, decoy, option_order_is_a(rabbit_id))
