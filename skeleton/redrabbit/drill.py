"""Baseline owner for gate runs.

The gate never runs a baseline itself. ``run_gate_with_baseline`` runs the
clean base commit once per ``(arm, seed)``, caches the answer in the ledger,
and only plants rabbits when that baseline is green.
"""

from __future__ import annotations

import dataclasses
import hashlib
import os
import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from redrabbit import containment, live
from redrabbit.gate import PYTEST_GATES, PytestArmGate
from redrabbit.gateapi import (
    Gate,
    GateContext,
    safe_run,
    safe_run_group,
    validate_gate_names,
)
from redrabbit.records import (
    AnyRabbit,
    CodeRabbit,
    GateAnswer,
    GuardRabbit,
    Rabbit,
    ReviewerSettings,
    _answer_to_dict,
)
from redrabbit.worktree import PatchApplyError, WorktreeError, WorktreeManager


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
    # Repository-relative paths left out of the repository file check: the drill's output.
    watch_exclude: list[str] = field(default_factory=list)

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


@dataclass
class RepoWatch:
    """Files of the drill repository that differ between two points of one gate run."""

    changed: list[str] = field(default_factory=list)


@contextmanager
def _repo_watch(repo: Path, ledger: DrillLedger) -> Iterator[RepoWatch]:
    """Compare the drill repository's files before and after the body.

    A concurrent edit by the user or an agent reads as a difference, so a drill needs a
    quiet repository. ``changed`` is filled in on the way out.
    """
    from redrabbit import guardscratch

    watch = RepoWatch()
    try:
        before = guardscratch.repo_files_snapshot(repo, ledger.watch_exclude)
    except Exception as exc:  # noqa: BLE001 - no proof the files stayed the same
        before = None
        watch.changed = [f"repository files could not be read: {exc}"]
    try:
        yield watch
    finally:
        if before is not None:
            try:
                watch.changed = guardscratch.changed_workspace_paths(
                    before, guardscratch.repo_files_snapshot(repo, ledger.watch_exclude))
            except Exception as exc:  # noqa: BLE001
                watch.changed = [f"repository files could not be read: {exc}"]


def _repo_changed_answer(answer: GateAnswer, gate_name: str, paths: list[str]) -> GateAnswer:
    """DID_NOT_RUN: the repository's files changed while the gate ran, so nothing was proven."""
    kept = {k: answer.detail[k] for k in _KEPT_DETAIL_KEYS if k in answer.detail}
    shown = ", ".join(paths[:50]) + (f" and {len(paths) - 50} more" if len(paths) > 50 else "")
    return did_not_run(
        gate_name,
        f"the drill repository's files changed while the gate ran: {shown}",
        **kept,
        repo_changed=list(paths),
        gathered=_answer_to_dict(answer),
    )


def _is_green(answer: GateAnswer) -> bool:
    # A DID_NOT_RUN baseline (exit 0 with tests executed but, say, the import check
    # disabled) must not count as green, or the record would contradict itself.
    return (
        answer.exit_code == 0
        and answer.tests_executed > 0
        and answer.verdict != "DID_NOT_RUN"
    )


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
        manager.create(repo, base_commit, path, entry=entry_id)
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


live_worktree = _live_worktree  # public name for the planter; the underscore name stays


_KEPT_DETAIL_KEYS = ("seed", "arm", "tests_selected", "tests_executed", "failing_test_ids", "warnings")


def _entry_id(label: str, arm: str, seed: int) -> str:
    """A live entry id unique to one worktree.

    An entry retained after a failed removal stays on the list, so the next seed or
    arm for the same rabbit must not reuse its id (``live.register`` would refuse it).
    """
    return f"{label[:48]}-{arm}-{seed}-{uuid.uuid4().hex[:8]}"


