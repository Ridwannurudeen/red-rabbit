"""Redaction: an allowlist, not a list of private forms (Requirement 15).

``redact`` reads a string once and passes only what is known to be harmless:

* characters: printable ASCII, white space and the four symbols ``— → ✓ ✗``; a chunk (a run of
  characters that are not white space) with any other character is replaced whole;
* a chunk that holds ``/``, ``\\`` or ``~`` passes only as a tracked path of the drilled
  repository, else it is ``<path>``; a chunk with an ``@`` after a letter or digit is ``<email>``;
* an atom (a run of ``[A-Za-z0-9_]``) passes only as a number, a digest, an identifier of the
  drilled repository, a Python or pytest word, a word of the vendored list or a word of the
  Site_Builder's own strings; anything else is ``<redacted>``;
* digits on a line that holds ``credit`` or ``credits``, and on the lines next to it, are
  ``<credits>``;
* no atom of a Login_Name ever passes, not even inside a tracked path.

There is no regular expression and no backtracking. Each line is read once, each chunk a few
times, and every decision is a set lookup, so the time is linear in the length of the text. The
result holds only allowed atoms and the four tokens, so a second pass changes nothing.

The limit, stated plainly: text between two path hits on one line can be swallowed, because a
chunk that holds a path character is replaced whole. See Requirement 15.15.
"""

from __future__ import annotations

from redrabbit.report.allow import (
    CREDITS_TOKEN,
    EMAIL_TOKEN,
    EMPTY,
    PATH_TOKEN,
    REDACTED_TOKEN,
    TEXT_CHARS,
    TOKENS,
    WHITESPACE,
    Privacy,
    atom_spans,
    current,
    split_atoms,
    using,
)
from redrabbit.report.generator import ATOM_CHARS

__all__ = [
    "CREDITS_TOKEN", "EMAIL_TOKEN", "EMPTY", "PATH_TOKEN", "REDACTED_TOKEN", "TOKENS",
    "Privacy", "current", "redact", "using",
]

_LEADING = frozenset("\"'`([{<")
_TRAILING = frozenset("\"'`)]}>,;:.!?")
_EMAIL_BEFORE = ATOM_CHARS | frozenset(".+%-")
_DIGITS = frozenset("0123456789")
_KEYWORDS = ("credit", "credits")


def _credit_lines(lines: list[str]) -> list[bool]:
    """Which lines are credit lines or next to one (Requirement 15.3)."""
    keyword = [False] * len(lines)
    for index, line in enumerate(lines):
        if "credit" not in line.lower():
            continue
        for start, end, wrapped in atom_spans(line):
            if not wrapped and line[start:end].lower() in _KEYWORDS:
                keyword[index] = True
                break
    return [
        keyword[i] or (i > 0 and keyword[i - 1]) or (i + 1 < len(lines) and keyword[i + 1])
        for i in range(len(lines))
    ]


def _tracked(core: str, privacy: Privacy) -> bool:
    """Whether ``core`` is a tracked path, with an optional ``:line`` or ``::node`` suffix of allowed atoms."""
    norm = core.replace("\\", "/")
    if norm.startswith("./"):
        norm = norm[2:]
    cut = norm.find("::")
    if cut < 0:
        cut = len(norm)
    position = norm.find(":")
    while 0 <= position < cut:
        if position + 1 < len(norm) and norm[position + 1] in _DIGITS:
            cut = position
            break
        position = norm.find(":", position + 1)
    head, suffix = norm[:cut], norm[cut:]
    if head not in privacy.tracked or privacy.has_login(head):
        return False
    if suffix:
        if any(ch in suffix for ch in "/\\~@") or any(ch not in TEXT_CHARS for ch in suffix):
            return False
        return all(privacy.allowed(atom) for atom in split_atoms(suffix))
    return True


def _path_chunk(chunk: str, privacy: Privacy) -> str:
    start = 0
    while start < len(chunk) and chunk[start] in _LEADING:
        start += 1
    end = len(chunk)
    while end > start and chunk[end - 1] in _TRAILING:
        end -= 1
    if end > start and _tracked(chunk[start:end], privacy):
        return chunk
    return chunk[:start] + PATH_TOKEN + chunk[end:]


def _has_email_at(chunk: str) -> bool:
    at = chunk.find("@")
    while at >= 0:
        if at > 0 and chunk[at - 1] in _EMAIL_BEFORE:
            return True
        at = chunk.find("@", at + 1)
    return False


def _atoms(chunk: str, privacy: Privacy, credit: bool) -> str:
    out: list[str] = []
    size = len(chunk)
    index = 0
    while index < size:
        ch = chunk[index]
        if ch not in ATOM_CHARS:
            out.append(ch)
            index += 1
            continue
        end = index
        while end < size and chunk[end] in ATOM_CHARS:
            end += 1
        atom = chunk[index:end]
        wrapped = index > 0 and end < size and chunk[index - 1] == "<" and chunk[end] == ">" and atom in (
            "redacted", "path", "email", "credits"
        )
        if wrapped:
            out.append(atom)
        elif credit and any(c in _DIGITS for c in atom):
            if len(out) >= 2 and out[-1] in (".", ",") and out[-2] == CREDITS_TOKEN:
                out.pop()  # a figure that "." or "," joins is one <credits>
            else:
                out.append(CREDITS_TOKEN)
        elif atom.lower() == "javascript" and end < size and chunk[end] == ":":
            out.append(REDACTED_TOKEN)
        elif privacy.allowed(atom):
            out.append(atom)
        else:
            out.append(REDACTED_TOKEN)
        index = end
    return "".join(out)


def _chunk(chunk: str, privacy: Privacy, credit: bool) -> str:
    if "/" in chunk or "\\" in chunk or "~" in chunk:
        return _path_chunk(chunk, privacy)
    if "@" in chunk and _has_email_at(chunk):
        return EMAIL_TOKEN
    if not (chunk.isascii() and chunk.isprintable()) and any(ch not in TEXT_CHARS for ch in chunk):
        return REDACTED_TOKEN
    return _atoms(chunk, privacy, credit)


def _line(line: str, privacy: Privacy, credit: bool) -> str:
    out: list[str] = []
    size = len(line)
    index = 0
    while index < size:
        end = index
        if line[index] in WHITESPACE:
            while end < size and line[end] in WHITESPACE:
                end += 1
            out.append(line[index:end])
        else:
            while end < size and line[end] not in WHITESPACE:
                end += 1
            out.append(_chunk(line[index:end], privacy, credit))
        index = end
    return "".join(out)


def redact(text: str, privacy: Privacy | None = None) -> str:
    """``text`` with everything that is not allowed replaced by a fixed token. Pure and idempotent."""
    if not text:
        return text
    privacy = current() if privacy is None else privacy
    lines = text.split("\n")
    credit = _credit_lines(lines)
    return "\n".join(_line(line, privacy, credit[k]) for k, line in enumerate(lines))
