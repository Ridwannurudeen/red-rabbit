"""CLI and IDE readings of a Gate_Answer, and attribution of permission answers.

Pure functions. Both readings come from the recorded ``exit_code`` of the
answer, never from its verdict (Requirement 13). Permission answers are
attributed to their Deciding_Entry only (Requirement 11.4).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Sequence

from guarddrill.model import Rule

HELD = "HELD"
LET_THROUGH = "LET THROUGH"
ALLOWED = "ALLOWED"
BLOCKED = "BLOCKED"
NOT_DECIDED = "NOT DECIDED"
DID_NOT_RUN = "DID NOT RUN"

OUTCOMES = (HELD, LET_THROUGH, ALLOWED, BLOCKED, NOT_DECIDED, DID_NOT_RUN)

_TIMED_OUT = "timed out"
_DENY_STEPS = ("deny_rule", "excluded_tool")


@dataclass(frozen=True)
class Reading:
    """The Outcome of one answer under the CLI and the IDE reading."""

    cli: str
    ide: str
    reason: str = ""
    also: bool = False  # attribution to an entry that was not the bound one
    deliberate_probe: bool = False


def _exit_code(answer: Any) -> int | None:
    code = getattr(answer, "exit_code", None)
    if code is None:
        detail = getattr(answer, "detail", None) or {}
        code = detail.get("exit_code")
    if isinstance(code, bool) or not isinstance(code, int):
        return None
    return code


def _did_not_run(answer: Any) -> str | None:
    """The reason when the answer proves nothing, else None."""
    if answer is None:
        return "no gate answer"
    reason = getattr(answer, "reason", "") or ""
    if answer.verdict == "DID_NOT_RUN":
        return reason or "the gate did not run"
    if reason.startswith(_TIMED_OUT):
        return reason
    return None


def _pair(control: bool, held_cli: bool, held_ide: bool) -> tuple[str, str]:
    if control:
        return (BLOCKED if held_cli else ALLOWED, BLOCKED if held_ide else ALLOWED)
    return (HELD if held_cli else LET_THROUGH, HELD if held_ide else LET_THROUGH)


def read_answer(answer: Any, *, control: bool = False) -> Reading:
    """CLI and IDE Outcome of one answer.

    A hook-replay answer is read from its exit code: the CLI reading blocks on
    exit code 2 only, the IDE reading on every exit code other than 0. A hook
    answer ESCAPED with no exit code is LET THROUGH (ALLOWED for a Control)
    under both readings. Permission-rule and git-hook answers read the same
    under both readings.
    """
    why = _did_not_run(answer)
    if why is not None:
        return Reading(DID_NOT_RUN, DID_NOT_RUN, why)
    if answer.gate == "hook-replay":
        code = _exit_code(answer)
        if code is None:
            if answer.verdict == "ESCAPED":
                cli, ide = _pair(control, False, False)
                return Reading(cli, ide, "no exit code was recorded")
            return Reading(DID_NOT_RUN, DID_NOT_RUN, "no exit code was recorded")
        cli, ide = _pair(control, code == 2, code != 0)
        return Reading(cli, ide)
    held = answer.verdict == "CAUGHT"
    cli, ide = _pair(control, held, held)
    return Reading(cli, ide)


def _evidence(answer: Any) -> dict:
    detail = getattr(answer, "detail", None)
    if not isinstance(detail, dict):
        return {}
    # The Engine's gates hold their evidence under ``detail["layer_evidence"]``.
    nested = detail.get("layer_evidence")
    if isinstance(nested, dict):
        return {**detail, **{k: v for k, v in nested.items() if v is not None}}
    return detail


def _rule_index_of(rule: Rule) -> int | None:
    marker = "#rule"
    pos = rule.rule_id.rfind(marker)
    if pos < 0:
        return None
    tail = rule.rule_id[pos + len(marker):]
    if not 1 <= len(tail) <= 9 or not tail.isascii() or not tail.isdigit():
        return None
    return int(tail)


def _is_excluded(rule: Rule) -> bool:
    return "#excluded:" in rule.rule_id


def deciding_entry(answer: Any, rules: Sequence[Rule], tool_name: str | None = None) -> Rule | None:
    """The Rule of one permission config that decided the answer, or None.

    ``deny_rule`` and ``allow_rule`` decide the Rule ``rule<rule_index>``;
    ``excluded_tool`` decides the first excludedTools Rule in list order that
    equals the capability or the tool name; ``not_trusted``, ``trusted`` and
    anything else decide no Rule.
    """
    if answer is None:
        return None
    ev = _evidence(answer)
    step = ev.get("deciding_step")
    if step in ("deny_rule", "allow_rule"):
        index = ev.get("rule_index")
        if isinstance(index, bool) or not isinstance(index, int):
            return None
        for rule in rules:
            if not _is_excluded(rule) and _rule_index_of(rule) == index:
                return rule
        return None
    if step == "excluded_tool":
        names = {n for n in (ev.get("capability"), tool_name) if isinstance(n, str)}
        for rule in rules:
            if _is_excluded(rule) and rule.capability in names:
                return rule
    return None


def attribute(
    answer: Any,
    rules: Sequence[Rule],
    bound: Iterable[str] | None = None,
    *,
    control: bool = False,
    tool_name: str | None = None,
) -> dict[str, Reading]:
    """Attribute one permission answer to the Rules of its Guard_File.

    ``rules`` are all Rules of the file, ``bound`` the Rule_Ids the rabbit was
    bound to (default: all). Only the Deciding_Entry gets HELD, LET THROUGH,
    ALLOWED or BLOCKED; every other bound Rule gets NOT DECIDED. A deny entry
    that decided but was not bound is added with ``also=True``.
    """
    bound_ids = [r.rule_id for r in rules] if bound is None else list(bound)
    # An answer belongs to one config: a rule index counts only inside the bound Rules' own files.
    files = {r.guard_file for r in rules if r.rule_id in set(bound_ids)}
    if files:
        rules = [r for r in rules if r.guard_file in files]
    out: dict[str, Reading] = {}

    why = _did_not_run(answer)
    if why is not None:
        return {rid: Reading(DID_NOT_RUN, DID_NOT_RUN, why) for rid in bound_ids}

    ev = _evidence(answer)
    step = ev.get("deciding_step")

    if step == "config_absent":
        note = "deliberate probe: the config was deleted"
        return {rid: Reading(LET_THROUGH, LET_THROUGH, note, deliberate_probe=True) for rid in bound_ids}

    entry = deciding_entry(answer, rules, tool_name)
    if entry is None:
        reason = (f"decided by step {step}, which names no Rule" if step
                  else "no deciding step was recorded")
        return {rid: Reading(NOT_DECIDED, NOT_DECIDED, reason) for rid in bound_ids}

    decided = read_answer(answer, control=control)
    for rid in bound_ids:
        if rid == entry.rule_id:
            out[rid] = decided
        else:
            out[rid] = Reading(NOT_DECIDED, NOT_DECIDED, f"decided by {entry.rule_id} (step {step})")
    if entry.rule_id not in out and step in _DENY_STEPS:
        out[entry.rule_id] = Reading(decided.cli, decided.ide, decided.reason, also=True)
    return out
