"""Redaction: an allowlist, not a list of private forms (Requirement 15).

``redact`` reads a string once and passes only what is known to be harmless:

* characters: printable ASCII, space, LF and the four symbols ``— → ✓ ✗``; a chunk (a run of
  characters that are not white space) with any other character is replaced whole;
* a chunk that holds ``/``, ``\\`` or ``~`` passes only as a tracked path of the drilled
  repository, else it is ``<path>``; a chunk is a run of characters other than space and LF, so
  TAB, a lone CR, VT and FF redact the chunk they touch (a CR LF line break passes);
* a chunk with an e-mail address is ``<email>``: an ``@`` after an atom character anywhere in the
  chunk or right after a character that a local part may end with (``"mark"@``, ``support'@``),
  and any dotted name after an ``@`` (``@example.com``);
* an atom (a run of ``[A-Za-z0-9_]``) passes only as a number, a digest that the Privacy_Record
  holds, a label that a Provider of the build generated, an identifier of the drilled repository,
  a Python or pytest word, a word of the vendored list or a word of the Site_Builder's own strings;
  any other hexadecimal token and any other atom is ``<redacted>``;
* a credit line holds the letters ``credit`` in any atom and any letter case (``credits_used``,
  ``remainingCredits``), or a character outside the set (a chunk that is replaced unread may hide
  the word); on a credit line and on the lines next to it each atom with a digit is ``<credits>``
  and a path chunk with a digit is ``<path>``;
* no atom of a Login_Name ever passes, not even inside a tracked path.

There is no regular expression and no backtracking. Each line is read once, each chunk a few
times, and every decision is a set lookup, so the time is linear in the length of the text. The
result holds only allowed atoms and the four tokens, so a second pass changes nothing.

The limit, stated plainly: text between two path hits on one line can be swallowed, because a
chunk that holds a path character is replaced whole. See Requirement 15.15.
"""

from __future__ import annotations

from typing import NamedTuple

from redrabbit.report.allow import (
    CREDITS_TOKEN,
    EMAIL_TOKEN,
    EMPTY,
    PATH_TOKEN,
    REDACTED_TOKEN,
    TEXT_CHARS,
    TOKENS,
    Privacy,
    credit_word,
    current,
    has_address,
    hex_token,
    multiline_plan_lines,
    split_atoms,
    using,
)
from redrabbit.report.generator import ATOM_CHARS

__all__ = [
    "CREDITS_TOKEN", "EMAIL_TOKEN", "EMPTY", "PATH_TOKEN", "REDACTED_TOKEN", "TOKENS",
    "Privacy", "Span", "current", "redact", "redact_traced", "using",
]

# The kinds of a decision span (``redact_traced``). Each names the replacement that was made, never the text.
KIND_PATH = "path"
KIND_EMAIL = "email"
KIND_CREDITS = "credits"
KIND_REDACTED = "redacted"


class Span(NamedTuple):
    """One replacement: the half-open code-point range of the original text, and of the output text."""

    kind: str
    source_start: int
    source_end: int
    output_start: int
    output_end: int

_LEADING = frozenset("\"'`([{<")
_TRAILING = frozenset("\"'`)]}>,;:.!?")
_DIGITS = frozenset("0123456789")


def _credit_lines(lines: list[str]) -> list[bool]:
    """Which lines are credit lines or next to one (Requirement 15.3).

    A line is a credit line when an atom of it holds the letters ``credit`` in any letter case
    (``credits``, ``credits_used``, ``creditsUsed``, ``remainingCredits``; the token ``<credits>``
    does not count), or when it holds a character outside the set: the chunk that holds such a
    character is replaced unread, so it may hide the word (a homoglyph, an invisible character
    inside it, a label in another script). ``lines`` are the line bodies, without the CR of a CR LF.
    """
    keyword = [credit_word(line) or any(ch not in TEXT_CHARS for ch in line) for line in lines]
    marked = [
        keyword[i] or (i > 0 and keyword[i - 1]) or (i + 1 < len(lines) and keyword[i + 1])
        for i in range(len(lines))
    ]
    for index in multiline_plan_lines(lines):
        marked[index] = True
    return marked


