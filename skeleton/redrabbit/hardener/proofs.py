"""The four proof judges and the isolation rule (pure).

Each judge reads gate-run records and returns a ``ProofResult``. Nothing here starts a gate,
git or a process, reads a file, or reads the Drill_Record's own counts.

Verdict words: the four engine words are kept exactly as recorded. ``BLOCKED_ELSEWHERE`` is
neither ``ESCAPED`` nor ``CAUGHT``. A judge never counts it as green, never counts it as a
catch and never rewrites it. The one place that stores ``DID_NOT_RUN`` in place of a recorded
verdict is ``with_isolation``, which Requirement 22.5 orders (the answers of a proof whose
boundary did not hold are discarded, whatever they said).

Evidence (design H14): collection is the authority for identity, and the exit status of a one-id
child process is the authority for what ran. A test counts as added only when it is an item of the
seal (``collection.compare_collection``). A catch counts only through ``is_per_id_catch``: one
sealed id that exits 1 alone on the rabbit tree and 0 alone on the base tree, before and after.
Shared-process runs (the arm runs, which hold every test in one process) can only veto: they never
grant a catch or an execution. The failures of a shared run are the judge's own per-item record
(``collection.failed_node_ids``), never the junit ids or pytest's failure counter, which a test body
can rewrite (fix round 1, BLOCKER-2); the plugin's run lines are claims. No run counts at all without
the run-phase cross-check (``run_fault``), which only removes. A judge reads only the
runs it is given and stores them as given. Runs of the wrong shape (a missing, repeated,
extra or wrong-seed run, a re-run of another arm or seed) make the proof ``did not run``; a catch
whose test cannot be placed (unknown provenance) is never counted as a catch by a new test or by
an existing one. A missing fact is never inferred.

The existing tests are judged without the Attempt (fix round 2b). A shared run holds the Attempt's
tests next to the existing ones in one interpreter, so code of the Attempt can leave state behind
(a module global, a class attribute, ``sys.modules``, an environment variable, the working folder, a
file, a session fixture) that makes an existing test pass. Whether an existing test catches a rabbit
is therefore read from the existing-test runs: one ``examples`` and one ``full`` run at seed 0 on the
rabbit tree without the New_Test_Files, in a tree, scratch and process in which no code of the
Attempt ever ran. A ``CAUGHT`` one fails the proof; an escape or fresh proof passes only next to two
that stand (``_existing_fault``) and caught nothing. The baseline of the Base_Proof is held to the
same check. The shared runs keep every veto they had.

An existing test that passed in the baseline must pass in each base run (fix round 2c). Code of the
Attempt can keep a broken existing test from failing without a hook, a mark or a tracer, for example
by replacing ``Function.setup`` or ``Function.runtest`` from a fixture so that the test skips. So
``judge_base`` reads, for every existing test that the judge's own record of the baseline of the same
arm and seed names ``passed``, the base run's own words: exactly one ``passed`` call, else the proof is
``did not run`` (``proof isolation compromised``, naming the test). A ``passed`` word means the sealed
function started and no frame of it exited by an exception (``judge_plugin``), so the test's own body
ran to its end.
"""

from __future__ import annotations

import dataclasses
from collections import Counter
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass

from redrabbit.hardener.collection import (
    JudgeItem, JudgeRecord, Seal, arm_floor, arm_selection, failed_node_ids, node_file, per_id_answer,
    run_fault, seal_fault,
)
from redrabbit.hardener.gateruns import ARMS, CatchRuns, GateRunRecord, PerIdRun
from redrabbit.hardener.isolation import IsolationFacts
from redrabbit.hardener.states import ProofResult, WorktreeIso

__all__ = [
    "BASE_SEEDS", "RABBIT_SEED", "FreshOutcome", "Rerun", "accept_fresh", "is_per_id_catch",
    "judge_base", "judge_collateral", "judge_escape", "judge_fresh", "shared_run_veto",
    "with_isolation",
]

BASE_SEEDS = (0, 1, 2)
RABBIT_SEED = 0  # the escape and fresh runs: one examples run and one full run, seed 0 (12.1, 13.5)
_EXPECTED = tuple((arm, seed) for seed in BASE_SEEDS for arm in ARMS)  # seed-major, round order
_CAUGHT, _ESCAPED, _DNR = "CAUGHT", "ESCAPED", "DID_NOT_RUN"


@dataclass(frozen=True)
class FreshOutcome:
    """One fresh candidate and the gate runs of its proof. Only ``accepted`` ones are judged."""

    rabbit_id: str
    accepted: bool
    runs: tuple[GateRunRecord, ...] = ()
    apply_error: str = ""  # git message when the patch did not apply on top of the diff
    existing: tuple[GateRunRecord, ...] = ()  # the existing-test runs of the rabbit (fix round 2b)


@dataclass(frozen=True)
class Rerun:
    """One collateral re-run: the Drill_Record's old verdict and the new run."""

    rabbit_id: str
    arm: str
    seed: int
    old_verdict: str
    run: GateRunRecord


