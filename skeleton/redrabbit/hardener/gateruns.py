"""Gate runs of the hardener: the records and constants, ``run_arm`` and ``run_collect`` (tasks 2.1, 3.3, 3.14, 3.15).

The ``GateRunRecord``, ``PerIdRun`` and ``CatchRuns`` dataclasses and the constants are pure: the
judges (``states.py``, ``proofs.py``) and their tests import this module without the gate, git or any
boundary. The two functions that start work, ``run_arm`` and ``run_collect``, import the Engine
(``drill``, ``gate``, ``worktree``) and the sibling modules (``forbidden``, ``proofarea``) inside
their bodies, so loading this module imports nothing beyond the standard library.

``GateRunRecord`` keeps the verdict word exactly as the gate gave it. The four result words of
the engine are supported: ``CAUGHT``, ``ESCAPED``, ``DID_NOT_RUN`` and ``BLOCKED_ELSEWHERE``.
Any other word is refused at construction. A ``BLOCKED_ELSEWHERE`` record is never turned into
``ESCAPED``, ``CAUGHT`` or ``DID_NOT_RUN`` by this module.
"""

from __future__ import annotations

import dataclasses
import re
import sys
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover - names for annotations only
    from redrabbit.hardener.collection import JudgeRecord, Seal
    from redrabbit.hardener.forbidden import PrepFacts
    from redrabbit.hardener.isolation import IsolationFacts

__all__ = ["ARMS", "GATE_TIMEOUT_SECONDS", "PER_ID_ANSWERS", "SESSION_TIMEOUT_SECONDS", "VERDICTS",
           "CatchRuns", "CollectRunRecord", "GateRunRecord", "PerIdRun", "baseline_key", "entry_id",
           "run_arm", "run_collect"]

GATE_TIMEOUT_SECONDS = 900.0
SESSION_TIMEOUT_SECONDS = 600
ARMS = ("examples", "full")
VERDICTS = ("CAUGHT", "ESCAPED", "DID_NOT_RUN", "BLOCKED_ELSEWHERE")
PER_ID_ANSWERS = ("executed", "not executed", "caught", "no evidence")


@dataclass(frozen=True)
class GateRunRecord:
    """One Gate_Run of a hardener proof, as the proofs store it."""

    arm: str
    seed: int
    label: str
    verdict: str
    exit_code: int | None
    tests_executed: int
    failing_test_ids: tuple[str, ...]
    reason: str
    executed_test_ids: tuple[str, ...] = ()  # from detail["executed_test_ids"] (H13)
    isolation: IsolationFacts | None = None  # None only for a run that needed no boundary
    selected_test_ids: tuple[str, ...] = ()  # node ids of the collect phase's judge record (H13, H14)
    judge: tuple[JudgeRecord, JudgeRecord] | None = None  # (collect phase, run phase) records (H14)

    def __post_init__(self) -> None:
        if self.verdict not in VERDICTS:
            raise ValueError(f"unknown gate verdict: {self.verdict!r}")
        if self.arm not in ARMS:
            raise ValueError(f"unknown gate arm: {self.arm!r}")


@dataclass(frozen=True)
class PerIdRun:
    """One per-id Gate_Run of Requirement 11.7 (H14): one sealed id in its own child process.

    ``answer`` is ``collection.per_id_answer`` of that run: the child's OS exit status (0 executed,
    1 caught, 97 not executed, else no evidence) read with the run's collect record.
    """

    node_id: str
    arm: str
    seed: int
    answer: str  # "executed" | "not executed" | "caught" | "no evidence"
    detail: str
    run: GateRunRecord

    def __post_init__(self) -> None:
        if self.answer not in PER_ID_ANSWERS:
            raise ValueError(f"unknown per-id answer: {self.answer!r}")
        if self.arm not in ARMS:
            raise ValueError(f"unknown gate arm: {self.arm!r}")

