"""Proof results, the hole state function and the proof scheduler (pure).

``hole_state`` is the only place that decides CLOSED. It is total and deterministic, reads
nothing but its argument, and has no input for an Unselected_Hole (a hole that ``--promise``
did not select is ``NOT RUN`` and is fixed by the pipeline, never judged here).

``next_step`` fixes the order of the four proofs: base, escape, fresh, collateral, stop.

Imports only the standard library. ``GateRunRecord`` is named for typing only.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, NamedTuple

if TYPE_CHECKING:  # pragma: no cover - names for annotations only
    from redrabbit.hardener.gateruns import GateRunRecord

__all__ = [
    "CAUSES", "FAILING_ORDER", "PROOFS", "PROOF_RESULTS", "HoleFacts", "ProofResult",
    "WorktreeIso", "hole_state", "next_step",
]

PROOFS = ("base", "escape", "fresh", "collateral")
FAILING_ORDER = ("hardener session", "attempt check", "base", "escape", "fresh", "collateral")
PROOF_RESULTS = ("passed", "failed", "did not run")
CAUSES = ("", "cascade", "unavailable", "isolation", "error")

# A required worktree that is not enforced is charged to the proof it served. The agent and the
# apply-check worktrees serve the session and the attempt check.
_ROLE_TO_FAILING = {
    "agent": "hardener session",
    "apply-check": "attempt check",
    "base": "base",
    "escape": "escape",
    "fresh": "fresh",
    "collateral": "collateral",
}


@dataclass(frozen=True)
class ProofResult:
    """The answer of one proof. ``cause`` is set only for ``did not run``."""

    result: Literal["passed", "failed", "did not run"]
    reason: str
    cause: Literal["", "cascade", "unavailable", "isolation", "error"] = ""
    runs: tuple[GateRunRecord, ...] = ()

    def __post_init__(self) -> None:
        if self.result not in PROOF_RESULTS:
            raise ValueError(f"unknown proof result: {self.result!r}")
        if self.cause not in CAUSES:
            raise ValueError(f"unknown proof cause: {self.cause!r}")
        if self.cause and self.result != "did not run":
            raise ValueError("a cause is only valid for the result 'did not run'")


class WorktreeIso(NamedTuple):
    """One worktree's role, requirement and effective isolation result for judging a proof."""

    role: str
    required: bool
    result: str

    @classmethod
    def from_evidence(cls, role: str, required: bool, result: str, self_test: str, canary_result: str) -> WorktreeIso:
        if required and result == "enforced":
            if self_test != "passed":
                result = f"self-test {self_test}"
            elif canary_result != "unchanged":
                result = f"canary {canary_result}"
        return cls(role, required, result)


@dataclass(frozen=True)
class HoleFacts:
    """The facts of one Selected_Hole. There is no input for an Unselected_Hole."""

    session: Literal["ok", "failed"]
    session_reason: str
    attempt: Literal["ok", "refused", "not reached"]
    attempt_reason: str
    proofs: Mapping[str, ProofResult]
    worktrees: Sequence[WorktreeIso]


def _unenforced_charges(worktrees: Sequence[WorktreeIso]) -> dict[str, str]:
    """Map a failing-order name to the first non-``enforced`` result of a required worktree."""
    out: dict[str, str] = {}
    for role, required, result in worktrees:
        if required is not True or result == "enforced":
            continue
        name = _ROLE_TO_FAILING.get(role, FAILING_ORDER[0])
        out.setdefault(name, str(result))
    return out


def hole_state(f: HoleFacts) -> tuple[str, str | None, str]:
    """Return ``("CLOSED" | "NOT CLOSED", failing_proof | None, reason)``.

    CLOSED only when the session and the attempt are ok, the four proofs are present and
    ``passed``, the worktrees hold a required triple for each of base, escape, fresh and
    collateral, and every triple with ``required`` true has the result ``enforced``. Otherwise
    the first entry of ``FAILING_ORDER`` that did not pass is the single failing proof. A proof
    that says ``passed`` while one of its required worktrees is not ``enforced`` is not passed.
    """
    charges = _unenforced_charges(f.worktrees)
    required_roles = {role for role, required, _res in f.worktrees if required is True}

    for name in FAILING_ORDER:
        if name == "hardener session":
            if f.session != "ok":
                return "NOT CLOSED", name, f.session_reason or "hardener session did not finish"
        elif name == "attempt check":
            if f.attempt != "ok":
                reason = f.attempt_reason or f"attempt {f.attempt}"
                return "NOT CLOSED", name, reason
        else:
            proof = f.proofs.get(name)
            if proof is None:
                return "NOT CLOSED", name, "proof not run"
            if proof.result != "passed":
                return "NOT CLOSED", name, proof.reason or f"proof {proof.result}"
            if name not in required_roles and name in PROOFS:
                return "NOT CLOSED", name, f"no required {name} worktree"
        if name in charges:
            return "NOT CLOSED", name, f"proof isolation {charges[name]}"
    return "CLOSED", None, ""


def next_step(done: Mapping[str, ProofResult]) -> Literal["base", "escape", "fresh", "collateral", "stop"]:
    """The next proof to run, or ``stop``. Never names work that cannot count."""
    base = done.get("base")
    if base is None:
        return "base"
    if base.result != "passed":
        return "stop"
    escape = done.get("escape")
    if escape is None:
        return "escape"
    if escape.result != "passed":
        return "stop"
    fresh = done.get("fresh")
    if fresh is None:
        return "fresh"
    fresh_ok = fresh.result == "passed" or (
        fresh.result == "did not run" and fresh.cause in ("unavailable", "isolation")
    )
    if not fresh_ok:
        return "stop"
    if "collateral" in done:
        return "stop"
    return "collateral"