def _result(result: str, reason: str, runs: Sequence[GateRunRecord], cause: str = "") -> ProofResult:
    return ProofResult(result, reason, cause, tuple(runs))  # type: ignore[arg-type]


def _dnr(reason: str, runs: Sequence[GateRunRecord], cause: str = "error") -> ProofResult:
    return _result("did not run", reason, runs, cause)


# ---------------------------------------------------------------------------
# test ids and the seal
# ---------------------------------------------------------------------------


def _junit_spelling(node_id: str) -> str:
    """``classname.name`` that pytest's junit report writes for a node id.

    The rule of ``_pytest.junitxml.mangle_test_address`` (pytest 9): the path before the first
    ``::`` with ``/`` read as ``.`` and a final ``.py`` cut, then the names between ``::`` up to the
    first ``[``, then the parameters in one bracket.
    """
    path, _sep, tail = node_id.partition("::")
    names, bracket, params = tail.partition("[")
    dotted = path.replace("\\", "/").replace("/", ".")
    if dotted.endswith(".py"):
        dotted = dotted[:-3]
    spelling = ".".join([dotted, *names.split("::")])
    return spelling + (f"[{params.removesuffix(']')}]" if bracket else "")


def _collect_record(run: GateRunRecord) -> JudgeRecord | None:
    """The complete collect-phase record of a run whose collect process exited with 0, or ``None``."""
    judge = run.judge
    if judge is None or len(judge) != 2:
        return None
    record = judge[0]
    return record if record.complete and not record.errors and record.exit_code == 0 else None


def _run_fault(run: GateRunRecord) -> str:
    """``""`` or the fault of the run-phase cross-check (``collection.run_fault``) of one run."""
    judge = run.judge
    if judge is None or len(judge) != 2:
        return "collection record not available"
    fault = run_fault(judge[0], judge[1], run.tests_executed, run.exit_code)
    if fault:
        return fault
    if judge[1].exit_code != run.exit_code:
        return "result cross-check failed: the judge exit status differs from the gate exit status"
    if (run.verdict == _CAUGHT and run.exit_code != 1 or
            run.verdict == _ESCAPED and run.exit_code != 0):
        return f"result cross-check failed: {run.verdict} at exit status {run.exit_code}"
    return ""


def _record_fault(run: GateRunRecord) -> str:
    """The fault that the run record's ``end`` line names, or ``""`` (fix round 2): the run's hooks,
    marks, tracer or items changed after its collection, so only the failures it saw count."""
    judge = run.judge
    if judge is None or len(judge) != 2 or not isinstance(judge[1], JudgeRecord):
        return ""
    return judge[1].fault


def _cross_check_dnr(run: GateRunRecord, fault: str, runs: Sequence[GateRunRecord]) -> ProofResult:
    """``did not run`` for a run whose run-phase cross-check failed: ``compromised`` (cause
    ``isolation``) for a cross-check difference, cause ``error`` for a missing record."""
    if fault == "collection record not available":
        return _dnr(fault, runs)
    return _dnr(f"proof isolation compromised: {fault}: {run.arm} seed {run.seed}", runs, "isolation")


def _outside(record: JudgeRecord, files: Collection[str]) -> set[tuple[str, bool]]:
    return {(i.node_id, i.selected) for i in record.items if node_file(i.node_id) not in files}


def _existing_fault(e: GateRunRecord, seal: Seal, shared: Sequence[GateRunRecord]) -> str:
    """``""`` when ``e`` stands as a run of the existing tests alone (fix round 2b), else why not.

    Both judge records are there and the collect record is complete without a collection error; no
    item of either record (selected or deselected) lies in a file of the seal; the items outside the
    New_Test_Files equal those of every ``shared`` run with a collect record (the same node ids, and
    for the same arm the same selection), and there is at least one such run. Then either the arm
    selects no existing test (the collect phase exited 5 and no run started) or the run-phase
    cross-check holds and the record names no fault. Total.
    """
    try:
        judge = e.judge
        if judge is None or len(judge) != 2 or not all(isinstance(j, JudgeRecord) for j in judge):
            return "collection record not available"
        collect, run = judge
        if not collect.complete or collect.errors:
            return "collection record not available"
        files = {node_file(s.node_id) for s in seal.items}
        if any(node_file(i.node_id) in files for i in (*collect.items, *run.items)):
            return "it holds a new test file"
        mine = _outside(collect, files)
        compared = 0
        for r in shared:
            other = _collect_record(r)
            if other is None:
                continue
            compared += 1
            theirs = _outside(other, files)
            same = theirs == mine if r.arm == e.arm else {n for n, _ in theirs} == {n for n, _ in mine}
            if not same:
                return f"its existing tests differ from those of the {r.arm} shared run"
        if not compared:
            return "no shared run to compare its existing tests with"
        if not any(selected for _n, selected in mine):
            if e.verdict == _DNR and collect.exit_code == 5 and collect.ended == (5,) and not run.started:
                return ""
            return "it selects no test and its collect phase did not exit with status 5"
        return _run_fault(e) or _record_fault(e)
    except Exception as exc:  # total: a failure to check is a fault, never a pass
        return f"existing-test run check failed: {type(exc).__name__}"


