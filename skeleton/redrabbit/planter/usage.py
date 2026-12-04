"""The Credit_Reading: run ``kiro-cli chat --no-interactive --trust-workspace /usage``.

The reading holds the shown text (cut at 500 characters) and a ``figures`` mapping from a
name to ``(used, total)`` credits. ``read_usage`` runs under the same containment as a
session and never raises: any failure is a reading with a reason (Requirement 14.3).
"""

from __future__ import annotations

import os
import re
import shutil
import tempfile
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from redrabbit import containment, launchfail, live, procguard
from redrabbit.gateenv import build_gate_env, pin_cwd

__all__ = [
    "TEXT_CHARS", "USAGE_ARGS", "USAGE_TIMEOUT", "CreditReading",
    "credits_used", "parse_credits", "read_usage",
]

USAGE_ARGS = ("chat", "--no-interactive", "--trust-workspace", "/usage")
USAGE_TIMEOUT = 60
TEXT_CHARS = 500
REASON_CHARS = 300

_ANSI = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b\[[0-?]*[ -/]*[@-~]|\x1b[@-Z\\-_]")
_NUM = r"\d[\d,]*(?:\.\d+)?"
_NAMED = re.compile(
    rf"^\s*(?P<name>[^:\r\n]+?)\s*:\s*(?P<used>{_NUM})\s*/\s*(?P<total>{_NUM})\s+credits used\b",
    re.IGNORECASE,
)
_PLAN = re.compile(rf"^\s*Credits \(\s*(?P<used>{_NUM})\s+of\s+(?P<total>{_NUM})\b")


@dataclass(frozen=True)
class CreditReading:
    """A reading. ``reason`` is non-empty when the reading is null (it could not be read)."""

    text: str
    figures: Mapping[str, tuple[float, float]] = field(default_factory=dict)
    reason: str = ""

    @property
    def is_null(self) -> bool:
        return bool(self.reason)


def strip_ansi(text: str) -> str:
    return _ANSI.sub("", text or "")


def _number(raw: str) -> float:
    return float(raw.replace(",", ""))


def parse_credits(text: str) -> dict[str, tuple[float, float]]:
    """Named ``(used, total)`` figures of a ``/usage`` text; empty when none are found."""
    figures: dict[str, tuple[float, float]] = {}
    for line in strip_ansi(text).splitlines():
        plan = _PLAN.match(line)
        if plan is not None:
            figures["plan"] = (_number(plan["used"]), _number(plan["total"]))
            continue
        named = _NAMED.match(line)
        if named is not None:
            figures[named["name"].strip()] = (_number(named["used"]), _number(named["total"]))
    return figures


def credits_used(
    before: CreditReading | None, after: CreditReading | None
) -> tuple[dict[str, float], float | None]:
    """Per-name differences (after minus before) and their sum.

    The sum is ``None`` when a reading is missing or null, when a name is missing from
    either reading, or when any difference is negative.
    """
    if before is None or after is None or before.is_null or after.is_null:
        return {}, None
    diffs = {
        name: after.figures[name][0] - before.figures[name][0]
        for name in before.figures if name in after.figures
    }
    missing = set(before.figures) ^ set(after.figures)
    if not diffs or missing or any(d < 0 for d in diffs.values()):
        return diffs, None
    return diffs, sum(diffs.values())


def _null(text: str, reason: str) -> CreditReading:
    return CreditReading(text=text[:TEXT_CHARS], figures={}, reason=reason[:REASON_CHARS])


def read_usage(
    repo: Path, kiro_cli: Sequence[str], timeout: float = USAGE_TIMEOUT
) -> CreditReading:
    """Read ``/usage`` under the containment of a session. Never raises."""
    repo = Path(repo)
    try:
        containment.verify(repo)
    except containment.ContainmentError as exc:
        return _null("", f"containment check failed: {exc}")
    except Exception as exc:  # noqa: BLE001 - a reading never stops the run
        return _null("", f"containment check failed: {type(exc).__name__}: {exc}")
    entry_id = f"plant-usage-{uuid.uuid4().hex[:8]}"
    folder = Path(tempfile.mkdtemp(prefix="rr-usage-"))
    env_scratch = Path(tempfile.mkdtemp(prefix="rr-usage-env-"))
    registered = False
    try:
        if live.read_live(repo).state == "empty":
            live.snapshot_baseline(repo)
        live.register(repo, entry_id, folder)
        registered = True
        env = build_gate_env(os.environ, env_scratch)
        pin_cwd(env, folder)
        cmd = [*kiro_cli, *USAGE_ARGS]
        try:
            with procguard.exclusive_run(os.environ):
                proc = procguard.require_started(cmd, procguard.run_contained(cmd, folder, env, timeout))
        except (OSError, ValueError) as exc:  # ContainError is an OSError; a start never confirmed too
            return _null("", f"the usage command could not run: {type(exc).__name__}: {exc}")
        if proc is None:
            return _null("", f"the usage command timed out after {timeout:g} seconds")
        stdout, stderr = proc.stdout or "", proc.stderr or ""
        shown = strip_ansi(stdout)
        quote = launchfail.launch_failure(proc.returncode, stdout, stderr)
        if quote is not None:
            return _null(shown, f"the usage command failed to launch: {quote}")
        figures = parse_credits(stdout)
        if not figures:
            return _null(shown, "the usage text holds no credit figure")
        return CreditReading(text=shown[:TEXT_CHARS], figures=figures, reason="")
    except Exception as exc:  # noqa: BLE001 - a reading never stops the run
        return _null("", f"the usage reading failed: {type(exc).__name__}: {exc}")
    finally:
        if registered:
            try:
                live.unregister(repo, entry_id)
                if live.read_live(repo).state == "empty":
                    live.clear_baseline(repo)
            except Exception:  # noqa: BLE001
                pass
        shutil.rmtree(folder, ignore_errors=True)
        shutil.rmtree(env_scratch, ignore_errors=True)
