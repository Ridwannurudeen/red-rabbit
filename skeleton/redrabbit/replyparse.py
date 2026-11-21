"""Parse one agent reply into a verdict for one rabbit.

Two line forms count. The marker form is
``AGENT: red-rabbit-reviewer <rabbit_id> <CAUGHT|ESCAPED>: <reason>``. The
verdict form is ``VERDICT: PASS`` or ``VERDICT: BLOCK <path>:<line> <reason>``.
The parser is pure and fails closed: a reply that is missing, garbled or
contradictory gives no verdict.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from redrabbit.reviewer import parse_markers

_VERDICT_PREFIX = "VERDICT:"
_BLOCK = re.compile(r"VERDICT: BLOCK (\S+):([0-9]+) (\S.*)")
_PASS = "VERDICT: PASS"
_PASS_REASON = "the agent passed the diff"


@dataclass(frozen=True)
class ReplyVerdict:
    """The verdict of one reply. ``verdict`` is None when the reply gave none."""

    verdict: Literal["CAUGHT", "ESCAPED"] | None
    reason: str
    form: Literal["marker", "verdict"] | None
    line: str | None


def _none(reason: str, line: str | None = None) -> ReplyVerdict:
    return ReplyVerdict(None, reason, None, line)


def parse_reply(reply: str | None, rabbit_id: str) -> ReplyVerdict:
    """Return the verdict that ``reply`` states for ``rabbit_id``."""
    lines = [line.strip() for line in (reply or "").splitlines()]

    marker = parse_markers(reply, [rabbit_id])[rabbit_id]
    marker_ok = marker.verdict in ("CAUGHT", "ESCAPED")

    last_verdict_line: str | None = None
    for line in lines:
        if line.startswith(_VERDICT_PREFIX):
            last_verdict_line = line

    verdict_ok = False
    verdict_value: Literal["CAUGHT", "ESCAPED"] | None = None
    verdict_reason = ""
    if last_verdict_line is not None:
        if last_verdict_line == _PASS:
            verdict_ok, verdict_value, verdict_reason = True, "ESCAPED", _PASS_REASON
        else:
            match = _BLOCK.fullmatch(last_verdict_line)
            if match is not None:
                verdict_ok, verdict_value = True, "CAUGHT"
                verdict_reason = f"{match.group(1)}:{match.group(2)} {match.group(3)}"
        if not verdict_ok:
            return _none(
                f"verdict line is garbled: {last_verdict_line}", last_verdict_line
            )

    if marker_ok and verdict_ok:
        if marker.verdict != verdict_value:
            return _none(
                "marker line and verdict line disagree", marker.line
            )
        return ReplyVerdict(marker.verdict, marker.reason, "marker", marker.line)
    if marker_ok:
        return ReplyVerdict(marker.verdict, marker.reason, "marker", marker.line)
    if verdict_ok:
        return ReplyVerdict(verdict_value, verdict_reason, "verdict", last_verdict_line)
    return _none(f"verdict for {rabbit_id} is missing or garbled", marker.line)
