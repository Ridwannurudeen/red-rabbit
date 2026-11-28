"""Planter bridge regressions (hardener task 1.x review fixes).

Only inert stand-in data is used. No planter session starts: the planter stage of the breeder is
replaced by a test double, and ``load_planter_record`` returns plain objects. Two groups go
further and stay inert: the combined-check tests run the pipeline's real ``stage_combined`` with
its worktree-and-pytest helper replaced by fixed ``WitnessRun`` results, and the size tests feed
a real ``plantrecord.dumps`` record to the real ``plantrecord.loads``. The pipeline's own
dataclasses (``RunContext``, ``WitnessState``, ``PlanterState``) are real.
"""

from __future__ import annotations

import contextlib
import hashlib
import inspect
import os
import shutil
import sys
from types import SimpleNamespace

import pytest

from redrabbit.drill import DrillLedger
from redrabbit.hardener import fresh, planterbridge, proofarea
from redrabbit.hardener.fresh import FreshRequest
from redrabbit.hardener.planterbridge import PlanterBreeder

BASE = "b" * 40
REPARSE = 0x400


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class World:
    """A planter out folder with stand-in witnesses plus the request that points at it."""

    def __init__(self, tmp_path, monkeypatch, entries, hole=1, taken=("orig-a",), base=BASE):
        self.out = tmp_path / "out"
        self.folder = self.out / "witnesses"
        self.folder.mkdir(parents=True)
        (self.out / "planter-record.json").write_text("{}", encoding="utf-8")
        self.entries = entries
        self.base = base
        self.hole = hole
        self.ledger = DrillLedger()
        self.taken = frozenset(taken)
        self.criteria = tuple(SimpleNamespace(id=e["id"]) for e in entries)
        self.monkeypatch = monkeypatch
        self.write()

    def write(self):
        promises = []
        for pos, e in enumerate(self.entries, start=1):
            e.setdefault("valid", True)
            e.setdefault("data", f"def test_w{pos}():\n    assert True\n".encode())
            if e.get("file_on_disk", True) and e["data"] is not None:
                (self.folder / f"test_w{pos}.py").write_bytes(e["data"])
            sha = e.get("sha", _sha(e["data"]) if e["data"] is not None else "0" * 64)
            witness = None
            if e["valid"] is not None:
                card = None
                if e.get("card") is not None:
                    card = SimpleNamespace(file=f"witnesses/card_w{pos}.json", situations=tuple(e["card"]))
                witness = SimpleNamespace(
                    file=e.get("file", f"witnesses/test_w{pos}.py"), sha256=sha, valid=e["valid"],
                    invalid_reason=e.get("reason", ""), card=card,
                )
            promises.append(SimpleNamespace(promise_id=e["id"], position=pos, witness=witness))
        record = SimpleNamespace(run=SimpleNamespace(base_commit=self.base), promises=promises)
        self.monkeypatch.setattr(planterbridge, "load_planter_record", lambda text: record)

    def request(self, taken=None):
        crit = self.criteria[self.hole - 1]
        spec = SimpleNamespace(criteria=self.criteria, spec_rel=".kiro/specs/x", sha256="0" * 64)
        return FreshRequest(
            repo=self.out.parent / "repo", base_commit=BASE, spec=spec, promise=crit, position=self.hole,
            count=3, planter_out=self.out, kiro_cli=("kiro-cli",), drill_patch_ids=frozenset(),
            ledger=self.ledger,
            taken_ids=frozenset(self.taken | self.ledger.planted_ids | set(self.ledger.plant_errors))
            if taken is None else frozenset(taken),
        )


def entries(n=3, over=None):
    over = over or {}
    return [{"id": f"P{i}", **over.get(i, {})} for i in range(1, n + 1)]


class Double(PlanterBreeder):
    """Replaces the two stage calls. ``script`` is a list of candidate outcomes in slot order."""

    def __init__(self, script=(), combined_green=True, failing=(), sessions=(), raise_after=None, fault=None):
        super().__init__()
        self.script, self.combined_green, self.failing = list(script), combined_green, set(failing)
        self.sessions, self.raise_after = list(sessions), raise_after
        self.fault = fault  # raised after candidate ``raise_after``; KeyboardInterrupt when None
        self.combined_calls = 0
        self.planter_calls = 0
        self.seen: dict = {}

    def stage_combined(self, *, ctx):
        self.combined_calls += 1
        self.seen["witnesses"] = {
            pid: (w.file_name, w.original_source, w.source) for pid, w in ctx.witnesses.items() if w.valid
        }
        self.seen["selected"] = tuple(ctx.plan.selected_ids)
        if not self.combined_green:
            ctx.stop_reason = "base red"
        return self.combined_green

    def stage_planter(self, *, ctx, promise):
        from redrabbit.planter import pipeline

        self.planter_calls += 1
        pos = ctx.witnesses[promise.id].position
        state = pipeline.PlanterState(promise=promise, position=pos)
        ctx.planters[promise.id] = state
        state.session_state = "ran"
        ctx.sessions.extend(self.sessions)
        valid = {pid for pid, w in ctx.witnesses.items() if w.valid and w.source is not None}
        others = [pid for pid in ctx.plan.selected_ids if pid != promise.id and pid in valid]
        for k, how in enumerate(self.script, start=1):
            rid = f"p{pos}-r{k}"
            c = pipeline.CandidateOutcome(rid, promise.id, pos, k, f"slot{k}")
            c.diff, c.patch_id = f"diff {rid}\n", f"patch-{rid}"
            c.reached_proof = True
            state.candidates.append(c)
            ctx.ledger.worktree_paths.append(f"/inert/{rid}")
            if how == "applied":
                ctx.ledger.planted_ids.add(rid)
                tripped = [o for o in others if o in self.failing]
                if tripped:
                    c.kind, c.stage, c.reason = "collateral", "isolation", "also fails " + ",".join(tripped)
                else:
                    c.kind = "rabbit"
            elif how == "git_error":
                ctx.ledger.plant_errors[rid] = f"error: patch failed: {rid}"
                c.kind, c.stage, c.reason = "refused", "apply", f"patch did not apply: error: patch failed: {rid}"
            elif how == "infra":
                c.kind, c.stage, c.reason = "did_not_run", "did not run", "OSError: inert disk fault"
            if self.raise_after == k:
                raise self.fault if self.fault is not None else KeyboardInterrupt
        return state


