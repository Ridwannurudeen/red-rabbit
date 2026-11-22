"""The state of one promise after a plant run. Pure and total."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

STATE_VALID = "valid rabbits"
STATE_NOT_TESTED = "NOT TESTED"


@dataclass(frozen=True)
class PromiseFacts:
    selected: bool
    witness_session: Literal["not run", "ran", "did not run"]
    witness_file_present: bool
    witness_valid: bool
    witness_reason: str
    validity_did_not_run: str  # "" or the ContainError / StripError reason of a validity or combined run
    planter_session: Literal["not run", "ran", "did not run"]
    planter_reason: str
    rabbits: int
    collateral: int
    other_proofed: int  # candidates that reached the proof and were not rabbits or collateral
    unjudged: int  # proofs that did not reach a verdict
    stopped: str  # "" or why the run stopped (removal failure, escaped process, crash)


def promise_state(f: PromiseFacts) -> tuple[str, str | None, str]:
    """Return (state, reason_code, reason). First matching step wins."""
    if not f.selected:
        return (STATE_NOT_TESTED, "not selected", "not selected by --promise")
    if f.stopped:
        return (STATE_NOT_TESTED, "did not run", f.stopped)
    if f.validity_did_not_run:
        return (STATE_NOT_TESTED, "did not run", f.validity_did_not_run)
    if f.witness_session != "ran" or not f.witness_file_present:
        return (STATE_NOT_TESTED, "no witness", f.witness_reason or "no witness file was written")
    if not f.witness_valid:
        return (STATE_NOT_TESTED, "witness invalid", f.witness_reason)
    if f.planter_session != "ran":
        return (STATE_NOT_TESTED, "did not run", f.planter_reason or "the planter session did not run")
    if f.rabbits >= 1:
        return (STATE_VALID, None, "")
    if f.unjudged >= 1:
        return (STATE_NOT_TESTED, "did not run", f"{f.unjudged} candidate(s) did not reach a verdict")
    if f.collateral >= 1 and f.other_proofed == 0:
        return (STATE_NOT_TESTED, "all rabbits collateral", f"{f.collateral} candidate(s) made another witness fail")
    return (STATE_NOT_TESTED, "no rabbit bred", f.planter_reason)