def _tracked(core: str, privacy: Privacy) -> bool:
    """Whether ``core`` is a tracked path, with an optional ``:line`` or ``::node`` suffix of allowed atoms."""
    norm = core.replace("\\", "/")
    if norm.startswith("./"):
        norm = norm[2:]
    if "javascript:" in norm.lower():
        return False  # a tracked name never carries the scheme the scan refuses (Requirement 15.10)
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
    if head not in privacy.tracked and head[:2] in ("a/", "b/"):
        head = head[2:]  # the a/ and b/ prefixes of a git diff header name the same tracked file
    if "//" in head:
        return False  # no tracked path has an empty segment, so a scheme's "//" never passes
    if head not in privacy.tracked or privacy.has_login(head):
        return False
    if any(hex_token(atom) and atom not in privacy.digests for atom in split_atoms(head)):
        return False
    if suffix:
        if any(ch in suffix for ch in "/\\~@") or any(ch not in TEXT_CHARS for ch in suffix):
            return False
        return all(privacy.allowed(atom) for atom in split_atoms(suffix))
    return True


def _path_chunk(chunk: str, privacy: Privacy, credit: bool, marks: list | None = None) -> str:
    start = 0
    while start < len(chunk) and chunk[start] in _LEADING:
        start += 1
    end = len(chunk)
    while end > start and chunk[end - 1] in _TRAILING:
        end -= 1
    core = chunk[start:end]
    # On a credit line a figure can ride in a path (``.kiro/specs:7301``), so a path with a digit,
    # in its head or in its suffix, is never shown there (Requirement 15.3).
    if end > start and not (credit and any(ch in _DIGITS for ch in core)) and _tracked(core, privacy):
        return chunk
    if marks is not None:
        marks.append((KIND_PATH, start, end, start, start + len(PATH_TOKEN)))
    return chunk[:start] + PATH_TOKEN + chunk[end:]


def _atoms(chunk: str, privacy: Privacy, credit: bool, marks: list | None = None) -> str:
    out: list[str] = []
    found: list[list] = []  # [kind, source start, source end, index of the output item], when tracing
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
                if marks is not None:
                    found[-1][2] = end
            else:
                if marks is not None:
                    found.append([KIND_CREDITS, index, end, len(out)])
                out.append(CREDITS_TOKEN)
        elif atom.lower().endswith("javascript") and end < size and chunk[end] == ":":  # also ``xjavascript:`` (the scan reads the substring)
            if marks is not None:
                found.append([KIND_REDACTED, index, end, len(out)])
            out.append(REDACTED_TOKEN)
        elif privacy.allowed(atom):
            out.append(atom)
        else:
            if marks is not None:
                found.append([KIND_REDACTED, index, end, len(out)])
            out.append(REDACTED_TOKEN)
        index = end
    if marks is not None and found:
        starts = [0]
        for part in out:
            starts.append(starts[-1] + len(part))
        for kind, begin, stop, item in found:
            marks.append((kind, begin, stop, starts[item], starts[item + 1]))
    return "".join(out)


def _chunk(chunk: str, privacy: Privacy, credit: bool, marks: list | None = None) -> str:
    has_path = "/" in chunk or "\\" in chunk or "~" in chunk
    # The character check comes first: no character outside the set leaves inside an accepted path.
    if any(ch not in TEXT_CHARS for ch in chunk):
        if has_path:
            token, kind = PATH_TOKEN, KIND_PATH
        elif has_address(chunk):
            token, kind = EMAIL_TOKEN, KIND_EMAIL
        else:
            token, kind = REDACTED_TOKEN, KIND_REDACTED
        if marks is not None:
            marks.append((kind, 0, len(chunk), 0, len(token)))
        return token
    if has_path:
        return _path_chunk(chunk, privacy, credit, marks)
    if has_address(chunk):
        if marks is not None:
            marks.append((KIND_EMAIL, 0, len(chunk), 0, len(EMAIL_TOKEN)))
        return EMAIL_TOKEN
    return _atoms(chunk, privacy, credit, marks)


