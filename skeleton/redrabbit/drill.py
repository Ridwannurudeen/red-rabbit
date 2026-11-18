"""Baseline owner for gate runs.

The gate never runs a baseline itself. ``run_gate_with_baseline`` runs the
clean base commit once per ``(arm, seed)``, caches the answer in the ledger,
and only plants rabbits when that baseline is green.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from redrabbit.gate import SeededPytestGate
from redrabbit.records import GateAnswer, Rabbit
from redrabbit.worktree import WorktreeError, WorktreeManager


@dataclass
class DrillLedger:
    baseline_answers: dict[tuple[str, int], GateAnswer] = field(default_factory=dict)
    worktree_paths: list[str] = field(default_factory=list)
    planted_count: int = 0
    commands: list[list[str]] = field(default_factory=list)


def _did_not_run(arm: str, seed: int) -> GateAnswer:
    return GateAnswer(
        verdict="DID_NOT_RUN",
        commands=[],
        exit_code=None,
        seed=seed,
        arm=arm,  # type: ignore[arg-type]
        duration_seconds=0.0,
        tests_selected=0,
        tests_executed=0,
        failing_test_ids=[],
        warnings=[],
    )


def _is_green(answer: GateAnswer) -> bool:
    return answer.exit_code == 0 and answer.tests_executed > 0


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
    worktree is created.
    """
    repo = Path(repo)
    gate = SeededPytestGate()
    key = (arm, seed)

    if key not in ledger.baseline_answers:
        manager = WorktreeManager()
        path = manager.create(repo, base_commit, None)
        try:
            ledger.worktree_paths.append(str(path))
            answer = gate.run(path, arm, seed, timeout)
            ledger.baseline_answers[key] = answer
            ledger.commands.extend(answer.commands)
        finally:
            manager.remove(path)

    if not _is_green(ledger.baseline_answers[key]):
        return {rabbit.rabbit_id: _did_not_run(arm, seed) for rabbit, _ in rabbits}

    results: dict[str, GateAnswer] = {}
    for rabbit, diff_text in rabbits:
        manager = WorktreeManager()
        try:
            path = manager.create(repo, base_commit, diff_text)
        except WorktreeError:
            # The patch does not apply; nothing was planted.
            results[rabbit.rabbit_id] = _did_not_run(arm, seed)
            continue
        try:
            ledger.worktree_paths.append(str(path))
            ledger.planted_count += 1
            answer = gate.run(path, arm, seed, timeout)
            ledger.commands.extend(answer.commands)
            results[rabbit.rabbit_id] = answer
        finally:
            manager.remove(path)
    return results