def _lost_existing(baseline: GateRunRecord, run: GateRunRecord) -> str:
    """``""`` when every test that the baseline's own record names ``passed`` reads exactly one
    ``passed`` call in ``run``'s own record (fix round 2c), else the first one that does not, with what
    it read (``no call`` for none). Both records are there: ``judge_base`` checked them before."""
    words: dict[str, list[str]] = {}
    for node, word in run.judge[1].outcomes:  # type: ignore[index]
        words.setdefault(node, []).append(word)
    for node, word in baseline.judge[1].outcomes:  # type: ignore[index]
        if word == "passed" and words.get(node) != ["passed"]:
            return f"{node} ({', '.join(words.get(node, [])) or 'no call'})"
    return ""


def _isolation_cause(fault: str) -> str:
    """``isolation`` for an existing-test run that holds Attempt code or other existing tests, or
    whose run-phase cross-check differs; ``error`` for a missing record or anything else."""
    if fault == "it holds a new test file" or fault.startswith(("its existing tests", "result")):
        return "isolation"
    return "error"


def _existing_judgement(rabbit_id: str, existing: Sequence[GateRunRecord], seal: Seal,
                        shared: Sequence[GateRunRecord]) -> tuple[str, str, str] | None:
    """``None`` when the existing-test runs stand and none caught the rabbit, else ``(state, reason,
    cause)``: ``failed`` when one that stands is ``CAUGHT``; ``did not run`` for a missing, repeated
    or extra run (cause ``error``), one that does not stand (``_isolation_cause``) and one that gave
    another verdict than ``ESCAPED`` (cause ``error``). ``DID_NOT_RUN`` stands for an arm that selects
    no existing test, or whose selected existing tests all skipped (exit status 0, nothing executed):
    no existing test can catch the rabbit there."""
    fault = _pair_fault(existing)
    if fault:
        return "did not run", f"{rabbit_id}: existing-test runs: {fault}", "error"
    faults = [(e, _existing_fault(e, seal, shared)) for e in existing]
    if any(not f and e.verdict == _CAUGHT for e, f in faults):
        return "failed", f"{rabbit_id}: caught by an existing test, not by a new one", ""
    for e, f in faults:
        if f:
            return "did not run", f"{rabbit_id}: existing-test run {e.arm}: {f}", _isolation_cause(f)
    for e in existing:
        empty = not any(i.selected for i in e.judge[0].items)  # type: ignore[index]
        quiet = e.tests_executed == 0 and e.exit_code == 0  # every selected existing test skipped
        if not (e.verdict == _ESCAPED and not empty or e.verdict == _DNR and (empty or quiet)):
            tail = f": {e.reason}" if e.reason else ""
            return "did not run", f"{rabbit_id}: existing-test run {e.arm} gave {e.verdict}{tail}", "error"
    return None


def _resolve_item(test_id: str, record: JudgeRecord) -> JudgeItem | None:
    """The one selected item of ``record`` that a failing id names, else ``None``.

    A node id must be equal to the id of exactly one item. A dotted junit spelling (the form
    ``SeededPytestGate._read_junit`` falls back to) must be the junit spelling of exactly one item.
    """
    if not isinstance(test_id, str) or not test_id:
        return None
    selected = [i for i in record.items if i.selected]
    exact = [i for i in selected if i.node_id == test_id]
    if exact:
        return exact[0] if len(exact) == 1 else None
    if "::" in test_id.split("[", 1)[0]:
        return None  # a node id that names no item; a "::" inside the parameters is a junit spelling
    dotted = [i for i in selected if _junit_spelling(i.node_id) == test_id]
    return dotted[0] if len(dotted) == 1 else None


def shared_run_veto(test_id: str, seal: Seal, run: GateRunRecord) -> bool:
    """True only when ``test_id`` is a failure of a sealed test in this shared-process run (H14).

    This is a test that a shared run may veto with, never a grant. The run's seal re-check must hold
    (its own collect record is complete, has no collection error, exited with status 0, and holds the
    seal for the run's arm), the run-phase cross-check must hold (``collection.run_fault``), the
    failing id must name exactly one item of that collect record, and that item must be in the seal.
    An old test that pytest collected under a new file (``tests/test_new.py::OldCase::test_old``) is
    not in the seal, so it never names a sealed id. The judges pass the failures of the judge's own
    record (``collection.failed_node_ids``).
    """
    try:
        return _sealed_item(test_id, seal, run) is not None
    except Exception:
        return False


def _sealed_item(test_id: str, seal: Seal, run: GateRunRecord) -> JudgeItem | None:
    record = _collect_record(run)
    if record is None or run.verdict == _DNR or seal_fault(seal, run.arm, record):
        return None
    if _run_fault(run):
        return None
    item = _resolve_item(test_id, record)
    return item if item is not None and item.node_id in {s.node_id for s in seal.items} else None