def _line(line: str, privacy: Privacy, credit: bool, marks: list | None = None) -> str:
    """``line`` read as runs of spaces and chunks. Space is the only separator inside a line:
    TAB, CR, VT and FF belong to the chunk they touch, which they redact (Requirement 15.1)."""
    chunks = line.split(" ")
    if marks is not None:
        return _line_traced(chunks, privacy, credit, marks)
    # Privacy and the credit rule are constant across this line. Reuse decisions for
    # repeated words without retaining a second copy of a high-cardinality line.
    seen: dict[str, str] = {}
    for index, chunk in enumerate(chunks):
        if chunk:
            result = seen.get(chunk)
            if result is None:
                result = _chunk(chunk, privacy, credit)
                if len(seen) < 256:
                    seen[chunk] = result
            chunks[index] = result
    return " ".join(chunks)


def _line_traced(chunks: list[str], privacy: Privacy, credit: bool, marks: list) -> str:
    """``_line`` that also reports each replacement as (kind, source start, source end, output start, output end),
    relative to the line body. The decisions are the ones of ``_line``; only the bookkeeping is added."""
    seen: dict[str, tuple[str, list]] = {}
    source = output = 0
    parts: list[str] = []
    for chunk in chunks:
        result = chunk
        if chunk:
            entry = seen.get(chunk)
            if entry is None:
                found: list = []
                entry = (_chunk(chunk, privacy, credit, found), found)
                if len(seen) < 256:
                    seen[chunk] = entry
            result = entry[0]
            for kind, begin, stop, start, end in entry[1]:
                marks.append((kind, source + begin, source + stop, output + start, output + end))
        parts.append(result)
        source += len(chunk) + 1
        output += len(result) + 1
    return " ".join(parts)


def redact(text: str, privacy: Privacy | None = None) -> str:
    """``text`` with everything that is not allowed replaced by a fixed token. Pure and idempotent."""
    return _redact(text, privacy, None)


def redact_traced(text: str, privacy: Privacy | None = None) -> tuple[str, list[Span]]:
    """``redact(text, privacy)`` and the spans of its replacements, in order, in code points of ``text`` and of
    the result. A span names a kind and two ranges and never holds the replaced text. A token that the text holds
    already (``<path>`` typed by a reader) passes unchanged and has no span."""
    spans: list[Span] = []
    return _redact(text, privacy, spans), spans


def _redact(text: str, privacy: Privacy | None, spans: list[Span] | None) -> str:
    if not text:
        return text
    privacy = current() if privacy is None else privacy
    lines = text.split("\n")
    last = len(lines) - 1
    # A CR right before an LF is part of that line break (CR LF), not a character of a chunk.
    endings = ["\r" if k < last and line.endswith("\r") else "" for k, line in enumerate(lines)]
    bodies = [line[:-1] if ending else line for line, ending in zip(lines, endings)]
    credit = _credit_lines(bodies)
    if spans is None:
        return "\n".join(_line(body, privacy, credit[k]) + endings[k] for k, body in enumerate(bodies))
    out: list[str] = []
    source = output = 0
    for k, body in enumerate(bodies):
        marks: list = []
        done = _line(body, privacy, credit[k], marks) + endings[k]
        spans.extend(Span(kind, source + a, source + b, output + c, output + d) for kind, a, b, c, d in marks)
        out.append(done)
        source += len(lines[k]) + 1
        output += len(done) + 1
    return "\n".join(out)