@dataclass(frozen=True)
class CatchRuns:
    """The one-id runs that a catch of one sealed id needs (design H14, (4)).

    ``rabbit`` is the id alone on the rabbit tree; ``base_before`` and ``base_after`` are the same
    id alone on the base tree (the Proposed_Diff without the rabbit), run before and after the
    rabbit's runs. Each run has its own opaque run label.
    """

    rabbit_id: str
    node_id: str
    arm: str
    rabbit: PerIdRun
    base_before: PerIdRun
    base_after: PerIdRun

    def __post_init__(self) -> None:
        if self.arm not in ARMS:
            raise ValueError(f"unknown gate arm: {self.arm!r}")


# ---------------------------------------------------------------------------
# run_arm and run_collect (tasks 3.3, 3.14, 3.15, 3.16)
# ---------------------------------------------------------------------------

_PLATFORM = sys.platform
_REASON_CHARS = 300


def baseline_key(arm: str, seed: int) -> str:
    """The key of ``World.baselines`` for the stripped baseline run of one arm and seed."""
    return f"{arm}-{seed}"


def entry_id(label: str, arm: str, seed: int) -> str:
    """``hard-<label[:40]>-<arm>-<seed>-<8 hex>``, every character outside ``A-Za-z0-9._-`` replaced."""
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", str(label))[:40]
    return f"hard-{safe}-{arm}-{seed}-{uuid.uuid4().hex[:8]}"


def _short(text: object) -> str:
    return str(text)[:_REASON_CHARS]


# Requirement 23.15: the text of an exception can carry a path or an account name, so a failure of the isolation
# stages, the tree export and the proof area cleanup is recorded only with these fixed words.
_STAGE_FAILURES = {
    "start": "the isolation could not be started",
    "gate": "the gate raised an error",
    "finish": "the isolation could not be finished",
}
_EXPORT_REFUSED = "tree export refused"
_CLEANUP_FAILED = "proof area cleanup failed"


def _stage_failure(stage: str) -> str:
    return _STAGE_FAILURES.get(stage, _STAGE_FAILURES["gate"])


def _plan(world: Any) -> Any:
    return getattr(world, "plan", None)


def _repo(world: Any) -> Path:
    for source in (world, _plan(world)):
        value = getattr(source, "repo", None)
        if value is not None:
            return Path(value)
    raise ValueError("the world names no repository")


def _base_commit(world: Any) -> str:
    for source in (world, _plan(world), getattr(_plan(world), "record", None)):
        value = getattr(source, "base_commit", None)
        if isinstance(value, str) and value:
            return value
    raise ValueError("the world names no base commit")


def _opaque_tree(area: Any = None) -> str:
    """The worktree of a failed run in the form a successful run records: ``<label>/tree``, the opaque label of the
    exported area (or a fresh opaque label when no area exists yet). Never a path of the host: no account name and
    no TEMP folder can reach a record through it."""
    from redrabbit.hardener import proofarea

    label = getattr(area, "label", None)
    if not isinstance(label, str) or not label or not label.isalnum():
        label = proofarea.opaque_label()
    return f"{label}/tree"


def _failed_facts(role: str, path: str, result: str, reason: str, self_test: str = "not run"
                  ) -> IsolationFacts:
    """Isolation facts of a worktree whose boundary never ran (``required`` true, never ``enforced``)."""
    from redrabbit.hardener.isolation import IsolationFacts

    return IsolationFacts(role=role, path=path, required=True, mechanism=None, platform=_PLATFORM,
                          result=result, reason=_short(reason), self_test=self_test,
                          readable_forbidden_paths=(), writable_paths=(), canary_result="not run")


def _dnr(label: str, arm: str, seed: int, reason: str, facts: IsolationFacts | None = None,
         exit_code: int | None = None) -> GateRunRecord:
    return GateRunRecord(arm=arm, seed=seed, label=label, verdict="DID_NOT_RUN", exit_code=exit_code,
                         tests_executed=0, failing_test_ids=(), reason=_short(reason), isolation=facts)


