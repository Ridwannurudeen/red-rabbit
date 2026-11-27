"""The gate interface: Gate protocol, GateContext, name rules and crash-safe runners.

Optional gate attributes, read with ``getattr`` and a default:

- ``scope``: ``"rabbit"`` (default) or ``"promise"``.
- ``starts_process``: ``True`` by default.
- ``run_group(context, rabbits) -> dict[str, GateAnswer]``: used when scope is
  ``"promise"``.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from redrabbit import containment
from redrabbit.records import AnyRabbit, CodeRabbit, GateAnswer

GATE_NAME_RE = re.compile(r"[a-z][a-z0-9-]{0,31}")

_VERDICTS = ("CAUGHT", "ESCAPED", "DID_NOT_RUN", "BLOCKED_ELSEWHERE")


@dataclass(frozen=True)
class GateContext:
    repo: Path | None = None
    base_commit: str | None = None
    worktree: Path | None = None
    guard_root: Path | None = None
    timeout: float | None = None
    seed: int = 0
    promise_texts: Mapping[str, str] = field(default_factory=dict)
    kiro_cli: str | Sequence[str] = "kiro-cli"
    hook_python: Path | str = sys.executable
    posix_shell: Path | str | None = None
    trusted_tools: tuple[str, ...] = ("read_file",)
    reviewer_model: str | None = None
    launcher_prefix: tuple[str, ...] = ()


@runtime_checkable
class Gate(Protocol):
    name: str

    def accepts(self, rabbit: AnyRabbit) -> bool: ...

    def run(self, context: GateContext, rabbit: AnyRabbit) -> GateAnswer: ...


def validate_gate_names(gates: Sequence[Gate]) -> None:
    """Raise ValueError naming the first bad or duplicate gate name."""
    seen: set[str] = set()
    for gate in gates:
        name = getattr(gate, "name", None)
        if not isinstance(name, str):
            raise ValueError(f"gate name {name!r} is not a string")
        if GATE_NAME_RE.fullmatch(name) is None:
            raise ValueError(
                f"gate name {name!r} does not match [a-z][a-z0-9-]{{0,31}}"
            )
        if name in seen:
            raise ValueError(f"duplicate gate name {name!r}")
        seen.add(name)


def did_not_run(gate: str, reason: str, **detail: Any) -> GateAnswer:
    return GateAnswer(
        verdict="DID_NOT_RUN", gate=gate, reason=reason, detail=dict(detail)
    )


def _check_answer(gate_name: str, answer: Any) -> GateAnswer:
    """Return the answer if well formed, else a DID_NOT_RUN replacement."""
    if not isinstance(answer, GateAnswer):
        return did_not_run(
            gate_name,
            f"gate returned {type(answer).__name__}, not a GateAnswer",
        )
    if answer.verdict not in _VERDICTS:
        return did_not_run(
            gate_name, f"gate returned unknown verdict {answer.verdict!r}"
        )
    if answer.gate != gate_name:
        return did_not_run(
            gate_name,
            f"gate answered as {answer.gate!r} instead of {gate_name!r}",
        )
    if answer.verdict == "DID_NOT_RUN" and not answer.reason:
        answer.reason = "gate gave no reason"
    return answer


def _crash_reason(exc: Exception) -> str:
    return f"gate crashed: {type(exc).__name__}: {exc}"


def safe_run(
    gate: Gate, context: GateContext, rabbit: AnyRabbit
) -> GateAnswer | None:
    """Run one gate on one rabbit. None means the gate does not accept it."""
    try:
        if not gate.accepts(rabbit):
            return None
        answer = gate.run(context, rabbit)
    except containment.ContainmentError:
        raise  # missing containment refuses the drill (Req 18.1); it is not a gate crash
    except Exception as exc:  # KeyboardInterrupt and SystemExit pass through
        return did_not_run(gate.name, _crash_reason(exc))
    return _check_answer(gate.name, answer)


def safe_run_group(
    gate: Gate, context: GateContext, rabbits: list[CodeRabbit]
) -> dict[str, GateAnswer]:
    """Run a promise-scoped gate once; return exactly one answer per rabbit."""
    try:
        raw = gate.run_group(context, rabbits)  # type: ignore[attr-defined]
        if not isinstance(raw, Mapping):
            raise TypeError(f"run_group returned {type(raw).__name__}")
    except containment.ContainmentError:
        raise  # missing containment refuses the drill (Req 18.1); it is not a gate crash
    except Exception as exc:
        reason = _crash_reason(exc)
        return {r.rabbit_id: did_not_run(gate.name, reason) for r in rabbits}
    result: dict[str, GateAnswer] = {}
    for r in rabbits:
        entry = raw.get(r.rabbit_id)
        if entry is None:
            result[r.rabbit_id] = did_not_run(
                gate.name,
                f"gate returned no valid answer for {r.rabbit_id}",
            )
            continue
        checked = _check_answer(gate.name, entry)
        if checked.verdict == "DID_NOT_RUN" and not isinstance(entry, GateAnswer):
            checked.reason = f"gate returned no valid answer for {r.rabbit_id}"
        result[r.rabbit_id] = checked
    return result