def _retained_answer(answer: GateAnswer, handle: WorktreeHandle, arm: str) -> GateAnswer:
    # Keep the seed and pytest fields so the answer stays under its own (rabbit, gate, seed) key.
    kept = {k: answer.detail[k] for k in _KEPT_DETAIL_KEYS if k in answer.detail}
    return did_not_run(
        arm,
        f"worktree removal not confirmed: {handle.removal_error}",
        **kept,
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
        with _live_worktree(repo, base_commit, _entry_id("baseline", arm, seed), None, ledger) as handle:
            with _repo_watch(repo, ledger) as watch:
                try:
                    answer = gate.baseline(handle.path, seed, timeout)
                except containment.ContainmentError:
                    raise  # missing containment refuses the drill, not a crash
                except Exception as exc:  # a crashed baseline is still an answer, not a crash
                    answer = _did_not_run(arm, seed, f"gate crashed: {type(exc).__name__}: {exc}")
            ledger.commands.extend(answer.commands)
            if watch.changed:
                answer = _repo_changed_answer(answer, arm, watch.changed)
            ledger.baseline_answers[key] = answer

    if not _is_green(ledger.baseline_answers[key]):
        ledger.skipped_ids.update(rabbit.rabbit_id for rabbit, _ in rabbits)
        baseline = ledger.baseline_answers[key]
        reason = baseline.reason if "repo_changed" in baseline.detail else "baseline is red"
        return {rabbit.rabbit_id: _did_not_run(arm, seed, reason) for rabbit, _ in rabbits}

    results: dict[str, GateAnswer] = {}
    for rabbit, diff_text in rabbits:
        entry_id = _entry_id(rabbit.rabbit_id, arm, seed)
        try:
            with _live_worktree(repo, base_commit, entry_id, diff_text, ledger) as handle:
                ledger.planted_ids.add(rabbit.rabbit_id)
                context = GateContext(
                    repo=repo,
                    base_commit=base_commit,
                    worktree=handle.path,
                    seed=seed,
                    timeout=timeout,
                )
                with _repo_watch(repo, ledger) as watch:
                    answer = safe_run(gate, context, rabbit)
                if answer is None:
                    answer = _did_not_run(arm, seed, "gate does not accept this rabbit")
                ledger.commands.extend(answer.commands)
                if watch.changed:
                    answer = _repo_changed_answer(answer, arm, watch.changed)
            if handle.removal_error is not None:
                answer = _retained_answer(answer, handle, arm)
            results[rabbit.rabbit_id] = answer
        except PatchApplyError as exc:
            # The patch does not apply; nothing was planted. Record why.
            ledger.plant_errors[rabbit.rabbit_id] = str(exc)
            answer = _did_not_run(arm, seed, f"patch did not apply: {exc}")
            for kept in ledger.retained_entries:
                if kept.id == entry_id:
                    kept_handle = WorktreeHandle(Path(kept.path), kept.id)
                    kept_handle.removal_error = "removal not confirmed after failed patch"
                    answer = _retained_answer(answer, kept_handle, arm)
            results[rabbit.rabbit_id] = answer
    return results


# ---------------------------------------------------------------- run_all_gates


@dataclass
class GateRun:
    answers: dict[tuple[str, str, int], GateAnswer]
    reviewer_settings: ReviewerSettings | None
    # Live entries kept because a removal was not confirmed.
    retained: list[RetainedEntry]

    @property
    def reviewer_answers_present(self) -> bool:
        return any(gate == "reviewer" for _, gate, _ in self.answers)


NO_GUARD_ROOT = "no guard workspace in the gate context"


def _starts_process(gate: Gate) -> bool:
    return bool(getattr(gate, "starts_process", True))


def _retained_from_ledger(
    ledger: DrillLedger, start: int, entry_id: str
) -> RetainedEntry | None:
    for kept in ledger.retained_entries[start:]:
        if kept.id == entry_id:
            return kept
    return None


def _retained_replacement(
    answer: GateAnswer, gate_name: str, entry: RetainedEntry, error: str | None
) -> GateAnswer:
    return did_not_run(
        gate_name,
        f"worktree removal not confirmed: {error or 'the path still exists'}",
        gathered=_answer_to_dict(answer),
        retained_live_entry={"id": entry.id, "path": entry.path},
    )


def _guard_repo_of(context: GateContext) -> Path | None:
    if context.guard_root is None:
        return None
    from redrabbit.guardscratch import guard_repo

    return guard_repo(context.guard_root)


def run_all_gates(
    repo: Path | None,
    base_commit: str | None,
    rabbits: list[tuple[AnyRabbit, str]],
    gates: Sequence[Gate],
    ledger: DrillLedger,
    *,
    seeds: Sequence[int] = (0,),
    context: GateContext = GateContext(),
) -> GateRun:
    """Run every gate on every rabbit it accepts, through the Gate protocol alone.

    Order: gate names, rabbit kinds, containment, dispatch, retained entries,
    reviewer settings. Only the seeded pytest arms get a baseline.
    """
    validate_gate_names(gates)
    for rabbit, _ in rabbits:
        if not isinstance(rabbit, (CodeRabbit, GuardRabbit)):
            raise TypeError(
                f"run_all_gates takes CodeRabbit or GuardRabbit objects, got {type(rabbit).__name__}"
            )

    accepted: dict[str, list[tuple[int, AnyRabbit, str]]] = {}
    accept_errors: dict[str, list[tuple[AnyRabbit, str]]] = {}
    for gate in gates:
        accepted[gate.name] = []
        accept_errors[gate.name] = []
        for i, (r, d) in enumerate(rabbits):
            try:
                takes = _accepts(gate, r)
            except containment.ContainmentError:
                raise
            except Exception as exc:  # noqa: BLE001 - the gate stays in the record as DID_NOT_RUN
                accept_errors[gate.name].append((r, f"{type(exc).__name__}: {exc}"))
                continue
            if takes:
                accepted[gate.name].append((i, r, d))

    # Containment: code rabbits need the drill repo (a worktree is created for
    # each); guard rabbits need the repo that holds the guard workspace, but
    # only when a process-starting gate accepts them.
    needs_code = any(
        isinstance(r, CodeRabbit) for g in gates for _, r, _ in accepted[g.name]
    )
    guard_gate_starts = any(
        _starts_process(g) and isinstance(r, GuardRabbit)
        for g in gates
        for _, r, _ in accepted[g.name]
    )
    if needs_code:
        if repo is None or base_commit is None:
            raise ValueError("code rabbits need a repository and a base commit")
        containment.verify(Path(repo))
    guard_repo_path = _guard_repo_of(context) if guard_gate_starts else None
    if guard_repo_path is not None:
        containment.verify(guard_repo_path)
    repo_path = Path(repo) if repo is not None else None

    answers: dict[tuple[str, str, int], GateAnswer] = {}
    retained: list[RetainedEntry] = []
    reviewer_settings: ReviewerSettings | None = None
    ledger_start = len(ledger.retained_entries)

    def note_retained(entry: RetainedEntry) -> None:
        if entry not in retained:
            retained.append(entry)

    for gate in gates:
        # A gate whose accepts() raised still shows in the record: one DID_NOT_RUN answer
        # per rabbit it could not judge (per seed for the seeded pytest arms).
        for rabbit, error in accept_errors[gate.name]:
            for seed in (seeds if isinstance(gate, PytestArmGate) else (0,)):
                answers[(rabbit.rabbit_id, gate.name, seed)] = did_not_run(
                    gate.name, f"gate accepts() crashed: {error}", accepts_error=error)
        mine = accepted[gate.name]
        if not mine:
            continue
        code = [(i, r, d) for i, r, d in mine if isinstance(r, CodeRabbit)]
        guards = [(i, r, d) for i, r, d in mine if isinstance(r, GuardRabbit)]

        if code:
            assert repo_path is not None and base_commit is not None
            if isinstance(gate, PytestArmGate):
                for seed in seeds:
                    result = run_gate_with_baseline(
                        repo_path, base_commit, gate.name, seed,
                        [(r, d) for _, r, d in code], ledger, context.timeout,
                    )
                    for rid, ans in result.items():
                        answers[(rid, gate.name, seed)] = ans
            elif getattr(gate, "scope", "rabbit") == "promise":
                _run_promise_gate(
                    gate, repo_path, base_commit, [r for _, r, _ in code],
                    context, ledger, answers,
                )
            else:
                for index, rabbit, diff_text in code:
                    _run_rabbit_gate(
                        gate, repo_path, base_commit, index, rabbit, diff_text,
                        context, ledger, answers,
                    )
        for _, rabbit, _ in guards:
            if context.guard_root is None:
                ans = did_not_run(gate.name, NO_GUARD_ROOT)
            else:
                ans = safe_run(gate, context, rabbit)
                if ans is None:
                    continue
            entry = ans.detail.get("retained_live_entry")
            if isinstance(entry, dict) and entry.get("id") and entry.get("path"):
                note_retained(RetainedEntry(str(entry["id"]), str(entry["path"])))
            answers[(rabbit.rabbit_id, gate.name, 0)] = ans

        if gate.name == "reviewer" and callable(getattr(gate, "settings", None)):
            reviewer_settings = gate.settings(context)  # type: ignore[attr-defined]

    for entry in ledger.retained_entries[ledger_start:]:
        note_retained(entry)
    return GateRun(answers=answers, reviewer_settings=reviewer_settings, retained=retained)


def _accepts(gate: Gate, rabbit: AnyRabbit) -> bool:
    """Ask the gate; an exception from ``accepts`` reaches the caller, which records it.

    A ``ContainmentError`` is passed on like everywhere else (Requirement 18.1).
    """
    return bool(gate.accepts(rabbit))


def _run_promise_gate(
    gate: Gate,
    repo: Path,
    base_commit: str,
    code: list[CodeRabbit],
    context: GateContext,
    ledger: DrillLedger,
    answers: dict[tuple[str, str, int], GateAnswer],
) -> None:
    groups: dict[str, list[CodeRabbit]] = {}
    for rabbit in code:
        groups.setdefault(rabbit.promise_id, []).append(rabbit)
    for n, promise_id in enumerate(sorted(groups), start=1):
        group = groups[promise_id]
        entry_id = f"{gate.name}-group-{n}"
        start = len(ledger.retained_entries)
        result: dict[str, GateAnswer]
        try:
            with _live_worktree(repo, base_commit, entry_id, None, ledger) as handle:
                group_context = dataclasses.replace(
                    context, repo=repo, base_commit=base_commit,
                    worktree=handle.path, seed=0,
                )
                with _repo_watch(repo, ledger) as watch:
                    result = safe_run_group(gate, group_context, group)
                if watch.changed:
                    result = {
                        rid: _repo_changed_answer(a, gate.name, watch.changed)
                        for rid, a in result.items()
                    }
            if handle.removal_error is not None:
                entry = RetainedEntry(entry_id, str(handle.path))
                result = {
                    rid: _retained_replacement(a, gate.name, entry, handle.removal_error)
                    for rid, a in result.items()
                }
        except WorktreeError as exc:
            result = {
                r.rabbit_id: did_not_run(gate.name, f"worktree could not be created: {exc}")
                for r in group
            }
            kept = _retained_from_ledger(ledger, start, entry_id)
            if kept is not None:
                result = {
                    rid: _retained_replacement(a, gate.name, kept, "removal not confirmed")
                    for rid, a in result.items()
                }
        for rid, ans in result.items():
            answers[(rid, gate.name, 0)] = ans


def _run_rabbit_gate(
    gate: Gate,
    repo: Path,
    base_commit: str,
    index: int,
    rabbit: CodeRabbit,
    diff_text: str,
    context: GateContext,
    ledger: DrillLedger,
    answers: dict[tuple[str, str, int], GateAnswer],
) -> None:
    digest = hashlib.sha1(rabbit.rabbit_id.encode("utf-8")).hexdigest()[:8]
    entry_id = f"{gate.name}-{index}-{digest}"
    key = (rabbit.rabbit_id, gate.name, 0)
    start = len(ledger.retained_entries)
    try:
        with _live_worktree(repo, base_commit, entry_id, diff_text, ledger) as handle:
            ledger.planted_ids.add(rabbit.rabbit_id)
            rabbit_context = dataclasses.replace(
                context, repo=repo, base_commit=base_commit,
                worktree=handle.path, seed=0,
            )
            with _repo_watch(repo, ledger) as watch:
                answer = safe_run(gate, rabbit_context, rabbit)
            if answer is None:
                return
            if watch.changed:
                answer = _repo_changed_answer(answer, gate.name, watch.changed)
        if handle.removal_error is not None:
            answer = _retained_replacement(
                answer, gate.name, RetainedEntry(entry_id, str(handle.path)),
                handle.removal_error,
            )
        answers[key] = answer
    except PatchApplyError as exc:
        ledger.plant_errors[rabbit.rabbit_id] = str(exc)
        answer = did_not_run(gate.name, f"patch did not apply: {exc}")
        kept = _retained_from_ledger(ledger, start, entry_id)
        if kept is not None:
            answer = _retained_replacement(answer, gate.name, kept, "removal not confirmed")
        answers[key] = answer
    except WorktreeError as exc:
        answer = did_not_run(gate.name, f"worktree could not be created: {exc}")
        kept = _retained_from_ledger(ledger, start, entry_id)
        if kept is not None:
            answer = _retained_replacement(answer, gate.name, kept, "removal not confirmed")
        answers[key] = answer
