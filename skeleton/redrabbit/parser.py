"""Promise parser: turns a requirements.md file into one Promise per criterion."""

from __future__ import annotations

import re

from redrabbit.records import ParseResult, ParseWarning, Promise

_SECTION_RE = re.compile(r"^##[ \t]+Acceptance Criteria[ \t]*$", re.IGNORECASE)
_H2_RE = re.compile(r"^##(?!#)")
_CRITERION_RE = re.compile(r"^(\d+)\.(?:[ \t]+(?:\*\*)?\[([^\]\r\n]+)\])?")
_CRITERION_START_RE = re.compile(r"^\d+\.(?:[ \t]|$)")


def parse_requirements(text: str) -> ParseResult:
    """Parse the Acceptance Criteria section of a requirements document.

    Never raises on malformed content; problems become ParseWarning entries.
    Promise text is every line of the criterion, verbatim, joined by newlines.
    """
    lines = text.splitlines()
    result = ParseResult()

    start = None
    for index, line in enumerate(lines):
        if _SECTION_RE.match(line):
            start = index + 1
            break
    if start is None:
        result.warnings.append(
            ParseWarning(message="No '## Acceptance Criteria' section found", lines=[])
        )
        return result

    current_id: str | None = None
    current_line = 0
    current_lines: list[str] = []
    pending_blanks: list[str] = []

    def flush() -> None:
        nonlocal current_id, current_lines, pending_blanks
        if current_id is not None:
            result.promises.append(
                Promise(id=current_id, text="\n".join(current_lines), source_line=current_line)
            )
        current_id = None
        current_lines = []
        pending_blanks = []

    for index in range(start, len(lines)):
        line = lines[index]
        number = index + 1
        if _H2_RE.match(line):
            break
        if not line.strip():
            if current_id is not None:
                pending_blanks.append(line)
            continue
        if line[0] not in " \t":
            match = _CRITERION_RE.match(line) if _CRITERION_START_RE.match(line) else None
            flush()
            if match:
                current_id = match.group(2) or match.group(1)
                current_line = number
                current_lines = [line]
            else:
                result.warnings.append(
                    ParseWarning(
                        message=f"Unparseable line in Acceptance Criteria section: {line!r}",
                        lines=[number],
                    )
                )
            continue
        if current_id is None:
            result.warnings.append(
                ParseWarning(
                    message=f"Indented line outside any criterion: {line!r}",
                    lines=[number],
                )
            )
            continue
        current_lines.extend(pending_blanks)
        pending_blanks = []
        current_lines.append(line)

    flush()
    return result
