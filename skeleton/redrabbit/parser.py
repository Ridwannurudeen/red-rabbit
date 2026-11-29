"""Promise parser: turns a requirements.md file into one Promise per criterion.

Two layouts are read:

* one ``## Acceptance Criteria`` section; the promise id is the ``[ID]`` label or the
  criterion number (``1``, ``AC-1``);
* Kiro's native layout: one ``#### Acceptance Criteria`` block (heading level 2 to 4) under
  each ``### Requirement N`` heading; the promise id is the ``[ID]`` label or ``N.M``
  (requirement N, criterion M), the form Kiro tasks cite in ``_Requirements: N.M_``.

A file with a ``## Acceptance Criteria`` section and no ``Requirement N`` heading is read as the\nfirst layout.
"""

from __future__ import annotations

import re
from collections.abc import Callable

from redrabbit.records import ParseResult, ParseWarning, Promise

_SECTION_RE = re.compile(r"^##[ \t]+Acceptance Criteria[ \t]*$", re.IGNORECASE)
_H2_RE = re.compile(r"^##(?!#)")
_BLOCK_RE = re.compile(r"^#{2,4}[ \t]+Acceptance Criteria[ \t]*$", re.IGNORECASE)
_HEADING_RE = re.compile(r"^(#{1,6})(?:[ \t]|$)")
_REQUIREMENT_RE = re.compile(r"^#{2,4}[ \t]+Requirement[ \t]+(\d+)\b", re.IGNORECASE)
_CRITERION_RE = re.compile(r"^(\d+)\.(?:[ \t]+(?:\*\*)?\[([^\]\r\n]+)\])?")
_CRITERION_START_RE = re.compile(r"^\d+\.(?:[ \t]|$)")
_LINE_BREAK_RE = re.compile(r"(\r\n|\r|\n)")
# Sub-headings (### ...) and horizontal rules (---) end a criterion without a warning.
_BOUNDARY_RE = re.compile(r"^(?:#{3,}(?:\s|$)|---+[ \t]*$)")
_NO_SECTION = (
    "No acceptance criteria found: expected a '## Acceptance Criteria' section, or "
    "'#### Acceptance Criteria' blocks (heading level 2 to 4) under '### Requirement N' headings"
)


def _scan(
    lines: list[str],
    endings: list[str],
    start: int,
    stop: re.Pattern[str],
    make_id: Callable[[str | None, str], str],
    result: ParseResult,
) -> int:
    """Read criteria from ``start`` until a line matches ``stop``; return that line's index."""
    current_id: str | None = None
    current_line = 0
    current_lines: list[tuple[str, str]] = []  # (line, its original line ending)
    pending_blanks: list[tuple[str, str]] = []

    def flush() -> None:
        nonlocal current_id, current_lines, pending_blanks
        if current_id is not None:
            *head, (last, _) = current_lines
            body = "".join(line + ending for line, ending in head) + last
            result.promises.append(
                Promise(id=current_id, text=body, source_line=current_line)
            )
        current_id = None
        current_lines = []
        pending_blanks = []

    index = start
    while index < len(lines):
        line = lines[index]
        number = index + 1
        if stop.match(line):
            break
        if not line.strip():
            if current_id is not None:
                pending_blanks.append((line, endings[index]))
            index += 1
            continue
        if line[0] not in " \t":
            if _BOUNDARY_RE.match(line):
                flush()
                index += 1
                continue
            match = _CRITERION_RE.match(line) if _CRITERION_START_RE.match(line) else None
            flush()
            if match:
                current_id = make_id(match.group(2), match.group(1))
                current_line = number
                current_lines = [(line, endings[index])]
            else:
                result.warnings.append(
                    ParseWarning(
                        message=f"Unparseable line in Acceptance Criteria section: {line!r}",
                        lines=[number],
                    )
                )
            index += 1
            continue
        if current_id is None:
            result.warnings.append(
                ParseWarning(
                    message=f"Indented line outside any criterion: {line!r}",
                    lines=[number],
                )
            )
            index += 1
            continue
        current_lines.extend(pending_blanks)
        pending_blanks = []
        current_lines.append((line, endings[index]))
        index += 1

    flush()
    return index


def _legacy_id(label: str | None, number: str) -> str:
    return label or number


def parse_requirements(text: str) -> ParseResult:
    """Parse the acceptance criteria of a requirements document.

    Never raises on malformed content; problems become ParseWarning entries.
    Lines are split on CRLF, CR and LF only, and ``source_line`` counts them.
    Promise text is every line of the criterion, verbatim, with the original
    line endings between lines (the final line break is not part of the text).
    """
    parts = _LINE_BREAK_RE.split(text)
    lines = parts[0::2]
    endings = parts[1::2] + [""]
    result = ParseResult()

    has_requirement_heading = any(_REQUIREMENT_RE.match(line) for line in lines)
    for index, line in enumerate(lines):
        if _SECTION_RE.match(line) and not has_requirement_heading:
            _scan(lines, endings, index + 1, _H2_RE, _legacy_id, result)
            return result

    found = False
    requirement: str | None = None
    requirement_level = 0
    index = 0
    while index < len(lines):
        line = lines[index]
        heading = _HEADING_RE.match(line)
        req = _REQUIREMENT_RE.match(line)
        if req and heading:
            requirement = req.group(1)
            requirement_level = len(heading.group(1))
        elif _BLOCK_RE.match(line):
            found = True
            if requirement is None:
                result.warnings.append(
                    ParseWarning(
                        message="Acceptance Criteria block outside any 'Requirement N' heading;"
                        " ids are bare criterion numbers",
                        lines=[index + 1],
                    )
                )

            def make_id(label: str | None, number: str, req_no: str | None = requirement) -> str:
                if label:
                    return label
                return f"{req_no}.{number}" if req_no is not None else number

            index = _scan(lines, endings, index + 1, _HEADING_RE, make_id, result)
            continue
        elif heading and len(heading.group(1)) <= requirement_level:
            requirement = None
        index += 1

    if not found:
        result.warnings.append(ParseWarning(message=_NO_SECTION, lines=[]))
        return result

    # Native ids must be unique across the file. A repeated number in the source (a typo
    # in the spec) keeps its id for the first criterion; later ones get "-2", "-3", ...
    taken = {p.id for p in result.promises}
    seen: set[str] = set()
    # Per base id, the next suffix to try. Keeps the duplicate-id dedup from rescanning
    # every already-assigned suffix for each later duplicate (quadratic in the criterion
    # count).
    next_suffix: dict[str, int] = {}
    unique: list[Promise] = []
    for promise in result.promises:
        new_id = promise.id
        if new_id in seen:
            base = new_id
            suffix = next_suffix.get(base, 2)
            while f"{base}-{suffix}" in taken or f"{base}-{suffix}" in seen:
                suffix += 1
            next_suffix[base] = suffix + 1
            new_id = f"{base}-{suffix}"
            result.warnings.append(
                ParseWarning(
                    message=f"Duplicate promise id {base!r}; this criterion is {new_id!r}",
                    lines=[promise.source_line],
                )
            )
            promise = Promise(id=new_id, text=promise.text, source_line=promise.source_line)
        seen.add(new_id)
        unique.append(promise)
    result.promises = unique
    return result