"""Baseline owner for gate runs.

The gate never runs a baseline itself. ``run_gate_with_baseline`` runs the
clean base commit once per ``(arm, seed)``, caches the answer in the ledger,
and only plants rabbits when that baseline is green.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from redrabbit import containment, live
from redrabbit.gate import SeededPytestGate
from redrabbit.records import GateAnswer, Rabbit
from redrabbit.worktree import PatchApplyError, WorktreeManager


@dataclass
class DrillLedger:
    baseline_answers: dict[tuple[str, int], GateAnswer] = field(default_factory=dict)
    worktree_paths: list[str] = field(default_factory=list)
    # Distinct rabbits whose patch applied successfully in at least one run.
    planted_ids: set[str] = field(default_factory=set)
    # rabbit_id -> message of the failed ``git apply`` that stopped it being planted.
    plant_errors: dict[str, str] = field(default_factory=dict)
    # Rabbits skipped because the baseline was red (no mutant worktree was made).
    skipped_ids: set[str] = field(default_factory=set)
    commands: list[list[str]] = field(default_factory=list)

    @property
    def planted_count(self) -> int:
        return len(self.planted_ids)


def did_not_run(gate: str, reason: str, **detail) -> GateAnswer:
    return GateAnswer(
        verdict="DID_NOT_RUN",
        gate=gate,
        reason=reason or "gate gave no reason",
        detail=dict(detail),
    )


def _did_not_run(arm: str, seed: int, reason: str = "baseline is red") -> GateAnswer:
    return did_not_run(
        arm,
        reason,
        seed=seed,
        arm=arm,
        tests_selected=0,
        tests_executed=0,
        failing_test_ids=[],
        warnings=[],
    )


def _is_green(answer: GateAnswer) -> bool:
    return answer.exit_code == 0 and answer.tests_executed > 0


@contextmanager
def _live_worktree(
    repo: Path, base_commit: str, entry_id: str, patch: str | None, ledger: DrillLedger
) -> Iterator[Path]:
    """Create a worktree, register it as live, apply the patch, and tear it all down.

    Order: allocate the path, snapshot the baseline (when the list is empty),
    create at the base commit, register with the allocated path, apply the patch.
    On the way out the worktree is removed first; the live entry is unregistered
    only after ``remove`` returned, so a failed removal leaves the entry behind.
    """
    manager = WorktreeManager()
    path = manager.allocate_path(repo)
    registered = False
    try:
        if live.read_live(repo).state == "empty":
            live.snapshot_baseline(repo)
        manager.create(repo, base_commit, path)
        ledger.worktree_paths.append(str(path))
        live.register(repo, entry_id, path)
        registered = True
        if patch is not None:
            manager.apply(path, patch)
        yield path
    finally:
        manager.remove(path, repo)
        if registered:
            live.unregister(repo, entry_id)
        if live.read_live(repo).state == "empty":
            live.clear_baseline(repo)

def run_gate_with_baseline(
    repo: Path,
    base_commit: str,
    arm: str,
    seed: int,
    rabbits: list[tuple[Rabbit, str]],
    ledger: DrillLedger,
    timeout: float | None = None,
) -> dict[str, GateAnswer]:
    """Run the gate for every rabbit, keyed by ``rabbit_id``.

    A red baseline yields ``DID_NOT_RUN`` for every rabbit and no mutant
    worktree is created. A patch that does not apply yields ``DID_NOT_RUN`` and an
    entry in ``ledger.plant_errors``; the rabbit is not added to ``planted_ids``.
    Every worktree is on the live list from before the patch is applied until
    after it has been removed. ``containment.verify`` runs first, before any path
    is allocated or any worktree (baseline included) is created; it raises
    ``ContainmentError`` when containment is missing or invalid.
    """
    repo = Path(repo)
    containment.verify(repo)
    gate = SeededPytestGate()
    key = (arm, seed)

    if key not in ledger.baseline_answers:
        with _live_worktree(repo, base_commit, f"baseline-{arm}-{seed}", None, ledger) as path:
            answer = gate.run(path, arm, seed, timeout)
            ledger.baseline_answers[key] = answer
            ledger.commands.extend(answer.commands)

    if not _is_green(ledger.baseline_answers[key]):
        ledger.skipped_ids.update(rabbit.rabbit_id for rabbit, _ in rabbits)
        return {rabbit.rabbit_id: _did_not_run(arm, seed) for rabbit, _ in rabbits}

    results: dict[str, GateAnswer] = {}
    for rabbit, diff_text in rabbits:
        try:
            with _live_worktree(repo, base_commit, rabbit.rabbit_id, diff_text, ledger) as path:
                ledger.planted_ids.add(rabbit.rabbit_id)
                answer = gate.run(path, arm, seed, timeout)
                ledger.commands.extend(answer.commands)
                results[rabbit.rabbit_id] = answer
        except PatchApplyError as exc:
            # The patch does not apply; nothing was planted. Record why.
            ledger.plant_errors[rabbit.rabbit_id] = str(exc)
            results[rabbit.rabbit_id] = _did_not_run(arm, seed, f"patch did not apply: {exc}")
    return results