def _failures(r: GateRunRecord) -> tuple[str, ...]:
    """The failing node ids of a run by the judge's own record of its run phase, or none."""
    judge = r.judge
    if judge is None or len(judge) != 2 or not isinstance(judge[1], JudgeRecord):
        return ()
    return failed_node_ids(judge[1])


def _answer(p: PerIdRun, seal: Seal) -> tuple[str, str]:
    """The answer of a per-id run after the vetoes. The run must be the run the answer names (its arm
    and seed, a judge record of each phase) and ``collection.per_id_answer`` of those records must give
    that same answer (fix round 1, MAJOR-3); then a run that did not run, a verdict that disagrees with
    the answer (0 is ESCAPED, 1 is CAUGHT) and a failed run-phase cross-check each turn ``executed`` and
    ``caught`` into ``no evidence``. Nothing here grants an answer."""
    answer, detail = p.answer, p.detail
    if answer == "no evidence":
        return answer, detail
    judge = p.run.judge
    if p.run.arm != p.arm or p.run.seed != p.seed:
        return "no evidence", f"the per-id run is {p.run.arm} seed {p.run.seed}, not {p.arm} seed {p.seed}"
    if judge is None or len(judge) != 2:
        return "no evidence", "the per-id run has no judge record"
    again = per_id_answer(p.node_id, seal, judge[0], judge[1])
    if again[0] != answer:
        return "no evidence", f"the records of the per-id run give {again[0]}, not {answer}: {again[1]}"
    if answer == "not executed":
        return answer, detail  # status 97 gives DID_NOT_RUN at the gate; the answer needs only the status
    if p.run.verdict == _DNR:
        return "no evidence", f"the per-id run did not run: {p.run.reason}"
    want = _ESCAPED if answer == "executed" else _CAUGHT
    if p.run.verdict != want:
        return "no evidence", f"the gate verdict {p.run.verdict} disagrees with {answer}"
    fault = _run_fault(p.run)
    if fault:
        return "no evidence", fault
    return answer, detail


def is_per_id_catch(catch: CatchRuns, seal: Seal) -> bool:
    """True only for a catch by one sealed id that fails alone on the rabbit tree and passes alone on
    the base tree, before and after (H14, (4)): the id is in the seal; the three runs name that id,
    that arm and seed 0; their run labels differ (three processes); the rabbit run answers ``caught``
    and both base runs answer ``executed``, after the re-reading and the vetoes of ``_answer``. Total."""
    try:
        if catch.node_id not in {s.node_id for s in seal.items}:
            return False
        runs = (catch.rabbit, catch.base_before, catch.base_after)
        if any(p.node_id != catch.node_id or p.arm != catch.arm or p.seed != RABBIT_SEED for p in runs):
            return False
        if len({p.run.label for p in runs}) != 3:
            return False
        return (_answer(catch.rabbit, seal)[0] == "caught"
                and _answer(catch.base_before, seal)[0] == "executed"
                and _answer(catch.base_after, seal)[0] == "executed")
    except Exception:
        return False


# ---------------------------------------------------------------------------
# base
# ---------------------------------------------------------------------------


