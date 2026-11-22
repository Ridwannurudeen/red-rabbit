"""Launch-failure classifier: did kiro-cli never start a model turn?

Same rules as the Guard Drill classifier. This module imports only ``re``.
"""

from __future__ import annotations

import re

_LAUNCH_FAILURE = re.compile(
    r"failed to set agent|(?:agent|mode)\b.{0,80}\bnot found|not logged in|not signed in"
    r"|please log ?in|kiro-cli login|unknown (?:option|flag|argument)"
    r"|unexpected argument|unrecognized (?:option|argument|flag)",
    re.IGNORECASE,
)
_ERROR_LINE = re.compile(r"^\s*error:", re.IGNORECASE)


def launch_failure(exit_code: int | None, stdout: str, stderr: str) -> str | None:
    """The quoted error when kiro-cli never started a model turn, else None.

    A nonzero exit with no model output is a failed launch. So is a nonzero exit whose
    output shows an agent-not-found, login or option error, and an ``Error:`` line on
    stderr when stdout holds no model output. A session that exits 0 with model text
    ran a turn. The quoted line is cut at 300 characters and ends with the exit code.
    """
    if exit_code is None:
        return None
    lines = [ln.strip() for ln in (stderr or "").splitlines() if ln.strip()]
    no_output = not (stdout or "").strip()
    errors = [ln for ln in lines if _ERROR_LINE.match(ln)]
    if exit_code != 0:
        every = lines + [ln.strip() for ln in (stdout or "").splitlines() if ln.strip()]
        for ln in every:
            if _LAUNCH_FAILURE.search(ln):
                return f"{ln[:300]} (exit code {exit_code})"
        if no_output:
            quoted = errors[0] if errors else (lines[0] if lines else "no output")
            return f"{quoted[:300]} (exit code {exit_code}, no model output)"
        return None
    if no_output and errors:
        return f"{errors[0][:300]} (exit code 0, no model output)"
    return None