def _int_or_none(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _record_of(label: str, arm: str, seed: int, answer: Any, facts: IsolationFacts,
               judge_dir: object) -> GateRunRecord:
    """The record of one answer that stands: ``executed_test_ids``, ``selected_test_ids`` and the two
    judge records (collect phase, run phase) are copied from ``detail``; a missing key stays empty."""
    from redrabbit.hardener.collection import parse_judge_record
    from redrabbit.hardener.isolation import expected_judge_plugin

    detail = answer.detail if isinstance(answer.detail, dict) else {}
    texts = detail.get("judge")
    judge = None
    if isinstance(texts, (list, tuple)) and len(texts) == 2:
        plugin = expected_judge_plugin(judge_dir)
        judge = (parse_judge_record(str(texts[0]), plugin, _int_or_none(detail.get("collect_exit_code"))),
                 parse_judge_record(str(texts[1]), plugin, _int_or_none(answer.exit_code)))
    executed = detail.get("tests_executed", 0)
    return GateRunRecord(
        arm=arm, seed=seed, label=label, verdict=answer.verdict, exit_code=_int_or_none(answer.exit_code),
        tests_executed=executed if isinstance(executed, int) and not isinstance(executed, bool) else 0,
        failing_test_ids=tuple(str(i) for i in detail.get("failing_test_ids") or ()),
        reason=_short(answer.reason or ""),
        executed_test_ids=tuple(str(i) for i in detail.get("executed_test_ids") or ()),
        isolation=facts,
        selected_test_ids=tuple(str(i) for i in detail.get("selected_test_ids") or ()),
        judge=judge)


def _discard(label: str, arm: str, seed: int, facts: IsolationFacts) -> GateRunRecord:
    """Requirement 22.5: the answer is discarded. The record keeps DID_NOT_RUN and the reason, never the
    original verdict (not even CAUGHT)."""
    return _dnr(label, arm, seed, f"proof isolation {facts.result}: {facts.reason}", facts)


def _baseline_collect(world: Any, arm: str, seed: int) -> JudgeRecord | None:
    baselines = getattr(world, "baselines", None) or {}
    run = baselines.get(baseline_key(arm, seed))
    if run is None:
        run = baselines.get((arm, seed))
    judge = getattr(run, "judge", None)
    if judge is None or len(judge) != 2:
        return None
    return judge[0]


def _with_seal(record: GateRunRecord, seal: Seal, world: Any) -> GateRunRecord:
    """H14: ``recheck_seal`` on the collect-phase record of a run that holds the Proposed_Diff, against the
    baseline collect record of the same arm and seed. A fault, or a missing record, makes the answer
    DID_NOT_RUN with the reason that names it."""
    from redrabbit.hardener.collection import recheck_seal

    base = _baseline_collect(world, record.arm, record.seed)
    if record.judge is None or len(record.judge) != 2 or base is None:
        fault = "collection record not available"
    else:
        fault = recheck_seal(seal, record.arm, record.judge[0], base)
    if not fault:
        return record
    return dataclasses.replace(record, verdict="DID_NOT_RUN", reason=_short(fault))


def _with_cross_check(record: GateRunRecord) -> GateRunRecord:
    """The run-phase cross-check of a shared run (H14): the items before the first ``started`` line equal the
    collect phase's and the ``started`` lines agree with the junit count. A difference is ``compromised`` with
    the reason ``result cross-check failed``. A run that did not finish, or whose records are missing, is left to
    the judges (they read ``collection record not available``)."""
    from redrabbit.hardener.collection import run_fault

    if record.verdict not in ("CAUGHT", "ESCAPED") or record.judge is None or len(record.judge) != 2:
        return record
    fault = run_fault(record.judge[0], record.judge[1], record.tests_executed, record.exit_code)
    if not fault.startswith("result cross-check failed"):
        return record
    facts = (dataclasses.replace(record.isolation, result="compromised", reason=fault)
             if record.isolation is not None else None)
    reason = f"proof isolation compromised: {fault}"
    return dataclasses.replace(record, verdict="DID_NOT_RUN", reason=_short(reason), isolation=facts)


def run_arm(world: Any, label: str, patch_text: str | None, arm: str, seed: int, role: str, proof: str,
            isolated: bool = True, seal: Seal | None = None, per_id: Sequence[str] = (),
            *, hole: Any = None) -> tuple[GateRunRecord, tuple[PerIdRun, ...]]:
    """One isolated Gate_Run of the hardener, and the per-id runs of its sealed ids (Requirements 4.4, 4.7,
    11.7, 11.8, 22).

    A live worktree of the Base_Commit is made through ``drill.live_worktree`` with ``patch_text`` (the
    Proposed_Diff, joined with at most one rabbit patch, so one ``git apply``). ``forbidden.prepare_worktree``
    strips it and scans it; a fault is DID_NOT_RUN with ``forbidden material on disk: <first path>`` and no gate
    starts. The tree is exported with ``proofarea``, ``world.boundary.start`` gives the isolation, and
    ``SeededPytestGate(isolation=iso).run`` runs on the exported tree. A result other than ``enforced`` discards
    the answer: the record keeps DID_NOT_RUN with ``proof isolation <result>: <detail>``, never the original
    verdict. There is no unisolated path: ``isolated=False`` raises ``ValueError``.

    With ``seal`` (a run that holds the Proposed_Diff) the collect-phase record is re-checked against the
    baseline collect record of the same arm and seed (``world.baselines``, key ``baseline_key(arm, seed)``), and a
    shared run's run phase is cross-checked. With ``per_id`` (the sealed ids this arm selects) each id gets one
    more Gate_Run in the same tree export with a fresh Proof_Scratch (``area.new_scratch()``), its own seal check
    and ``collection.per_id_answer``: a ``PerIdRun``. ``PatchApplyError``, ``WorktreeError`` and a removal
    failure give DID_NOT_RUN records as in the design. The worktree is always removed before this returns.
    """
    if not isolated:
        raise ValueError("run_arm has no unisolated path")
    if arm not in ARMS:
        raise ValueError(f"unknown gate arm: {arm!r}")
    if per_id and seal is None:
        raise ValueError("per_id needs a seal")
    from redrabbit import drill
    from redrabbit.worktree import PatchApplyError, WorktreeError

    ledger = world.ledger
    entered = False
    record: GateRunRecord | None = None
    runs: tuple[PerIdRun, ...] = ()
    handle = None
    try:
        with drill.live_worktree(_repo(world), _base_commit(world), entry_id(label, arm, seed), patch_text,
                                 ledger) as handle:
            entered = True
            record, runs = _run_in_worktree(world, handle, label, arm, seed, role, proof, seal, tuple(per_id),
                                            hole)
    except PatchApplyError as exc:
        if entered:
            raise
        ledger.plant_errors[label] = str(exc)
        return _dnr(label, arm, seed, f"patch did not apply: {exc}"), ()
    except (WorktreeError, OSError) as exc:
        if entered:
            raise
        return _dnr(label, arm, seed, f"worktree could not be created: {exc}"), ()
    assert record is not None
    if handle is not None and handle.removal_error:
        record = dataclasses.replace(record, verdict="DID_NOT_RUN",
                                     reason=_short(f"worktree removal not confirmed: {handle.removal_error}"))
        runs = ()
    return record, runs


def _run_in_worktree(world: Any, handle: Any, label: str, arm: str, seed: int, role: str, proof: str,
                     seal: Seal | None, per_id: tuple[str, ...], hole: Any
                     ) -> tuple[GateRunRecord, tuple[PerIdRun, ...]]:
    from redrabbit.hardener import forbidden, proofarea

    path = _opaque_tree()
    prep = forbidden.prepare_worktree(handle, role, world.material)
    if prep.fault:
        return _dnr(label, arm, seed, prep.fault, _failed_facts(role, path, "unavailable", prep.fault)), ()
    try:
        area = proofarea.export_tree(world.run_root, handle.path, proofarea.opaque_label())
    except Exception:  # ProofAreaError and OSError: a tree that cannot be exported is not run
        reason = _EXPORT_REFUSED
        facts = _failed_facts(role, path, "unavailable", reason)
        return _discard(label, arm, seed, facts), ()
    try:
        record, runs = _gate_runs(world, area, prep, label, arm, seed, role, proof, seal, per_id, hole)
    finally:
        cleanup_error = ""
        try:
            area.cleanup()
        except Exception:  # noqa: BLE001 - a folder that is not proved removed is reported
            cleanup_error = _CLEANUP_FAILED
    if cleanup_error:
        record = dataclasses.replace(record, verdict="DID_NOT_RUN", reason=cleanup_error)
        runs = ()
    return record, runs


def _close_after_error(iso: Any, answer: Any, prep: PrepFacts, arm: str, *, finish_tried: bool) -> None:
    """After an exception between ``boundary.start`` and the end of ``finish`` (Requirement 23.13).

    The isolation is still finished (with a ``DID_NOT_RUN`` answer when the gate itself raised), unless ``finish``
    is what raised, and its grants are still released (``release_grants`` of the OS boundary; a test double has
    none). What they return is not used: the run stays ``compromised``. Nothing to do when ``start`` raised.
    """
    if iso is None:
        return
    if not finish_tried:
        from redrabbit.records import GateAnswer

        stand_in = answer if answer is not None else GateAnswer(verdict="DID_NOT_RUN", gate=arm,
                                                                reason="the gate raised")
        try:
            iso.finish(stand_in, prep)
        except Exception:  # noqa: BLE001 - the run is compromised already
            pass
        finally:
            _release_once(iso)  # an interrupt of ``finish`` still releases, then goes on up
        return
    _release_once(iso)


def _release_once(iso: Any) -> None:
    release = getattr(iso, "release_grants", None)
    if callable(release):
        try:
            release()
        except Exception:  # noqa: BLE001
            pass


def _gate_runs(world: Any, area: Any, prep: PrepFacts, label: str, arm: str, seed: int, role: str,
               proof: str, seal: Seal | None, per_id: tuple[str, ...], hole: Any
               ) -> tuple[GateRunRecord, tuple[PerIdRun, ...]]:
    from redrabbit.gate import SeededPytestGate

    path = _opaque_tree(area)
    answer = held = None
    stage = "start"
    try:
        iso = world.boundary.start(proof, area, hole if hole is not None else getattr(world, "hole", None))
        held = iso
        stage = "gate"
        answer = SeededPytestGate(isolation=iso).run(area.tree, arm, seed, GATE_TIMEOUT_SECONDS)
        stage = "finish"
        facts = iso.finish(answer, prep)
        stage = "done"
    except Exception:  # noqa: BLE001 - a mechanism exception during the run is compromised
        facts = _failed_facts(role, path, "compromised", _stage_failure(stage))
        return _discard(label, arm, seed, facts), ()
    finally:
        if stage != "done":
            _close_after_error(held, answer, prep, arm, finish_tried=stage == "finish")
    if facts.result != "enforced":
        return _discard(label, arm, seed, facts), ()
    record = _record_of(label, arm, seed, answer, facts, iso.judge)
    if seal is not None:
        record = _with_seal(record, seal, world)
    if record.verdict != "DID_NOT_RUN":
        record = _with_cross_check(record)
    if record.verdict == "DID_NOT_RUN" or not per_id:
        return record, ()
    assert seal is not None
    runs: list[PerIdRun] = []
    for node_id in per_id:
        one = _one_id_run(world, area, prep, proof, role, hole, arm, seed, seal, node_id)
        runs.append(one)
        if one.run.isolation is not None and one.run.isolation.result != "enforced":
            break  # the proof stops at the first fact that is not enforced
    return record, tuple(runs)


def _one_id_run(world: Any, area: Any, prep: PrepFacts, proof: str, role: str, hole: Any, arm: str,
                seed: int, seal: Seal, node_id: str) -> PerIdRun:
    """One per-id Gate_Run (Requirement 11.7, H14): a fresh scratch, a new isolation, ``node_ids=(id,)``."""
    from redrabbit.gate import SeededPytestGate
    from redrabbit.hardener import proofarea
    from redrabbit.hardener.collection import Seal as _Seal
    from redrabbit.hardener.collection import per_id_answer, seal_fault

    run_label = proofarea.opaque_label()  # its own opaque label: three runs, three labels (is_per_id_catch)
    path = _opaque_tree(area)

    def no_evidence(reason: str, facts: IsolationFacts | None, record: GateRunRecord | None = None) -> PerIdRun:
        run = record if record is not None else _dnr(run_label, arm, seed, reason, facts)
        return PerIdRun(node_id, arm, seed, "no evidence", _short(reason), run)

    item = next((i for i in seal.items if i.node_id == node_id), None)
    if item is None:
        return no_evidence(f"{node_id} is not a sealed id", None)
    answer = held = None
    stage = "start"
    try:
        sub = area.new_scratch()
        iso = world.boundary.start(proof, sub, hole if hole is not None else getattr(world, "hole", None))
        held = iso
        stage = "gate"
        answer = SeededPytestGate(isolation=iso).run(sub.tree, arm, seed, GATE_TIMEOUT_SECONDS,
                                                     node_ids=(node_id,))
        stage = "finish"
        facts = iso.finish(answer, prep)
        stage = "done"
    except Exception:  # noqa: BLE001
        facts = _failed_facts(role, path, "compromised", _stage_failure(stage))
        return no_evidence(f"proof isolation compromised: {_stage_failure(stage)}", facts)
    finally:
        if stage != "done":
            _close_after_error(held, answer, prep, arm, finish_tried=stage == "finish")
    if facts.result != "enforced":
        return no_evidence(f"proof isolation {facts.result}: {facts.reason}", facts,
                           _discard(run_label, arm, seed, facts))
    record = _record_of(run_label, arm, seed, answer, facts, iso.judge)
    if record.judge is None or len(record.judge) != 2:
        return PerIdRun(node_id, arm, seed, "no evidence", "collection record not available", record)
    collect, run = record.judge
    if collect.complete:
        fault = seal_fault(_Seal((item,)), arm, collect)
        if fault:
            return PerIdRun(node_id, arm, seed, "no evidence", _short(f"seal broken: {fault}"), record)
    answer_word, detail = per_id_answer(node_id, seal, collect, run)
    return PerIdRun(node_id, arm, seed, answer_word, _short(detail), record)


@dataclass(frozen=True)
class CollectRunRecord:
    """The result of the collect-only pass (``run_collect``).

    ``outcome`` is one of ``sealed`` (``seal`` is set), ``refused`` (the Attempt is refused: NOT CLOSED
    ``attempt check``, ``reason`` says why), ``isolation`` (the boundary was not ``enforced``: the Base_Proof
    is ``did not run``, cause ``isolation``, no seal) and ``error`` (a platform fault that is not a fact about
    the Attempt: the Base_Proof is ``did not run``, cause ``error``).
    """

    outcome: str
    reason: str
    seal: Seal | None
    run: GateRunRecord | None
    facts: IsolationFacts | None = None
    prep: PrepFacts | None = None
    removal_error: str = ""


def _refusal(text: str) -> str:
    if text.startswith(("collection failed:", "collection record not available")):
        return _short(text)
    return _short(f"collection does not match the listing: {text}")


def run_collect(world: Any, label: str, diff_text: str, listed: Sequence[object] = (),
                new_files: Sequence[str] = (), *, hole: Any = None) -> CollectRunRecord:
    """The collect-only pass (H14, task 3.14): runs after the apply check and before the stripped baseline.

    A live worktree of the Base_Commit with the Proposed_Diff, ``prepare_worktree`` (role ``base``, ``required``
    true), the tree export, ``boundary.start("base", ...)`` (the Base_Proof's self-test of Requirement 22.4),
    ``SeededPytestGate(isolation=iso).collect(area.tree, "full", 0, GATE_TIMEOUT_SECONDS)``, ``finish``, then
    ``collection.compare_collection(listed, record, new_files)``. No test body runs. A boundary result other than
    ``enforced`` gives no seal (outcome ``isolation``, Requirement 22.5). A difference, a collection error, a
    missing or incomplete record, a timeout or an exit status other than 0 refuses the Attempt (outcome
    ``refused``). The worktree is on the live list, in the ledger and removed before this returns.
    """
    from redrabbit import drill
    from redrabbit.worktree import PatchApplyError, WorktreeError

    entered = False
    outcome: CollectRunRecord | None = None
    handle = None
    try:
        with drill.live_worktree(_repo(world), _base_commit(world), entry_id(label, "full", 0), diff_text,
                                 world.ledger) as handle:
            entered = True
            outcome = _collect_in_worktree(world, handle, label, listed, tuple(new_files), hole)
    except PatchApplyError as exc:
        if entered:
            raise
        world.ledger.plant_errors[label] = str(exc)
        return CollectRunRecord("error", _short(f"patch did not apply: {exc}"), None, None)
    except (WorktreeError, OSError) as exc:
        if entered:
            raise
        return CollectRunRecord("error", _short(f"worktree could not be created: {exc}"), None, None)
    assert outcome is not None
    if handle is not None and handle.removal_error:
        return dataclasses.replace(outcome, outcome="error", seal=None,
                                   reason=_short(f"worktree removal not confirmed: {handle.removal_error}"),
                                   removal_error=str(handle.removal_error))
    return outcome


def _collect_in_worktree(world: Any, handle: Any, label: str, listed: Sequence[object],
                         new_files: tuple[str, ...], hole: Any) -> CollectRunRecord:
    from redrabbit.gate import SeededPytestGate
    from redrabbit.hardener import forbidden, proofarea
    from redrabbit.hardener.collection import compare_collection

    path = _opaque_tree()
    prep = forbidden.prepare_worktree(handle, "base", world.material)
    if prep.fault:
        facts = _failed_facts("base", path, "unavailable", prep.fault)
        return CollectRunRecord("error", prep.fault, None, _dnr(label, "full", 0, prep.fault, facts), facts, prep)
    try:
        area = proofarea.export_tree(world.run_root, handle.path, proofarea.opaque_label())
    except Exception:  # noqa: BLE001
        reason = _EXPORT_REFUSED
        facts = _failed_facts("base", path, "unavailable", reason)
        return CollectRunRecord("isolation", f"proof isolation unavailable: {reason}", None,
                                _discard(label, "full", 0, facts), facts, prep)
    try:
        result = _collect_runs(world, area, prep, label, listed, new_files, hole, SeededPytestGate,
                               compare_collection)
    finally:
        cleanup_error = ""
        try:
            area.cleanup()
        except Exception:  # noqa: BLE001
            cleanup_error = _CLEANUP_FAILED
    if cleanup_error:
        return dataclasses.replace(result, outcome="error", seal=None, reason=cleanup_error)
    return result


def _collect_runs(world: Any, area: Any, prep: PrepFacts, label: str, listed: Sequence[object],
                  new_files: tuple[str, ...], hole: Any, gate_cls: Any, compare: Any) -> CollectRunRecord:
    answer = held = None
    stage = "start"
    try:
        iso = world.boundary.start("base", area, hole if hole is not None else getattr(world, "hole", None))
        held = iso
        stage = "gate"
        answer = gate_cls(isolation=iso).collect(area.tree, "full", 0, GATE_TIMEOUT_SECONDS)
        stage = "finish"
        facts = iso.finish(answer, prep)
        stage = "done"
    except Exception:  # noqa: BLE001
        facts = _failed_facts("base", _opaque_tree(area), "compromised", _stage_failure(stage))
        return CollectRunRecord("isolation", f"proof isolation compromised: {_stage_failure(stage)}",
                                None, _discard(label, "full", 0, facts), facts, prep)
    finally:
        if stage != "done":
            _close_after_error(held, answer, prep, "full", finish_tried=stage == "finish")
    if facts.result != "enforced":
        discarded = _discard(label, "full", 0, facts)
        return CollectRunRecord("isolation", discarded.reason, None, discarded, facts, prep)
    record = _record_of(label, "full", 0, answer, facts, iso.judge)
    reason = record.reason
    if reason.startswith("proof isolation"):
        return CollectRunRecord("isolation", reason, None, record, facts, prep)
    if reason != "collect only":
        # the import check, a timeout, a differing standard output: the collection is not usable
        return CollectRunRecord("refused", _short(f"collection failed: {reason}"), None, record, facts, prep)
    if record.judge is None or not record.judge[0].complete:
        return CollectRunRecord("refused", "collection record not available", None, record, facts, prep)
    collect = record.judge[0]
    sealed = compare(listed, collect, new_files)
    if isinstance(sealed, str):
        return CollectRunRecord("refused", _refusal(sealed), None, record, facts, prep)
    return CollectRunRecord("sealed", "", sealed, record, facts, prep)