def judge_base(runs: Sequence[GateRunRecord], baseline_runs: Sequence[GateRunRecord],
               seal: Seal | None, per_id_runs: Sequence[PerIdRun]) -> ProofResult:
    """The Base_Proof: six green runs, every sealed test executed in its own process, and the
    suite grown beyond the stripped baseline.

    ``baseline_runs`` is the stripped, unpatched measurement of the same arm and seed (the
    Drill_Record is not an input). Order of faults: no seal (``did not run``, ``seal not
    available``), baseline (missing or not green: ``did not run``), a ``CAUGHT`` run whose
    run-phase cross-check fails (``did not run``), a ``CAUGHT`` run (``failed``,
    ``flaky`` when other rounds were green), a run that did not run or is incomplete (``did not
    run``), a run without its collection record or whose run-phase cross-check fails (``did not
    run``, ``proof isolation compromised: result cross-check failed`` with cause ``isolation``), a
    run whose record names a fault (``did not run``, ``proof isolation compromised: <fault>``, cause
    ``isolation``; a faulted run that the judge saw fail is ``CAUGHT`` above), a baseline that does
    not stand as a run of the existing tests alone (fix round 2b, ``_existing_fault``: ``did not
    run``), no executed test (``failed``), an existing test that passed in the baseline of the same arm
    and seed and does not read exactly one ``passed`` call in the base run (fix round 2c,
    ``_lost_existing``: ``did not run``, ``proof isolation compromised``, cause ``isolation``),
    Requirement 11.7 from the per-id runs (a missing or repeated one ``did not run``; ``caught`` or
    ``not executed`` ``failed``; ``no evidence`` ``did not run``), then the arm floor (``failed``).
    A duplicate selection is ``no evidence``, never ``failed: test not executed``.
    """
    runs = tuple(runs)
    if seal is None:
        return _dnr("seal not available", runs)
    by_base: dict[tuple[str, int], list[GateRunRecord]] = {}
    for b in baseline_runs:
        by_base.setdefault((b.arm, b.seed), []).append(b)
    for key in _EXPECTED:
        entries = by_base.get(key, [])
        if len(entries) != 1:
            return _dnr("baseline not available", runs)
        b = entries[0]
        if b.verdict != _ESCAPED:
            return _dnr(f"baseline not green under the proof boundary: {b.verdict}", runs)
        if b.tests_executed < 1:
            return _dnr("baseline not available", runs)
    baseline = {key: by_base[key][0].tests_executed for key in _EXPECTED}

    by_run: dict[tuple[str, int], list[GateRunRecord]] = {}
    for r in runs:
        by_run.setdefault((r.arm, r.seed), []).append(r)

    caught = [r for r in runs if r.verdict == _CAUGHT]
    for r in caught:
        fault = _run_fault(r)
        if fault:
            result = _cross_check_dnr(r, fault, runs)
            named = ", ".join(_failures(r)[:3])  # fix round 2c: name the tests the judge saw fail
            if named:
                result = dataclasses.replace(result, reason=f"{result.reason}: failed by the judge's own word: {named}")
            return result
    if caught:
        failing_rounds = sorted({r.seed for r in caught})
        green_rounds = [
            seed for seed in BASE_SEEDS
            if all(len(by_run.get((arm, seed), [])) == 1
                   and by_run[(arm, seed)][0].verdict == _ESCAPED for arm in ARMS)
        ]
        if green_rounds:
            return _result("failed", "flaky: " + ", ".join(f"seed {s}" for s in failing_rounds), runs)
        first = caught[0]
        ids = ", ".join(_failures(first)[:1]) or "no failing test id recorded"
        return _result("failed", f"{first.arm} seed {first.seed} was CAUGHT: {ids}", runs)

    for key in _EXPECTED:
        got = by_run.get(key, [])
        if len(got) != 1:
            what = "missing" if not got else "repeated"
            return _dnr(f"base run {what}: {key[0]} seed {key[1]}", runs)
        r = got[0]
        fault = _record_fault(r)
        if fault:
            return _cross_check_dnr(r, fault, runs)
        if r.verdict != _ESCAPED:
            tail = f": {r.reason}" if r.reason else ""
            return _dnr(f"{r.arm} seed {r.seed} gave {r.verdict}{tail}", runs)
    if len(runs) != len(_EXPECTED):
        return _dnr("base runs outside the six expected arm and seed pairs", runs)

    ordered = [by_run[key][0] for key in _EXPECTED]
    for r in ordered:
        if not r.selected_test_ids or _collect_record(r) is None or r.judge[1] is None:  # type: ignore[index]
            return _dnr("collection record not available", runs)
    for r in ordered:
        fault = _run_fault(r)
        if fault:
            return _cross_check_dnr(r, fault, runs)
    for key in _EXPECTED:
        fault = _existing_fault(by_base[key][0], seal, [by_run[key][0]])
        if fault:
            return _dnr(f"baseline {key[0]} seed {key[1]} is not a run of the existing tests alone: {fault}",
                        runs, _isolation_cause(fault))
    for r in ordered:
        if r.tests_executed < 1:
            return _result("failed", f"no test executed: {r.arm} seed {r.seed}", runs)
    for key in _EXPECTED:
        lost = _lost_existing(by_base[key][0], by_run[key][0])
        if lost:
            return _dnr("proof isolation compromised: an existing test that passed in the baseline did not "
                        f"pass: {lost}: {key[0]} seed {key[1]}", runs, "isolation")

    per_id: dict[tuple[str, str, int], list[PerIdRun]] = {}
    for p in per_id_runs:
        per_id.setdefault((p.node_id, p.arm, p.seed), []).append(p)
    expected = [(item.node_id, arm, seed) for seed in BASE_SEEDS for arm in ARMS
                for item in arm_selection(seal, arm)]
    for node_id, arm, seed in expected:
        if len(per_id.get((node_id, arm, seed), [])) != 1:
            return _dnr(f"per-id run missing: {node_id} {arm} seed {seed}", runs)
    answers = []
    for node_id, arm, seed in expected:
        p = per_id[(node_id, arm, seed)][0]
        answer, detail = _answer(p, seal)
        answers.append((node_id, arm, seed, answer, detail))
    for node_id, arm, seed, answer, _detail in answers:
        if answer == "caught":
            return _result("failed", f"{arm} seed {seed} was CAUGHT: {node_id}", runs)
        if answer == "not executed":
            return _result("failed", f"test not executed: {node_id}", runs)
    for node_id, _arm, _seed, answer, detail in answers:
        if answer != "executed":
            tail = f": {detail}" if detail else ""
            return _dnr(f"executed test evidence not available: {node_id}{tail}", runs)

    floors = arm_floor(seal)
    for r in ordered:
        floor = floors.get(r.arm)
        base_count = baseline[(r.arm, r.seed)]
        if floor not in ("above", "equal"):
            return _dnr(f"arm floor not available for {r.arm}", runs)
        ok = r.tests_executed > base_count if floor == "above" else r.tests_executed >= base_count
        if not ok:
            need = "more than" if floor == "above" else "at least"
            return _result(
                "failed",
                f"{r.arm} seed {r.seed} executed {r.tests_executed} tests, need {need} "
                f"the baseline of {base_count}", runs)
    return _result("passed", "", runs)


