"""The proof of one candidate: a pure judge and the worktree-and-pytest runner around it.

``judge_proof`` applies four checks in order (the patch applies, the own witness fails,
every other witness stays green, the base commit is green). ``run_proof`` gathers the
inputs in a live-listed worktree: it applies the patch, strips the tree, places every
valid witness in ``.rr-witness/``, runs the own witness first and then every other one.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from redrabbit import drill, live
from redrabbit.planter.strip import StripError
from redrabbit.planter.witnessrun import WitnessRun, run_witnesses
from redrabbit.procguard import ContainError
from redrabbit.worktree import PatchApplyError, WorktreeError

__all__ = ["OtherOutcome", "ProofInputs", "ProofVerdict", "judge_proof", "run_proof"]

REASON_CHARS = 300


@dataclass(frozen=True)
class OtherOutcome:
    promise_id: str
    witness_file: str
    exit_code: int | None
    ok: bool
    failing_test_ids: tuple[str, ...]


@dataclass(frozen=True)
class ProofInputs:
    applies: bool
    apply_error: str
    own: WitnessRun | None
    others: tuple[OtherOutcome, ...]
    covered: tuple[str, ...]
    uncovered: tuple[str, ...]
    base_green: bool
    did_not_run: str


@dataclass(frozen=True)
class ProofVerdict:
    kind: Literal["rabbit", "refused", "collateral", "did_not_run"]
    stage: str
    reason: str
    checks: dict[str, str]
    collateral: tuple[OtherOutcome, ...] = ()
    own: WitnessRun | None = field(default=None, compare=False)  # the own witness run, when it was judged


_CHECKS = ("applies", "own_witness_fails", "isolation", "base_is_green")


def _checks(**given: str) -> dict[str, str]:
    return {name: given.get(name, "not run") for name in _CHECKS}


def _own_timed_out(own: WitnessRun) -> bool:
    return bool(own.timed_out) or own.exit_code is None


def judge_proof(p: ProofInputs) -> ProofVerdict:
    """Decide the fate of one candidate. Pure."""
    if p.did_not_run:
        return ProofVerdict(
            "did_not_run", "did not run", p.did_not_run,
            _checks(**{name: "did not run" for name in _CHECKS}),
        )
    if not p.applies:
        return ProofVerdict(
            "refused", "apply", f"patch did not apply: {p.apply_error}", _checks(applies="fail")
        )
    own = p.own
    if own is None:
        return ProofVerdict(
            "did_not_run", "did not run", "the own witness did not run",
            _checks(applies="pass", own_witness_fails="did not run"),
        )
    if _own_timed_out(own):
        return ProofVerdict(
            "refused", "own witness", "own witness timed out",
            _checks(applies="pass", own_witness_fails="fail"),
        )
    if not (own.exit_code == 1 and own.executed >= 1 and len(own.failing_test_ids) >= 1):
        return ProofVerdict(
            "refused", "own witness", f"bug is not real (exit code {own.exit_code})",
            _checks(applies="pass", own_witness_fails="fail"),
        )
    tripped = tuple(o for o in p.others if not o.ok)
    if tripped:
        names = ", ".join(o.promise_id for o in tripped)
        return ProofVerdict(
            "collateral", "isolation", f"also fails the witness of: {names}",
            _checks(applies="pass", own_witness_fails="pass", isolation="fail"), tripped, own,
        )
    isolation = "partial" if p.uncovered else "pass"
    if not p.base_green:
        return ProofVerdict(
            "refused", "base", "the base commit is not green with all witnesses",
            _checks(applies="pass", own_witness_fails="pass", isolation=isolation, base_is_green="fail"),
        )
    return ProofVerdict(
        "rabbit", "", "",
        _checks(applies="pass", own_witness_fails="pass", isolation=isolation, base_is_green="pass"),
        (), own,
    )


def _other_outcome(promise_id: str, file_name: str, run: WitnessRun) -> OtherOutcome:
    ok = (
        not run.timed_out
        and run.exit_code == 0
        and run.executed >= 1
        and run.skipped == 0
        and run.deselected == 0
    )
    return OtherOutcome(promise_id, file_name, run.exit_code, ok, tuple(run.failing_test_ids))


def _cut(text: str) -> str:
    return text if len(text) <= REASON_CHARS else text[:REASON_CHARS]


def _not_run(reason: str, applies: bool = True) -> ProofVerdict:
    return judge_proof(ProofInputs(applies, "", None, (), (), (), True, reason))


def run_proof(ctx: Any, candidate: Any, witnesses: Mapping[str, tuple[str, str]]) -> ProofVerdict:
    """Prove ``candidate`` against ``witnesses``.

    ``candidate`` has ``rabbit_id``, ``promise_id`` and ``diff`` (the diff text).
    ``witnesses`` maps the Promise_Id of every Valid_Witness to ``(file name, source)``.
    """
    plan, ledger = ctx.plan, ctx.ledger
    rabbit_id, promise_id, diff = candidate.rabbit_id, candidate.promise_id, candidate.diff
    if promise_id not in witnesses:
        return _not_run("the promise has no valid witness")
    files = {name: source for name, source in witnesses.values()}
    own_file = witnesses[promise_id][0]
    other_ids = [pid for pid in plan.selected_ids if pid != promise_id]
    covered = tuple(pid for pid in other_ids if pid in witnesses)
    uncovered = tuple(pid for pid in other_ids if pid not in witnesses)
    entry = f"plant-proof-{len(ledger.worktree_paths)}-{uuid.uuid4().hex[:8]}"[:128]
    timeout = ctx.limits.witness
    try:
        with drill.live_worktree(plan.repo, plan.base_commit, entry, diff, ledger) as handle:
            ledger.planted_ids.add(rabbit_id)
            tree = Path(handle.path)
            own = run_witnesses(tree, files, [own_file], timeout)[own_file]
            others: list[OtherOutcome] = []
            if own.exit_code == 1 and not own.timed_out and own.executed >= 1 and own.failing_test_ids:
                names = [witnesses[pid][0] for pid in covered]
                runs = run_witnesses(tree, files, names, timeout) if names else {}
                others = [_other_outcome(pid, witnesses[pid][0], runs[witnesses[pid][0]]) for pid in covered]
        if handle.removal_error:
            ctx.removal_error = handle.removal_error
    except PatchApplyError as exc:
        ledger.plant_errors[rabbit_id] = str(exc)
        return judge_proof(ProofInputs(False, str(exc), None, (), (), (), True, ""))
    except (StripError, ContainError) as exc:
        return _not_run(_cut(f"{type(exc).__name__}: {exc}"))
    except (OSError, WorktreeError, live.LiveListError) as exc:
        return _not_run(_cut(f"{type(exc).__name__}: {exc}"))
    return judge_proof(ProofInputs(True, "", own, tuple(others), covered, uncovered, True, ""))