# --- 1. proof eligibility and provenance ------------------------------------------------

def test_every_valid_witness_is_preloaded_selected_and_byte_exact(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, entries(3))
    b = Double(script=["applied"])
    result = b.breed(w.request())
    assert result.available and not result.error
    assert b.seen["selected"] == ("P1", "P2", "P3")
    assert set(b.seen["witnesses"]) == {"P1", "P2", "P3"}
    for pos, pid in enumerate(("P1", "P2", "P3"), start=1):
        data = (w.folder / f"test_w{pos}.py").read_bytes()
        assert b.seen["witnesses"][pid] == (f"test_w{pos}.py", data, data.decode("utf-8"))
    assert b.planter_calls == 1  # only the requested promise's session


def test_other_witness_failing_makes_candidate_collateral_not_a_fresh_rabbit(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, entries(3))
    result = Double(script=["applied"], failing={"P3"}).breed(w.request())
    (cand,) = result.candidates
    assert not cand.accepted and cand.reject_stage == "isolation"


def test_altered_witness_bytes_refuse_the_run(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, entries(3))
    (w.folder / "test_w3.py").write_bytes(b"def test_w3():\n    assert False\n")  # after the record
    b = Double(script=["applied"])
    result = b.breed(w.request())
    assert not result.available and result.candidates == ()
    assert fresh.unavailable_reason_of(result) == result.unavailable_reason != ""
    assert b.planter_calls == 0 and b.combined_calls == 0
    assert w.ledger.planted_ids == set() and w.ledger.worktree_paths == []


@pytest.mark.parametrize("bad", [
    "witnesses/../test_w2.py", "witnesses/test_w9.py", "witnesses/sub/test_w2.py",
    "test_w2.py", "witnesses\\test_w2.py", "/etc/passwd", "C:/Windows/win.ini", "witnesses/TEST_W2.PY",
])
def test_wrong_or_outside_witness_path_is_refused(tmp_path, monkeypatch, bad):
    w = World(tmp_path, monkeypatch, entries(3, {2: {"file": bad}}))
    b = Double(script=["applied"])
    result = b.breed(w.request())
    assert not result.available
    assert b.planter_calls == 0


def test_hash_of_other_promises_witness_is_not_accepted_in_its_place(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, entries(2))
    (w.folder / "test_w2.py").write_bytes(b"x = 1\n")
    w.entries[1]["sha"] = _sha((w.folder / "test_w1.py").read_bytes())
    w.write()
    (w.folder / "test_w2.py").write_bytes(b"x = 1\n")
    assert not Double(script=["applied"]).breed(w.request()).available


def test_missing_witness_file_of_a_valid_entry_refuses(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, entries(3))
    (w.folder / "test_w2.py").unlink()
    assert not Double(script=["applied"]).breed(w.request()).available


def test_duplicate_or_mismatched_position_refuses(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, entries(2))
    crit = w.criteria
    w.criteria = (crit[1], crit[0])  # record position 1 is P1, the spec says P2
    assert not Double(script=["applied"]).breed(w.request()).available


def test_card_must_match_the_record(tmp_path, monkeypatch):
    card = b'{"situations": ["a", "b"]}'
    w = World(tmp_path, monkeypatch, entries(2, {1: {"card": ["a", "b"]}}))
    (w.folder / "card_w1.json").write_bytes(card)
    b = Double(script=["applied"])
    assert b.breed(w.request()).available
    (w.folder / "card_w1.json").write_bytes(b'{"situations": ["a"]}')
    assert not Double(script=["applied"]).breed(w.request()).available
    (w.folder / "card_w1.json").unlink()
    assert not Double(script=["applied"]).breed(w.request()).available


def test_reparse_alias_of_a_witness_is_refused_without_reading(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, entries(3))
    real = os.lstat

    def fake(path, *a, **k):
        st = real(path, *a, **k)
        if str(path).endswith("test_w2.py"):
            return SimpleNamespace(st_mode=st.st_mode, st_file_attributes=REPARSE, st_ino=st.st_ino,
                                   st_dev=st.st_dev, st_size=st.st_size)
        return st

    monkeypatch.setattr(proofarea, "_lstat", fake)
    b = Double(script=["applied"])
    assert not b.breed(w.request()).available
    assert b.planter_calls == 0


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need no privilege on Linux only")
def test_symlink_witness_and_symlink_folder_are_refused(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, entries(2))
    inert = tmp_path / "elsewhere.py"
    inert.write_bytes((w.folder / "test_w2.py").read_bytes())
    (w.folder / "test_w2.py").unlink()
    (w.folder / "test_w2.py").symlink_to(inert)
    assert not Double(script=["applied"]).breed(w.request()).available
    (w.folder / "test_w2.py").unlink()
    inert.rename(w.folder / "test_w2.py")
    assert Double(script=["applied"]).breed(w.request()).available
    moved = tmp_path / "moved"
    w.folder.rename(moved)
    w.folder.symlink_to(moved, target_is_directory=True)
    assert not Double(script=["applied"]).breed(w.request()).available


@pytest.mark.skipif(sys.platform == "win32", reason="FIFOs are a Linux case")
def test_fifo_witness_is_refused_without_blocking(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, entries(2))
    (w.folder / "test_w2.py").unlink()
    os.mkfifo(w.folder / "test_w2.py")
    assert not Double(script=["applied"]).breed(w.request()).available