# ---------------------------------------------------------------------------
# escape and fresh
# ---------------------------------------------------------------------------


def _roll_up(parts: Sequence[tuple[str, str, str]], runs: Sequence[GateRunRecord],
             passed_reason: str = "") -> ProofResult:
    """Fold ``(state, reason, cause)`` parts: any ``failed`` first, then ``did not run``."""
    for state, reason, _cause in parts:
        if state == "failed":
            return _result("failed", reason, runs)
    for state, reason, cause in parts:
        if state == "did not run":
            return _dnr(reason, runs, cause or "error")
    return _result("passed", passed_reason, runs)


def _pair_fault(rs: Sequence[GateRunRecord]) -> str:
    """``""`` when ``rs`` is exactly one ``examples`` run and one ``full`` run, both with seed 0
    (Requirements 12.1 and 13.5), else what is wrong. A missing, repeated, extra or wrong-seed run
    is no evidence for the rabbit; nothing is made up in its place."""
    if (len(rs) == len(ARMS) and sorted(r.arm for r in rs) == sorted(ARMS)
            and all(type(r.seed) is int and r.seed == RABBIT_SEED for r in rs)):
        return ""
    seen = ", ".join(f"{r.arm} seed {r.seed}" for r in rs) or "no run"
    return f"expected one examples run and one full run at seed {RABBIT_SEED}, got {seen}"


def _catch_origin(r: GateRunRecord, seal: Seal) -> tuple[str, str, set[str]]:
    """Origin, first unknown id and sealed failures of a cross-checked CAUGHT run.

    The judge's own failure lines already name exact collected node ids. Only a unique
    selected item counts. A new item additionally needs a matching seal for this arm.
    """
    collect = r.judge[0]  # type: ignore[index]  # _judge_pair checked both records
    sealed = {s.node_id for s in seal.items}
    files = {node_file(s.node_id) for s in seal.items}
    selected = Counter(item.node_id for item in collect.items if item.selected)
    failures = _failures(r)
    named = {node for node in failures if node in sealed and selected[node] == 1}
    if named and not seal_fault(seal, r.arm, collect):
        return "new", "", named
    for node in failures:
        if selected[node] != 1 or node_file(node) in files:
            return "unknown", node, set()
    return ("existing" if failures else "unknown"), "", set()


def _catch_reason(c: CatchRuns | None, node_id: str, seal: Seal) -> tuple[str, str]:
    """``(state, reason)`` of a named sealed id that has no valid per-id catch."""
    if c is None:
        return "did not run", f"per-id catch run missing: {node_id}"
    rabbit, (before, b_detail), (after, a_detail) = (
        _answer(c.rabbit, seal), _answer(c.base_before, seal), _answer(c.base_after, seal))
    if before == "executed" and after == "executed":
        if rabbit[0] == "executed":
            return "failed", f"not caught by a sealed test alone: {node_id}"
        if rabbit[0] == "not executed":
            return "failed", f"test not executed on the rabbit tree: {node_id}"
        return "did not run", f"executed test evidence not available: {node_id}: {rabbit[1] or rabbit[0]}"
    which = "before" if before != "executed" else "after"
    got, why = (before, b_detail) if before != "executed" else (after, a_detail)
    return "did not run", f"base per-id run not executed ({which}): {node_id}: {got}{': ' + why if why else ''}"


