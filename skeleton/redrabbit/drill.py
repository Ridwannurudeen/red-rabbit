"""Baseline owner for gate runs.

The gate never runs a baseline itself. ``run_gate_with_baseline`` runs the
clean base commit once per ``(arm, seed)``, caches the answer in the ledger,
and only plants rabbits when that baseline is green.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from redrabbit import containment, live
from redrabbit.gate import PYTEST_GATES
from redrabbit.gateapi import GateContext, safe_run
from redrabbit.records import CodeRabbit, GateAnswer, Rabbit, _answer_to_dict
from redrabbit.worktree import PatchApplyError, WorktreeManager


@dataclass(frozen=True)
class RetainedEntry:
    id: str
    path: str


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
    # Live entries whose worktree removal was not confirmed; still on the live list.
    retained_entries: list[RetainedEntry] = field(default_factory=list)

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


class WorktreeHandle:
    """What ``_live_worktree`` yields: the path plus the removal outcome."""

    def __init__(self, path: Path, entry_id: str) -> None:
        self.path = path
        self.entry_id = entry_id
        self.removal_error: str | None = None

    def __fspath__(self) -> str:
        return os.fspath(self.path)

    def __str__(self) -> str:
        return str(self.path)


@contextmanager
def _live_worktree(
    repo: Path, base_commit: str, entry_id: str, patch: str | None, ledger: DrillLedger
) -> Iterator[WorktreeHandle]:
    """Create a worktree, register it as live, apply the patch, and tear it all down.

    Order: allocate the path, snapshot the baseline (when the list is empty),
    register the entry (the path does not exist yet), create at the base commit,
    apply the patch. On the way out the worktree is removed and its absence
    confirmed; only then is the entry unregistered. When removal fails or the
    path remains, nothing is raised from the exit: ``removal_error`` is set, the
    entry and the baseline snapshot stay, and the pair is added to
    ``ledger.retained_entries``.
    """
    manager = WorktreeManager()
    path = manager.allocate_path(repo)
    handle = WorktreeHandle(path, entry_id)
    registered = False
    created = False
    try:
        if live.read_live(repo).state == "empty":
            live.snapshot_baseline(repo)
        live.register(repo, entry_id, path)
        registered = True
        created = True  # from here a partial create may leave something behind
        manager.create(repo, base_commit, path)
        ledger.worktree_paths.append(str(path))
        if patch is not None:
            manager.apply(path, patch)
        yield handle
    finally:
        error: str | None = None
        if created:
            try:
                manager.remove(path, repo)
            except Exception as exc:  # noqa: BLE001 - reported through the handle
                error = f"{type(exc).__name__}: {exc}"
            if error is None and os.path.lexists(path):
                error = f"worktree path still exists after removal: {path}"
        if error is not None:
            handle.removal_error = error
            ledger.retained_entries.append(RetainedEntry(entry_id, str(path)))
        else:
            if registered:
                live.unregister(repo, entry_id)
            if live.read_live(repo).state == "empty":
                live.clear_baseline(repo)


def _retained_answer(answer: GateAnswer, handle: WorktreeHandle, arm: str) -> GateAnswer:
    return did_not_run(
        arm,
        f"worktree removal not confirmed: {handle.removal_error}",
        gathered=_answer_to_dict(answer),
        retained_live_entry={"id": handle.entry_id, "path": str(handle.path)},
    )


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
    for rabbit, _ in rabbits:
        if not isinstance(rabbit, CodeRabbit):
            raise TypeError(
                f"run_gate_with_baseline takes CodeRabbit objects, got {type(rabbit).__name__}"
            )
    repo = Path(repo)
    gate = PYTEST_GATES[arm]
    containment.verify(repo)
    key = (arm, seed)

    if key not in ledger.baseline_answers:
        with _live_worktree(repo, base_commit, f"baseline-{arm}-{seed}", None, ledger) as handle:
            answer = gate.baseline(handle.path, seed, timeout)
            ledger.baseline_answers[key] = answer
            ledger.commands.extend(answer.commands)

    if not _is_green(ledger.baseline_answers[key]):
        ledger.skipped_ids.update(rabbit.rabbit_id for rabbit, _ in rabbits)
        return {rabbit.rabbit_id: _did_not_run(arm, seed) for rabbit, _ in rabbits}

    results: dict[str, GateAnswer] = {}
    for rabbit, diff_text in rabbits:
        try:
            with _live_worktree(repo, base_commit, rabbit.rabbit_id, diff_text, ledger) as handle:
                ledger.planted_ids.add(rabbit.rabbit_id)
                context = GateContext(
                    repo=repo,
                    base_commit=base_commit,
                    worktree=handle.path,
                    seed=seed,
                    timeout=timeout,
                )
                answer = safe_run(gate, context, rabbit)
                if answer is None:
                    answer = _did_not_run(arm, seed, "gate does not accept this rabbit")
            if handle.removal_error is not None:
                answer = _retained_answer(answer, handle, arm)
            ledger.commands.extend(answer.commands)
            results[rabbit.rabbit_id] = answer
        except PatchApplyError as exc:
            # The patch does not apply; nothing was planted. Record why.
            ledger.plant_errors[rabbit.rabbit_id] = str(exc)
            answer = _did_not_run(arm, seed, f"patch did not apply: {exc}")
            for kept in ledger.retained_entries:
                if kept.id == rabbit.rabbit_id:
                    kept_handle = WorktreeHandle(Path(kept.path), kept.id)
                    kept_handle.removal_error = "removal not confirmed after failed patch"
                    answer = _retained_answer(answer, kept_handle, arm)
            results[rabbit.rabbit_id] = answer
    return results