def test_combined_cache_follows_the_exact_witness_set(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, entries(3))
    b = Double(script=["applied"])
    first = b.breed(w.request())
    b.breed(w.request())
    assert b.combined_calls == 1  # same base, same set: one combined run
    assert first.evidence.base_commit == BASE and first.evidence.combined == "green"
    assert [x[0] for x in first.evidence.witnesses] == ["P1", "P2", "P3"]
    assert first.evidence.witnesses[1][2] == _sha((w.folder / "test_w2.py").read_bytes())
    # one witness is changed by a newer planter run: the old result must not be reused
    w.entries[2]["data"] = b"def test_w3():\n    assert 1 == 1\n"
    w.write()
    b.breed(w.request())
    assert b.combined_calls == 2
    # one witness becomes excluded: the set changes again
    w.entries[2]["valid"] = False
    w.entries[2]["reason"] = "red on base"
    w.write()
    third = b.breed(w.request())
    assert b.combined_calls == 3
    assert [x[0] for x in third.evidence.witnesses] == ["P1", "P2"]
    assert third.evidence.excluded == (("P3", "red on base"),)


def test_red_combined_result_is_not_reused_for_a_different_set(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, entries(3))
    b = Double(script=["applied"], combined_green=False)
    r = b.breed(w.request())
    assert r.unavailable_reason == fresh.REASON_WITNESSES_RED and r.evidence.combined == "red"
    w.entries[1]["valid"] = False
    w.write()
    b.combined_green = True
    r2 = b.breed(w.request())
    assert r2.available and b.combined_calls == 2 and r2.evidence.combined == "green"


def test_pins_still_match_the_merged_planter():
    assert planterbridge.verify_pins() == []
    assert planterbridge.STAGE_PLANTER_PARAMS == ("ctx", "promise")
    assert planterbridge.STAGE_WITNESS_PARAMS == ("ctx", "promise")
    assert planterbridge.STAGE_COMBINED_PARAMS == ("ctx",)


# --- 1b. the combined check: one global result, one answer per promise --------------------------

def inert_combined(monkeypatch, script):
    """Replace only the worktree-and-pytest helper that the native ``stage_combined`` calls.

    The rest of ``pipeline.stage_combined`` is the real merged code: ``judge_combined``, the
    exclusion of a failing witness with ``COMBINED_REASON``, the second run of the survivors, the
    ``base red`` stop and the infrastructure branch. ``script`` holds one step per combined run:
    the set of witness modules whose tests fail, or an exception to raise. Runs after the last
    step are green. Returns the list of the witness modules that each run was given.
    """
    from redrabbit.planter import pipeline
    from redrabbit.planter.witnessrun import WitnessRun

    steps = list(script)
    calls = []

    def fake(ctx, valid):
        modules = tuple(w.module for w in valid)
        step = steps[len(calls)] if len(calls) < len(steps) else set()
        calls.append(modules)
        if isinstance(step, BaseException):
            raise step
        failing = tuple(f"{m}.py::test_inert" for m in modules if m in step)
        run = WitnessRun(exit_code=1 if failing else 0, selected=len(modules), executed=len(modules), skipped=0,
                         deselected=0, failing_test_ids=failing, timed_out=False, duration_seconds=0.0,
                         stdout_excerpt="")
        ctx.combined_runs.append(run)
        return run

    def no_pytest(*_a, **_k):
        raise AssertionError("no real witness run may start")

    monkeypatch.setattr(pipeline, "_combined", fake)
    monkeypatch.setattr(pipeline, "run_witnesses_together", no_pytest)
    return calls