def _judge_pair(rabbit_id: str, rs: Sequence[GateRunRecord], seal: Seal,
                catches: Sequence[CatchRuns], not_caught: str,
                existing: Sequence[GateRunRecord]) -> tuple[str, str, str] | None:
    """One rabbit's two shared runs and its per-id catches: ``None`` when a new test caught it, else
    ``(state, reason, cause)``.

    Order: the shape of the two shared runs (``did not run``); the run-phase cross-check of every
    ``CAUGHT`` and ``ESCAPED`` shared run (``did not run``: a missing record, or an exit status that
    the judge's own words contradict, BLOCKER-2); a ``CAUGHT`` shared answer whose
    failing ids all lie in existing tests (``failed``, even next to a catch by a new test); a
    ``CAUGHT`` shared answer of unknown provenance (``did not run``). The grant is a valid per-id
    catch (``is_per_id_catch``) of a sealed id that a ``CAUGHT`` shared run of the same arm names.
    The shared runs only veto: a valid per-id catch that no shared run names, or next to two
    ``ESCAPED`` shared runs, is ``did not run`` (``shared runs contradict the per-id catch``); a
    named id without a valid catch is ``failed`` (``not caught by a sealed test alone``) or ``did not
    run`` by ``_catch_reason``. Two ``ESCAPED`` shared runs and no per-id catch are ``failed``.
    A shared run whose record names a fault (fix round 2: its hooks, marks, tracer or items changed
    after its collection) keeps only the existing-test veto: after that check it is ``did not run``
    (``proof isolation compromised``, cause ``isolation``), whatever else it holds.
    The existing-test runs (fix round 2b, ``_existing_judgement``) come first and last: one that
    stands and is ``CAUGHT`` fails the rabbit before anything else, and a grant by a new test is
    ``did not run`` unless both stand and caught nothing.
    """
    judged = _existing_judgement(rabbit_id, existing, seal, rs)
    if judged is not None and judged[0] == "failed":
        return judged
    fault = _pair_fault(rs)
    if fault:
        return "did not run", f"{rabbit_id}: {fault}", "error"
    for r in rs:
        fault = _run_fault(r) if r.verdict in (_CAUGHT, _ESCAPED) else ""
        if fault:
            result = _cross_check_dnr(r, fault, ())
            return "did not run", f"{rabbit_id}: {result.reason}", result.cause
    caught = [(r, *_catch_origin(r, seal)) for r in rs if r.verdict == _CAUGHT]
    if any(origin == "existing" for _r, origin, _i, _named in caught):
        return "failed", f"{rabbit_id}: caught by an existing test, not by a new one", ""
    for r in rs:
        fault = _record_fault(r)
        if fault:
            result = _cross_check_dnr(r, fault, ())
            return "did not run", f"{rabbit_id}: {result.reason}", result.cause
    for r, origin, first, _named in caught:
        if origin == "unknown":
            what = (f"caught by a test of unknown provenance: {first}" if first
                    else "caught with no failing test id recorded, so its provenance is unknown")
            return "did not run", f"{rabbit_id}: {r.arm} {what}", "error"
    mine = [c for c in catches if c.rabbit_id == rabbit_id]
    named = {(r.arm, node) for r, _origin, _i, nodes in caught for node in nodes}
    good = [c for c in mine if is_per_id_catch(c, seal)]
    if any((c.arm, c.node_id) in named for c in good):
        return judged  # the grant stands only next to existing-test runs that stand and caught nothing
    if good:
        return ("did not run",
                f"{rabbit_id}: shared runs contradict the per-id catch: {good[0].node_id}", "error")
    if named:
        parts = [_catch_reason(c, c.node_id, seal) for c in mine if (c.arm, c.node_id) in named]
        if not parts:
            parts.append(_catch_reason(None, min(named)[1], seal))
        for state, reason in parts:
            if state == "failed":
                return "failed", f"{rabbit_id}: {reason}", ""
        return "did not run", f"{rabbit_id}: {parts[0][1]}", "error"
    odd = next((r for r in rs if r.verdict != _ESCAPED), None)
    if odd is not None:
        tail = f": {odd.reason}" if odd.reason else ""
        return "did not run", f"{rabbit_id}: {odd.arm} gave {odd.verdict}{tail}", "error"
    if any(_answer(c.rabbit, seal)[0] == "caught" for c in mine):
        return "did not run", f"{rabbit_id}: shared runs contradict the per-id catch", "error"
    return "failed", f"{rabbit_id}: {not_caught}", ""


def judge_escape(per_rabbit: Mapping[str, Sequence[GateRunRecord]], seal: Seal,
                 catches: Sequence[CatchRuns] = (),
                 existing: Mapping[str, Sequence[GateRunRecord]] | None = None) -> ProofResult:
    """The Escape_Proof: every escaped rabbit is caught, and caught by a new test (Req 12.1-12.6).

    Each rabbit needs exactly one ``examples`` run and one ``full`` run at seed 0; the stored runs
    are the runs as given (the shared runs, then the existing-test runs). A catch counts only through
    ``is_per_id_catch`` (``catches`` holds the one-id runs), and only next to the rabbit's
    existing-test runs (``existing``, fix round 2b); a rabbit without them never passes. See
    ``_judge_pair`` for the order of the per-rabbit rules.
    """
    existing = existing or {}
    all_runs = [r for rs in per_rabbit.values() for r in rs]
    all_runs += [r for rs in existing.values() for r in rs]
    if seal is None:
        return _dnr("seal not available", all_runs)
    if not per_rabbit:
        return _dnr("no escaped rabbit to test", all_runs)
    parts: list[tuple[str, str, str]] = []
    for rabbit_id, rs in per_rabbit.items():
        part = _judge_pair(rabbit_id, tuple(rs), seal, catches, "not caught by any new test",
                           tuple(existing.get(rabbit_id, ())))
        if part is not None:
            parts.append(part)
    return _roll_up(parts, all_runs)


def accept_fresh(patch_id: str, drill_patch_ids: Collection[str]) -> bool:
    """The novelty test (Requirement 13.4): a non-empty patch id absent from the Drill_Record."""
    return isinstance(patch_id, str) and bool(patch_id) and patch_id not in drill_patch_ids


