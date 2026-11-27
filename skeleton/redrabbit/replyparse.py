"""Parse one agent reply into a verdict for one rabbit.

Two line forms count. The marker form is
``AGENT: red-rabbit-reviewer <rabbit_id> <CAUGHT|ESCAPED>: <reason>``. The
verdict form is ``VERDICT: PASS`` or ``VERDICT: BLOCK <path>:<line> <reason>``.
The parser is pure and fails closed: a reply that is missing, garbled or
contradictory gives no verdict. Two valid lines that state different\nverdicts are a conflict, wherever they stand in the reply.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from redrabbit.reviewer import MARKER_PREFIX, parse_markers

_VERDICT_PREFIX = "VERDICT:"
_BLOCK = re.compile(r"VERDICT: BLOCK (\S+):([0-9]+) (\S.*)")
_PASS = "VERDICT: PASS"
_PASS_REASON = "the agent passed the diff"


@dataclass(frozen=True)
class ReplyVerdict:
    """The verdict of one reply. ``verdict`` is None when the reply gave none.

    ``conflict`` is True when the reply stated verdicts that disagree.
    """

    verdict: Literal["CAUGHT", "ESCAPED"] | None
    reason: str
    form: Literal["marker", "verdict"] | None
    line: str | None
    conflict: bool = False


def _none(reason: str, line: str | None = None, conflict: bool = False) -> ReplyVerdict:
    return ReplyVerdict(None, reason, None, line, conflict)


def _verdict_line(line: str) -> tuple[Literal["CAUGHT", "ESCAPED"], str] | None:
    """The (verdict, reason) of one Verdict_Form line, or None if it is not one."""
    if line == _PASS:
        return "ESCAPED", _PASS_REASON
    match = _BLOCK.fullmatch(line)
    if match is None:
        return None
    return "CAUGHT", f"{match.group(1)}:{match.group(2)} {match.group(3)}"


def block_location(line: str | None) -> tuple[str, int, str] | None:
    """The (path, line number, reason) of a Verdict_Form BLOCK line, or None for any other line."""
    match = _BLOCK.fullmatch(line or "")
    if match is None:
        return None
    return match.group(1), int(match.group(2)), match.group(3)


def parse_reply(reply: str | None, rabbit_id: str) -> ReplyVerdict:
    """Return the verdict that ``reply`` states for ``rabbit_id``.

    Lines are split by ``str.splitlines`` (CRLF and LF alike) and stripped, so
    the same reply gives the same verdict on every platform. Every valid marker
    line and every valid VERDICT line counts, wherever it stands in the reply.
    Valid lines that state different verdicts give no verdict.
    """
    lines = [line.strip() for line in (reply or "").splitlines()]

    marker = parse_markers(reply, [rabbit_id])[rabbit_id]
    marker_ok = marker.verdict in ("CAUGHT", "ESCAPED")

    prefix = f"{MARKER_PREFIX} {rabbit_id} "
    stated: list[tuple[str, str, str]] = []  # (verdict, form, line)
    for line in lines:
        if line.startswith(prefix):
            single = parse_markers(line, [rabbit_id])[rabbit_id]
            if single.verdict in ("CAUGHT", "ESCAPED"):
                stated.append((single.verdict, "marker", line))
        elif line.startswith(_VERDICT_PREFIX):
            parsed_line = _verdict_line(line)
            if parsed_line is not None:
                stated.append((parsed_line[0], "verdict", line))

    last_verdict_line: str | None = None
    for line in lines:
        if line.startswith(_VERDICT_PREFIX):
            last_verdict_line = line

    verdict_ok = False
    verdict_value: Literal["CAUGHT", "ESCAPED"] | None = None
    verdict_reason = ""
    if last_verdict_line is not None:
        parsed_last = _verdict_line(last_verdict_line)
        if parsed_last is None:
            return _none(
                f"verdict line is garbled: {last_verdict_line}", last_verdict_line
            )
        verdict_ok = True
        verdict_value, verdict_reason = parsed_last

    values = sorted({verdict for verdict, _form, _line in stated})
    if len(values) > 1:
        first: dict[str, str] = {}
        for verdict, _form, line in stated:
            first.setdefault(verdict, line)
        named = " and ".join(f"{v} ({first[v]})" for v in values)
        return _none(f"conflicting verdicts in the reply: {named}", stated[-1][2], True)

    if marker_ok:
        return ReplyVerdict(marker.verdict, marker.reason, "marker", marker.line)
    if verdict_ok:
        return ReplyVerdict(verdict_value, verdict_reason, "verdict", last_verdict_line)
    return _none(f"verdict for {rabbit_id} is missing or garbled", marker.line)