"""IDE exit-code trials: loader and the pure evaluation of the IDE reading.

The IDE reading is "blocked exactly when the exit code is not 0". It stays
``not confirmed`` until five trials with five different exit codes (including
0, 1 and 2) are all recorded and each one matches that reading.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

NOT_RECORDED = "not recorded"
BLOCKED = "blocked"
NOT_BLOCKED = "not blocked"
_RESULTS = (BLOCKED, NOT_BLOCKED, NOT_RECORDED)
REQUIRED_CODES = (0, 1, 2)
TRIAL_COUNT = 5

DEFAULT_PATH = Path(__file__).resolve().parent / "data" / "ide_trials.json"


@dataclass(frozen=True)
class IdeTrialsState:
    confirmed: bool
    findings: tuple[str, ...]


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def load_ide_trials(path: str | Path | None = None) -> list[dict]:
    """Read the trials list. An unreadable or malformed file gives an empty list."""
    target = Path(path) if path is not None else DEFAULT_PATH
    try:
        with open(target, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return []
    trials = data.get("trials") if isinstance(data, dict) else None
    if not isinstance(trials, list):
        return []
    return [t for t in trials if isinstance(t, dict)]


def evaluate_ide_trials(trials: object) -> IdeTrialsState:
    """Pure. ``confirmed`` only when all rules hold; mismatches are named by exit code."""
    findings: list[str] = []
    if not isinstance(trials, (list, tuple)):
        return IdeTrialsState(False, ())
    items = [t for t in trials if isinstance(t, dict)]

    structural_ok = len(trials) == TRIAL_COUNT and len(items) == TRIAL_COUNT
    codes = [t.get("exit_code") for t in items]
    if not all(_is_int(c) for c in codes):
        structural_ok = False
    elif len(set(codes)) != len(codes) or not all(r in codes for r in REQUIRED_CODES):
        structural_ok = False
    all_recorded = True
    all_match = True
    for trial in items:
        code = trial.get("exit_code")
        result = trial.get("ide_result")
        if result not in _RESULTS or result == NOT_RECORDED:
            all_recorded = False
            continue
        if not _is_int(code):
            continue
        expected = BLOCKED if code != 0 else NOT_BLOCKED
        if result != expected:
            all_match = False
            findings.append(
                f"IDE trial with exit code {code}: the IDE result was '{result}' "
                f"but the IDE reading expects '{expected}'"
            )
    confirmed = structural_ok and all_recorded and all_match
    return IdeTrialsState(confirmed, tuple(findings))