def judge_fresh(fresh: Sequence[FreshOutcome], seal: Seal,
                catches: Sequence[CatchRuns] = ()) -> ProofResult:
    """The Fresh_Proof: at least one accepted fresh rabbit, each caught only through new tests.

    Requirement 13.6: every accepted rabbit needs a valid per-id catch (``is_per_id_catch``) of a
    sealed id that a ``CAUGHT`` shared run names, next to its existing-test runs (``existing``, fix
    round 2b), so an answer whose ids all name existing tests fails and an answer of unknown
    provenance did not run. A patch that did not apply comes first; then the run shape of
    Requirement 13.5.
    """
    all_runs = [r for f in fresh for r in (*f.runs, *f.existing)]
    if seal is None:
        return _dnr("seal not available", all_runs)
    accepted = [f for f in fresh if f.accepted]
    if not accepted:
        return _result("failed", "no fresh rabbit proven", all_runs)
    parts: list[tuple[str, str, str]] = []
    for f in accepted:
        if f.apply_error:
            parts.append(("did not run", f"{f.rabbit_id}: patch did not apply: {f.apply_error}", "error"))
            continue
        part = _judge_pair(f.rabbit_id, tuple(f.runs), seal, catches, "not caught by the new tests",
                           f.existing)
        if part is not None:
            parts.append(part)
    return _roll_up(parts, all_runs)


# ---------------------------------------------------------------------------
# collateral
# ---------------------------------------------------------------------------


def judge_collateral(reruns: Sequence[Rerun]) -> ProofResult:
    """The Collateral_Proof: every earlier catch is still a catch.

    A re-run counts only when its run repeats the arm and the seed of the recorded answer
    (Requirement 14.1). Among those, any re-run that is not ``CAUGHT`` (``ESCAPED``,
    ``DID_NOT_RUN``, ``BLOCKED_ELSEWHERE``) is named with rabbit id, arm, seed, old and new verdict
    and fails the proof. A re-run of another arm or seed is no evidence: it is neither a catch nor
    an improvement, and it makes the proof ``did not run`` when nothing failed. An improvement (an
    old verdict that was not ``CAUGHT``, now ``CAUGHT``) is recorded in the reason of a passed
    proof and is never a failure. The stored runs are the runs as given.
    """
    runs = [r.run for r in reruns]
    if not reruns:
        return _dnr("no collateral reruns", runs)
    same = [r for r in reruns if (r.run.arm, r.run.seed) == (r.arm, r.seed)]
    lost = [f"{r.rabbit_id} {r.arm} seed {r.seed}: {r.old_verdict} -> {r.run.verdict}"
            for r in same if r.run.verdict != _CAUGHT]
    if lost:
        return _result("failed", "lost catch: " + "; ".join(lost), runs)
    odd = [f"{r.rabbit_id} {r.arm} seed {r.seed} ran as {r.run.arm} seed {r.run.seed}"
           for r in reruns if (r.run.arm, r.run.seed) != (r.arm, r.seed)]
    if odd:
        return _dnr("re-run does not repeat the recorded arm and seed: " + "; ".join(odd), runs)
    for entry in reruns:
        fault = _run_fault(entry.run) or _record_fault(entry.run)
        if fault:
            return _cross_check_dnr(entry.run, fault, runs)
    better = [f"{r.rabbit_id} {r.arm} seed {r.seed}: {r.old_verdict} -> CAUGHT"
              for r in reruns if r.old_verdict != _CAUGHT]
    return _result("passed", ("improved: " + "; ".join(better)) if better else "", runs)


# ---------------------------------------------------------------------------
# isolation
# ---------------------------------------------------------------------------


def isolation_fault(f: IsolationFacts) -> str:
    effective = WorktreeIso.from_evidence(f.role, f.required, f.result, f.self_test, f.canary_result)
    if not effective.required or effective.result == "enforced":
        return ""
    return f"proof isolation {effective.result}" + (f": {f.reason}" if f.reason else "")


def with_isolation(result: ProofResult, facts: Sequence[IsolationFacts]) -> ProofResult:
    """Requirement 22.5: a required worktree whose isolation is not ``enforced`` voids the proof.

    The proof becomes ``did not run`` with the reason ``proof isolation <result>: <detail>``
    and cause ``isolation``, whatever the judge said, and every stored run becomes
    ``DID_NOT_RUN`` with no failing ids (no ``CAUGHT`` is kept). A worktree with ``required``
    false never does this. With every required worktree enforced the result is returned as is.
    """
    reason = next((why for f in facts if (why := isolation_fault(f))), "")
    if not reason:
        return result
    voided = tuple(
        dataclasses.replace(
            r, verdict=_DNR, exit_code=None, tests_executed=0, failing_test_ids=(),
            executed_test_ids=(), selected_test_ids=(), judge=None, reason=reason)
        for r in result.runs
    )
    return ProofResult("did not run", reason, "isolation", voided)