class NativeCombined(Double):
    """``Double`` with the pipeline's real ``stage_combined``; its witness runs come from ``inert_combined``."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.planted_for: list[str] = []

    def stage_combined(self, *, ctx):
        self.combined_calls += 1
        return PlanterBreeder.stage_combined(self, ctx=ctx)

    def stage_planter(self, *, ctx, promise):
        self.planted_for.append(promise.id)
        self.seen.setdefault("planter_valid", []).append(
            tuple(sorted(pid for pid, w in ctx.witnesses.items() if w.valid)))
        return super().stage_planter(ctx=ctx, promise=promise)


@pytest.mark.parametrize("order", [("P1", "P2"), ("P2", "P1")], ids=["P1-then-P2", "P2-then-P1"])
def test_combined_survivors_answer_each_promise_in_either_call_order(tmp_path, monkeypatch, order):
    from redrabbit.planter import pipeline

    source = inspect.getsource(pipeline.stage_combined)
    assert "_combined(ctx, valid)" in source and "_combined(ctx, remaining)" in source  # the double sits there
    w = World(tmp_path, monkeypatch, entries(3))
    runs = inert_combined(monkeypatch, [{"test_w1"}])  # P1 fails together with the others; the survivors pass
    b = NativeCombined(script=["applied"])
    got = {}
    for pid in order:  # the same unchanged evidence, one shared breeder
        w.hole = int(pid[1:])
        got[pid] = b.breed(w.request())
    assert b.combined_calls == 1
    assert runs == [("test_w1", "test_w2", "test_w3"), ("test_w2", "test_w3")]
    assert b.planted_for == ["P2"]  # P1 never enters the planter stage, P2 enters it once
    assert b.seen["planter_valid"] == [("P2", "P3")]
    p1, p2 = got["P1"], got["P2"]
    # The global evidence: the same for both promises, whatever the order.
    assert p1.evidence == p2.evidence
    sha = {pos: _sha((w.folder / f"test_w{pos}.py").read_bytes()) for pos in (2, 3)}
    assert p1.evidence.base_commit == BASE and p1.evidence.combined == "green"
    assert p1.evidence.witnesses == (("P2", 2, sha[2]), ("P3", 3, sha[3]))
    assert p1.evidence.excluded == (("P1", pipeline.COMBINED_REASON),)
    # The answer for each promise.
    assert p1.available and p1.unavailable_reason == fresh.REASON_WITNESSES_RED and p1.error == ""
    assert fresh.fresh_proof_outcome(p1) == ("did not run", "unavailable", fresh.REASON_WITNESSES_RED)
    assert p1.candidates == () and p1.indeterminate == ()
    assert p1.sessions_started == 0 and p1.guard_refusal_count == 0  # no planter stage: a known zero
    assert p2.available and p2.unavailable_reason == "" and p2.error == ""
    (c,) = p2.candidates
    assert (c.planter_rabbit_id, c.rabbit_id, c.accepted) == ("p2-r1", "fresh-p2-P2-r1", True)
    assert w.ledger.planted_ids == {"fresh-p2-P2-r1"} and w.ledger.plant_errors == {}


def test_an_infrastructure_failure_in_the_check_is_never_cached(tmp_path, monkeypatch):
    from redrabbit.planter import pipeline

    w = World(tmp_path, monkeypatch, entries(3))
    runs = inert_combined(monkeypatch, [{"test_w1"}, OSError("inert disk fault"), {"test_w1"}])
    b = NativeCombined(script=["applied"])
    w.hole = 1
    first = b.breed(w.request())
    # The survivor run did not complete, so the check as a whole has no result.
    assert first.evidence.combined == "error" and first.evidence.witnesses == ()
    assert ("P1", pipeline.COMBINED_REASON) in first.evidence.excluded
    assert {pid for pid, _ in first.evidence.excluded} == {"P1", "P2", "P3"}
    # P1's own witness failed in a run that completed: red for P1 alone.
    assert first.unavailable_reason == fresh.REASON_WITNESSES_RED and first.error == ""
    w.hole = 2
    second = b.breed(w.request())
    assert b.combined_calls == 2 and len(runs) == 4  # nothing was cached: the check ran again
    assert second.available and second.unavailable_reason == "" and second.error == ""
    assert second.evidence.combined == "green" and b.planted_for == ["P2"]


def test_a_promise_asked_during_a_failed_check_gets_an_error_not_red(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, entries(3))
    inert_combined(monkeypatch, [OSError("inert disk fault")])  # the first combined run cannot start
    b = NativeCombined(script=["applied"])
    w.hole = 2
    first = b.breed(w.request())
    assert first.error == "planter error: OSError: inert disk fault" and first.unavailable_reason == ""
    assert fresh.fresh_proof_outcome(first)[:2] == ("did not run", "error")
    assert first.evidence.combined == "error" and b.planted_for == []
    second = b.breed(w.request())
    assert b.combined_calls == 2 and second.evidence.combined == "green" and b.planted_for == ["P2"]


def test_a_combined_stage_that_raises_is_an_error_and_is_not_cached(tmp_path, monkeypatch):
    # Companion: an exception the stage does not catch is no success, no red, and is not cached.
    class Raises(NativeCombined):
        def stage_combined(self, *, ctx):
            if self.combined_calls == 0:
                self.combined_calls += 1
                raise RuntimeError("inert combined fault")  # not one of the errors the stage catches
            return super().stage_combined(ctx=ctx)

    w = World(tmp_path, monkeypatch, entries(2))
    inert_combined(monkeypatch, [])
    b = Raises(script=["applied"])
    first = b.breed(w.request())
    assert first.error == "planter error: RuntimeError: inert combined fault" and first.unavailable_reason == ""
    assert first.evidence.combined not in ("green", "red") and b.planted_for == []
    assert first.sessions_started == 0 and first.guard_refusal_count == 0  # no planter stage: known zero
    second = b.breed(w.request())
    assert b.combined_calls == 2 and second.evidence.combined == "green" and b.planted_for == ["P1"]


@pytest.mark.parametrize("cause", ["removal", "escape"])
def test_a_run_stopped_during_the_check_starts_no_planter_and_is_not_cached(tmp_path, monkeypatch, cause):
    from redrabbit import procguard
    from redrabbit.planter import pipeline
    from redrabbit.planter.witnessrun import WitnessRun

    w = World(tmp_path, monkeypatch, entries(2))
    escaped: list[str] = []
    monkeypatch.setattr(procguard, "escapes_pending", lambda: list(escaped))
    calls = []

    def green_with_a_fault(ctx, valid):
        calls.append(len(valid))
        if len(calls) == 1:
            if cause == "removal":
                ctx.removal_error = "inert removal fault"
                pipeline._note_stop(ctx)  # what the pipeline does after a failed worktree removal
            else:
                escaped.append("inert process escaped")
        run = WitnessRun(0, len(valid), len(valid), 0, 0, (), False, 0.0, "")
        ctx.combined_runs.append(run)
        return run

    monkeypatch.setattr(pipeline, "_combined", green_with_a_fault)
    b = NativeCombined(script=["applied"])
    first = b.breed(w.request())
    assert b.planted_for == [] and first.candidates == () and first.stopped
    assert first.sessions_started == 0 and first.guard_refusal_count == 0
    if cause == "removal":
        assert first.cleanup_error == "inert removal fault"
    second = b.breed(w.request())
    assert b.combined_calls == 2 and b.planted_for == ["P1"]
    assert second.available and not second.stopped and len(second.candidates) == 1


# --- 1c. sizes: the whole planter record and the single files --------------------------------

def _native_planter_out(tmp_path, n=2, sessions=0):
    """A Planter_Out written the way the planter writes it: real witness bytes and a real record.

    The record is built from the planter's own dataclasses and serialised by ``plantrecord.dumps``;
    ``sessions`` session entries with a 2000-character excerpt (the planter's cap) make it large.
    """
    from redrabbit import outfiles
    from redrabbit.planter import plantrecord as pr
    from redrabbit.planter import usage

    out = tmp_path / "out"
    (out / "witnesses").mkdir(parents=True)
    green = pr.RunSummary(0, 1, 1, (), "green", 0.25)
    promises = []
    for pos in range(1, n + 1):
        data = f"def test_w{pos}():\n    assert True\n".encode("utf-8")
        outfiles.write_bytes_file(out / "witnesses" / f"test_w{pos}.py", data)
        witness = pr.WitnessEntry(
            file=f"witnesses/test_w{pos}.py", original_file=f"witnesses/test_w{pos}.py", sha256=_sha(data),
            valid=True, invalid_reason="", runs=(green, green, green), pruned=(), pruned_runs=None, card=None,
            combined=pr.RunSummary(0, n, n, (), "green", 0.5),
        )
        promises.append(pr.PromiseEntry(
            f"P{pos}", pos, f"WHEN input {pos} arrives THEN the system SHALL keep it", pr.STATE_NOT_TESTED,
            "no rabbit bred", f"p{pos}-r1: own witness: bug is not real (exit code 0)", witness, (), ()))
    excerpt = ("inert session output line\n" * 100)[:2000]
    entries_ = tuple(
        pr.SessionEntry("witness", f"P{1 + i % n}", "red-rabbit-witness", ("kiro-cli", "chat", "sha256:" + "0" * 64),
                        "ran", True, "", 10.0, excerpt, ())
        for i in range(sessions)
    )
    run = pr.RunInfo(
        status="completed", spec_folder=".kiro/specs/x", base_commit=BASE, requirements_sha256="0" * 64,
        per_promise=3, promises=None, controls=False, kiro_cli=("kiro-cli",),
        started_at="2026-11-25T00:00:00+00:00", ended_at="2026-11-25T01:00:00+00:00", python="3.12.10",
        pytest="9.2.0", hypothesis="6.150.0", git="git version 2.47.0", test_path_rule="inert rule",
        source_rule="inert rule", isolation="full", isolation_notes=pr.ISOLATION_NOTES, notes=(pr.BUG_SHAPE_NOTE,),
    )
    cost = pr.CostBlock(pr.SessionCounts(sessions, 0, 0, sessions), None, None, {}, None,
                        ("kiro-cli", *usage.USAGE_ARGS))
    record = pr.PlanterRecord(run, pr.StripInfo(None, None, None, None), tuple(promises), None, entries_, cost,
                              pr.HeadcountFigures("passed", 0, 0, ""))
    text = pr.dumps(record)
    assert pr.dumps(pr.loads(text)) == text  # a genuine native serialisation
    outfiles.write_text_file(out / pr.RECORD_FILE, text)
    return out, text


@pytest.mark.parametrize("sessions", [0, 2000], ids=["small-record", "record-over-4-MiB"])
def test_a_valid_native_record_of_any_size_goes_through_the_real_parser(tmp_path, sessions):
    out, text = _native_planter_out(tmp_path, n=2, sessions=sessions)
    if sessions:
        assert len(text.encode("utf-8")) > 4 * 1024 * 1024
    criteria = (SimpleNamespace(id="P1"), SimpleNamespace(id="P2"))
    spec = SimpleNamespace(criteria=criteria, spec_rel=".kiro/specs/x", sha256="0" * 64)
    req = FreshRequest(
        repo=tmp_path / "repo", base_commit=BASE, spec=spec, promise=criteria[0], position=1, count=3,
        planter_out=out, kiro_cli=("kiro-cli",), drill_patch_ids=frozenset(), ledger=DrillLedger(),
        taken_ids=frozenset({"orig-a"}),
    )
    b = Double(script=["applied"])
    r = b.breed(req)  # load_planter_record is the real plantrecord.loads here
    assert r.available and r.error == "" and r.unavailable_reason == ""
    assert [x[:2] for x in r.evidence.witnesses] == [("P1", 1), ("P2", 2)]
    assert r.evidence.witnesses[1][2] == _sha((out / "witnesses" / "test_w2.py").read_bytes())
    assert b.planter_calls == 1


@pytest.mark.parametrize("which", ["witness", "card"])
def test_single_files_keep_the_native_size_limits(tmp_path, monkeypatch, which):
    from redrabbit.planter import session, witness

    if which == "witness":
        limit = witness.MAX_WITNESS_BYTES  # a larger file fails the planter's own witness check

        def sized(n):
            head = b"def test_w2():\n    assert True\n#"
            return head + b"x" * (n - len(head) - 1) + b"\n"

        w = World(tmp_path, monkeypatch, entries(2, {2: {"data": sized(limit)}}))
        assert Double(script=["applied"]).breed(w.request()).available
        w.entries[1]["data"] = sized(limit + 1)
        w.write()
    else:
        limit = session.MAX_FILE_BYTES  # the planter never reads more of a card

        def sized(n):
            body = b'{"situations": ["a"]}'
            return body + b" " * (n - len(body))

        w = World(tmp_path, monkeypatch, entries(2, {1: {"card": ["a"]}}))
        (w.folder / "card_w1.json").write_bytes(sized(limit))
        assert Double(script=["applied"]).breed(w.request()).available
        (w.folder / "card_w1.json").write_bytes(sized(limit + 1))
    b = Double(script=["applied"])
    r = b.breed(w.request())
    assert not r.available and r.unavailable_reason.startswith(fresh.REASON_EVIDENCE)
    assert b.planter_calls == 0 and b.combined_calls == 0


# --- 1d. parent first: the Planter_Out is checked before anything below it ----------------------

@contextlib.contextmanager
def _spy_disk(monkeypatch, out, *, deny=(), reparse=(), open_deny=(), open_missing=()):
    """Spy on the disk calls made inside the ``with`` block. Yields the paths below ``out`` that were looked at.

    ``deny`` paths raise PermissionError on lstat, ``reparse`` paths are reported as reparse points,
    ``open_deny`` and ``open_missing`` make ``os.open`` raise PermissionError or FileNotFoundError.
    """
    import errno

    looked: list[str] = []

    def norm(p):
        return os.path.normcase(os.path.abspath(os.fspath(p)))

    def is_below(p):
        return norm(p).startswith(norm(out).rstrip("\\/") + os.sep)

    def listed(paths, p):
        return any(norm(p) == norm(x) for x in paths)

    real_lstat, real_open, real_scandir = os.lstat, os.open, os.scandir

    def lstat(path, *a, **k):
        if is_below(path):
            looked.append(os.fspath(path))
        if listed(deny, path):
            raise PermissionError(errno.EACCES, "inert: denied", os.fspath(path))
        st = real_lstat(path, *a, **k)
        if listed(reparse, path):
            return SimpleNamespace(st_mode=st.st_mode, st_file_attributes=REPARSE, st_ino=st.st_ino,
                                   st_dev=st.st_dev, st_size=st.st_size)
        return st

    def open_(path, *a, **k):
        if is_below(path):
            looked.append(os.fspath(path))
        if listed(open_deny, path):
            raise PermissionError(errno.EACCES, "inert: denied", os.fspath(path))
        if listed(open_missing, path):
            raise FileNotFoundError(errno.ENOENT, "inert: gone", os.fspath(path))
        return real_open(path, *a, **k)

    def scandir(path=".", *a, **k):
        if not isinstance(path, int) and (is_below(path) or norm(path) == norm(out)):
            looked.append(os.fspath(path))
        return real_scandir(path, *a, **k)

    with monkeypatch.context() as mp:  # undoes only these three patches
        mp.setattr(os, "lstat", lstat)
        mp.setattr(os, "open", open_)
        mp.setattr(os, "scandir", scandir)
        yield looked


def _refused_as_evidence(r, b, w):
    assert not r.available and r.candidates == ()
    assert r.unavailable_reason.startswith(fresh.REASON_EVIDENCE)  # not "no witnesses at ..."
    assert fresh.unavailable_reason_of(r) == r.unavailable_reason
    assert b.planter_calls == 0 and b.combined_calls == 0  # no work started
    assert w.ledger.planted_ids == set() and w.ledger.worktree_paths == []


@pytest.mark.parametrize("case", ["denied", "reparse"])
def test_a_planter_out_that_is_denied_or_a_link_is_refused_before_any_descendant_is_looked_at(
        tmp_path, monkeypatch, case):
    w = World(tmp_path, monkeypatch, entries(2))
    b = Double(script=["applied"])
    with _spy_disk(monkeypatch, w.out, deny=[w.out] if case == "denied" else (),
                   reparse=[w.out] if case == "reparse" else ()) as looked:
        r = b.breed(w.request())
    _refused_as_evidence(r, b, w)
    assert looked == []  # no probe, open, stat or scan below the Planter_Out


def test_a_planter_out_that_is_a_file_is_refused_before_any_descendant_is_looked_at(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, entries(2))
    afile = tmp_path / "afile"
    afile.write_text("not a folder\n", encoding="utf-8")
    w.out = afile
    b = Double(script=["applied"])
    with _spy_disk(monkeypatch, afile) as looked:
        r = b.breed(w.request())
    _refused_as_evidence(r, b, w)
    assert looked == []


@pytest.mark.parametrize("which", ["record", "folder"])
@pytest.mark.parametrize("how", ["denied", "reparse"])
def test_a_denied_or_linked_record_or_witnesses_folder_is_inconsistent_evidence_never_absent(
        tmp_path, monkeypatch, which, how):
    w = World(tmp_path, monkeypatch, entries(2))
    target = w.out / "planter-record.json" if which == "record" else w.folder
    b = Double(script=["applied"])
    with _spy_disk(monkeypatch, w.out, deny=[target] if how == "denied" else (),
                   reparse=[target] if how == "reparse" else ()) as looked:
        r = b.breed(w.request())
    _refused_as_evidence(r, b, w)
    assert not any(p.endswith(("test_w1.py", "test_w2.py")) for p in looked)  # no witness was opened or stat'ed


def test_a_record_that_cannot_be_opened_is_inconsistent_but_one_that_is_gone_is_absent(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, entries(2))
    record = w.out / "planter-record.json"
    b = Double(script=["applied"])
    with _spy_disk(monkeypatch, w.out, open_deny=[record]):
        r = b.breed(w.request())
    _refused_as_evidence(r, b, w)
    with _spy_disk(monkeypatch, w.out, open_missing=[record]):  # it vanished between the stat and the open
        r2 = Double(script=["applied"]).breed(w.request())
    assert not r2.available and r2.unavailable_reason == fresh.no_witnesses_reason(w.out)


@pytest.mark.parametrize("missing", ["root", "record", "folder"])
def test_a_genuinely_missing_planter_out_record_or_folder_is_still_no_witnesses(tmp_path, monkeypatch, missing):
    w = World(tmp_path, monkeypatch, entries(2))
    if missing == "root":
        shutil.rmtree(w.out)
    elif missing == "record":
        (w.out / "planter-record.json").unlink()
    else:
        shutil.rmtree(w.folder)
    b = Double(script=["applied"])
    r = b.breed(w.request())
    assert not r.available and r.unavailable_reason == fresh.no_witnesses_reason(w.out)
    assert fresh.unavailable_reason_of(r) == r.unavailable_reason
    assert b.planter_calls == 0 and b.combined_calls == 0


def test_a_valid_record_with_a_missing_or_altered_witness_is_inconsistent_not_absent(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, entries(3))
    (w.folder / "test_w2.py").unlink()
    b = Double(script=["applied"])
    r = b.breed(w.request())
    _refused_as_evidence(r, b, w)
    assert "P2" in r.unavailable_reason
    (w.folder / "test_w2.py").write_bytes(b"def test_w2():\n    assert False\n")
    _refused_as_evidence(Double(script=["applied"]).breed(w.request()), b, w)


def test_a_valid_plain_planter_out_still_runs_the_stage_once(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, entries(3, {1: {"card": ["a"]}}))
    (w.folder / "card_w1.json").write_bytes(b'{"situations": ["a"]}')
    b = Double(script=["applied"])
    r = b.breed(w.request())
    assert r.available and r.error == "" and b.planter_calls == 1
    assert [x[0] for x in r.evidence.witnesses] == ["P1", "P2", "P3"]


# --- 2. patch and worktree accounting ---------------------------------------------------

def test_success_is_an_applied_attempt_with_a_mapped_id(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, entries(2))
    result = Double(script=["applied"]).breed(w.request())
    (c,) = result.candidates
    assert c.applied and c.apply_error == "" and c.accepted
    assert c.rabbit_id.startswith("fresh-") and c.planter_rabbit_id == "p1-r1"
    assert w.ledger.planted_ids == {c.rabbit_id}
    assert w.ledger.worktree_paths == ["/inert/p1-r1"]


def test_real_git_error_is_reported_verbatim(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, entries(2))
    result = Double(script=["git_error"]).breed(w.request())
    (c,) = result.candidates
    assert not c.applied and c.apply_error == "error: patch failed: p1-r1" and not c.accepted
    assert w.ledger.plant_errors == {c.rabbit_id: "error: patch failed: p1-r1"}
    assert w.ledger.planted_ids == set()


def test_failure_before_application_is_indeterminate_not_a_git_rejection(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, entries(2))
    result = Double(script=["infra", "applied"]).breed(w.request())
    assert [c.planter_rabbit_id for c in result.candidates] == ["p1-r2"]
    assert result.indeterminate == (("p1-r1", "OSError: inert disk fault"),)
    assert w.ledger.plant_errors == {}  # no invented git message
    assert len(w.ledger.planted_ids) == 1
    assert "/inert/p1-r1" in w.ledger.worktree_paths  # real partial worktree evidence kept


def test_fresh_ids_avoid_every_original_id_including_untried(tmp_path, monkeypatch):
    taken = {"fresh-p1-P1-r1", "fresh-p1-P1-r2", "orig-a"}
    w = World(tmp_path, monkeypatch, entries(2), taken=taken)
    result = Double(script=["applied", "applied"]).breed(w.request())
    ids = [c.rabbit_id for c in result.candidates]
    assert len(set(ids)) == 2 and not set(ids) & taken
    assert w.ledger.planted_ids == set(ids)


def test_request_must_name_all_original_drill_ids(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, entries(2))
    with pytest.raises(ValueError):
        w.request(taken=())
    w.ledger.skipped_ids.add("orig-skipped")
    with pytest.raises(ValueError):
        w.request(taken={"orig-a"})
    w.ledger.skipped_ids.clear()
    w.ledger.planted_ids.add("orig-planted")
    with pytest.raises(ValueError):
        w.request(taken={"orig-a"})
    assert w.request(taken={"orig-a", "orig-planted"}).taken_ids == {"orig-a", "orig-planted"}


def test_partial_ledger_transfers_only_what_the_planter_recorded(tmp_path, monkeypatch):
    class Ghost(Double):
        def stage_planter(self, *, ctx, promise):
            state = super().stage_planter(ctx=ctx, promise=promise)
            ctx.ledger.planted_ids.add("ghost")  # no candidate owns it
            ctx.ledger.plant_errors["ghost2"] = "git said no"
            return state

    w = World(tmp_path, monkeypatch, entries(2), taken={"orig-a"})
    result = Ghost(script=["applied", "git_error", "infra"]).breed(w.request())
    assert len(result.candidates) == 2
    mapped = {c.planter_rabbit_id: c.rabbit_id for c in result.candidates}
    assert w.ledger.planted_ids == {mapped["p1-r1"]}
    assert w.ledger.plant_errors == {mapped["p1-r2"]: "error: patch failed: p1-r2"}
    assert not any("ghost" in x for x in w.ledger.planted_ids | set(w.ledger.plant_errors))
    assert {rid for rid, _ in result.indeterminate} == {"p1-r3", "ghost", "ghost2"}
    assert len(w.ledger.worktree_paths) == 3


def test_interruption_keeps_the_partial_ledger_and_removes_the_store(tmp_path, monkeypatch):
    stores = []
    real = planterbridge.tempfile.mkdtemp
    monkeypatch.setattr(planterbridge.tempfile, "mkdtemp", lambda *a, **k: stores.append(real(*a, **k)) or stores[-1])
    w = World(tmp_path, monkeypatch, entries(2))
    with pytest.raises(KeyboardInterrupt):
        Double(script=["applied", "git_error"], raise_after=2).breed(w.request())
    assert len(w.ledger.planted_ids) == 1 and all(i.startswith("fresh-") for i in w.ledger.planted_ids)
    assert len(w.ledger.plant_errors) == 1
    assert w.ledger.worktree_paths == ["/inert/p1-r1", "/inert/p1-r2"]
    assert stores and not os.path.exists(stores[0])


# --- 3. guard refusal reporting ----------------------------------------------------------

def _session(excerpt="", reason="", launched=True):
    return SimpleNamespace(role="planter", output_excerpt=excerpt, reason=reason, launched=launched, escapes=())


def _native(excerpt="", reason="", launched=True, ran=False):
    """A real upstream SessionOutcome, built the way session.py builds one (no process starts)."""
    from redrabbit.planter.session import SessionOutcome

    return SessionOutcome(
        role="planter", promise_id="p1", agent="a", launch_args=("kiro-cli",), ran=ran, launched=launched,
        reason=reason, duration_seconds=0.0, output_excerpt=excerpt,
    )


_REFUSED = "red-rabbit: blocked read of a protected file"


def _unknown(r):
    assert r.guard_refusal_count is None
    assert r.guard_refusal_unavailable_reason


def test_bridge_native_session_never_yields_an_exact_count(tmp_path, monkeypatch):
    # A short excerpt is not proof of complete output: the count stays unknown, lines are kept.
    w = World(tmp_path, monkeypatch, entries(2))
    text = "red-rabbit: blocked read of a protected file\nplain line\nred-rabbit: blocked write\n"
    r = Double(script=["applied"], sessions=[_native(text, ran=True)]).breed(w.request())
    _unknown(r)
    assert len(r.guard_refusals) == 2 and r.guard_refusal_seen == 2


def test_bridge_post_run_status_failure_with_discarded_stdout_is_unknown(tmp_path, monkeypatch):
    # session.py:228-232: launched, "git status failed after the session", excerpt left at "".
    w = World(tmp_path, monkeypatch, entries(2))
    s = _native("", "git status failed after the session", launched=True)
    r = Double(script=["applied"], sessions=[s]).breed(w.request())
    _unknown(r)
    assert r.guard_refusals == () and r.guard_refusal_seen == 0


def test_bridge_changed_path_branch_with_discarded_stdout_is_unknown(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, entries(2))
    s = _native("", "the session changed a path outside the scratch folder: a.py", launched=True)
    _unknown(Double(script=["applied"], sessions=[s]).breed(w.request()))


def test_bridge_count_is_unknown_below_at_and_past_the_excerpt_cap(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, entries(2))
    text = ("red-rabbit: blocked write\n" * 3).ljust(2000, "x")
    assert len(text) == 2000
    for shown in (text, text[:1999], text[:100]):
        r = Double(script=["applied"], sessions=[_native(shown)]).breed(w.request())
        _unknown(r)
        assert len(r.guard_refusals) == 3 and r.guard_refusal_seen == 3


def test_bridge_reason_only_refusal_is_kept_and_count_is_unknown(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, entries(2))
    r = Double(script=["applied"], sessions=[_native("", _REFUSED)]).breed(w.request())
    _unknown(r)
    assert r.guard_refusals == (_REFUSED,) and r.guard_refusal_seen == 1


def test_bridge_reason_line_also_in_the_output_is_not_double_counted(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, entries(2))
    r = Double(script=["applied"], sessions=[_native(f"x\n{_REFUSED}\n", _REFUSED)]).breed(w.request())
    _unknown(r)
    assert r.guard_refusals == (_REFUSED,) and r.guard_refusal_seen == 1


def test_bridge_no_planter_session_is_a_known_zero_unlike_missing_evidence(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, entries(2))
    none = Double(script=["applied"], sessions=[]).breed(w.request())
    assert none.guard_refusal_count == 0 and none.guard_refusals == ()
    assert none.guard_refusal_unavailable_reason == ""
    # the stage returned and recorded no session: affirmative evidence of an exact zero
    assert none.sessions_started == 0 and none.sessions_started_seen == 0
    assert none.sessions_started_unavailable_reason == ""
    quiet = Double(script=["applied"], sessions=[_native("all quiet\n", ran=True)]).breed(w.request())
    _unknown(quiet)
    assert quiet.guard_refusals == () and quiet.guard_refusal_seen == 0
    assert quiet.sessions_started == 1 and quiet.sessions_started_unavailable_reason == ""
    never = Double(script=["applied"], sessions=[_native("", "kiro-cli not found", launched=False)]).breed(w.request())
    _unknown(never)
    assert never.sessions_started == 0 and never.sessions_started_unavailable_reason == ""


class StageFault(Double):
    """A planter stage that raises an inert error before it records any session outcome."""

    def stage_planter(self, *, ctx, promise):
        self.planter_calls += 1
        raise RuntimeError("inert stage fault")


def test_a_stage_that_raised_before_recording_a_session_is_no_proof_of_zero(tmp_path, monkeypatch):
    # session.run_session returns the outcome and only then does stage_planter append it.
    w = World(tmp_path, monkeypatch, entries(2))
    b = StageFault()
    r = b.breed(w.request())
    assert b.planter_calls == 1
    assert r.available and r.error == "planter error: RuntimeError: inert stage fault"
    _unknown(r)
    assert r.guard_refusals == () and r.guard_refusal_seen == 0
    assert r.sessions_started is None and r.sessions_started_seen == 0
    assert r.sessions_started_unavailable_reason
    assert r.evidence.combined == "green" and r.candidates == () and r.indeterminate == ()


def test_a_stage_that_raised_after_recording_keeps_the_recorded_evidence(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, entries(2))
    s = _native(f"{_REFUSED}\nplain line\n", ran=True)
    b = Double(script=["applied", "applied"], sessions=[s], raise_after=1, fault=RuntimeError("inert late fault"))
    r = b.breed(w.request())
    assert r.error == "planter error: RuntimeError: inert late fault"
    _unknown(r)  # a native session: the count stays unknown, the line is kept
    assert r.guard_refusals == (_REFUSED,) and r.guard_refusal_seen == 1
    assert r.sessions_started == 1 and r.sessions_started_seen == 1
    assert r.sessions_started_unavailable_reason == ""
    (c,) = r.candidates
    assert c.applied and c.planter_rabbit_id == "p1-r1" and w.ledger.planted_ids == {c.rabbit_id}


def test_refusal_report_with_an_incomplete_session_record_is_never_exact():
    rep = fresh.refusal_report
    note = "the planter stage raised before it recorded a session outcome"
    none = rep([], incomplete=note)
    assert none.count is None and none.seen == 0 and none.lines == ()
    assert note in none.unavailable_reason
    both = rep([_native("red-rabbit: a")], incomplete=note)
    assert both.count is None and both.lines == ("red-rabbit: a",) and both.seen == 1
    assert note in both.unavailable_reason and "excerpt" in both.unavailable_reason
    assert tuple(rep([])) == ((), 0, 0, "")  # no session and nothing incomplete: a known zero


def test_refusal_report_pure_cases():
    rep = fresh.refusal_report
    assert rep([]).count == 0 and rep([]).unavailable_reason == ""
    seven = "\n".join(f"red-rabbit: n{i}" for i in range(7))
    got = rep([_native(seven, ran=True)])
    assert got.count is None and got.unavailable_reason and len(got.lines) == 5 and got.seen == 7
    mixed = rep([_native("red-rabbit: a"), _native("", "red-rabbit: b")])
    assert mixed.count is None and mixed.lines == ("red-rabbit: a", "red-rabbit: b")
    long_line = "red-rabbit: " + "y" * 400
    cut = rep([_native(long_line, long_line[:300])])
    assert cut.seen == 1 and cut.lines == (long_line[:300],)
    assert fresh.UPSTREAM_EXCERPT_CHARS == 2000


def test_exact_counts_only_come_from_explicitly_complete_strings():
    lines, seen = fresh.refusal_lines(["red-rabbit: a\nok\nred-rabbit: b", ""])
    assert lines == ("red-rabbit: a", "red-rabbit: b") and seen == 2
    assert fresh.refusal_lines([]) == ((), 0)

def test_upstream_excerpt_limit_is_pinned():
    from redrabbit.planter import session

    assert session.EXCERPT_CHARS == fresh.UPSTREAM_EXCERPT_CHARS
