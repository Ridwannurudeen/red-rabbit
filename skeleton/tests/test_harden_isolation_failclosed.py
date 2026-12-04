"""Task 4.11, Property 17: a boundary that is not enforced makes the proof ``did not run`` and the hole NOT CLOSED.

Validates: Requirements 11.8, 12.7, 13.11, 14.7, 15.1, 15.3, 16.12, 19.5, 19.12, 22.1, 22.4, 22.5.

For each result ``denied``, ``unavailable`` and ``compromised``: a ``StubBoundary(result)`` that reports it at
the self-test (before any test), one that reports it after a Gate_Run (``finish_result``), and, for
``compromised``, a real hostile test through ``LeakyBoundary`` whose canary shows the breach. Each case runs the
real ``gateruns.run_arm`` on a real temporary repository, builds the Escape_Proof the way the pipeline does
(``proofs.judge_escape`` wrapped by ``proofs.with_isolation``) and asserts: the proof is ``did not run`` with a
reason that starts ``proof isolation <result>:``; no ``CAUGHT`` is stored; the Selected_Hole is NOT CLOSED with
that failing proof (``states.hole_state``); no Gate_Run starts after the first non-``enforced`` fact; a worktree
with ``required`` false never causes this; and every Gate_Run the recording gate saw had a boundary object.

These tests never need the planter and are never skipped.

What waits for job J4 (``pipeline.py`` is not on this branch): the loop that stops at the first non-``enforced``
fact is ``pipeline.run_hole``. Here the stop is asserted where it exists today (``run_arm`` starts no per-id run
after a non-``enforced`` shared run, and stops its per-id loop at the first non-``enforced`` fact), and the proof
order itself is driven by ``escape_proof`` below. The scan of ``pipeline.py`` for an ``except`` clause that calls
``run_arm`` again is skipped, with a named reason, until the file exists; the scan of ``gateruns.py`` always runs.
"""

from __future__ import annotations

import ast
import contextlib
import importlib.util
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

import _harden_world as world
from _harden_world import no_real_kiro  # noqa: F401
from redrabbit.hardener import attempt as A
from redrabbit.hardener import gateruns, proofs, session
from redrabbit.hardener.gateruns import ARMS
from redrabbit.hardener.isolation import IsolationFacts
from redrabbit.hardener.proofs import ProofResult
from redrabbit.hardener.states import HoleFacts, WorktreeIso, hole_state

RESULTS = ("denied", "unavailable", "compromised")
NEW = world.NEW_FILE
FAST = settings(max_examples=10, deadline=None)
GATE_PY = Path(gateruns.__file__)
PIPELINE_PY = GATE_PY.with_name("pipeline.py")
# A hostile test: it overwrites the canary of the tree, so a boundary with no sandbox shows the breach.
HOSTILE = ("from app import value\n\n\ndef test_value_hostile():\n"
           "    open('.rr-canary', 'w', encoding='utf-8').write('changed')\n    assert value() == 2\n")


@pytest.fixture(autouse=True)
def _no_kiro(no_real_kiro):  # noqa: F811
    return no_real_kiro


@contextlib.contextmanager
def recording_gate():
    """Record the boundary object of every Gate_Run (``run`` and ``collect``) the real gate is given."""
    from redrabbit.gate import SeededPytestGate

    seen: list[object] = []
    with pytest.MonkeyPatch.context() as mp:
        for name in ("run", "collect"):
            real = getattr(SeededPytestGate, name)

            def wrapped(self, *args, _real=real, **kwargs):
                seen.append(self.isolation)
                return _real(self, *args, **kwargs)

            mp.setattr(SeededPytestGate, name, wrapped)
        yield seen


@pytest.fixture
def gate_calls():
    with recording_gate() as seen:
        yield seen

# --- helpers ----------------------------------------------------------------------------------------------

def _diff(w, text=world.GOOD_NEW_TEST):
    return world.make_diff(w.plan.repo, {NEW: text.encode("utf-8")})


def _seal(w, text=world.GOOD_NEW_TEST, *, baselines: bool = False):
    """The Seal of a New_Test_File, from a collect-only pass under an enforced boundary. With ``baselines`` the
    stripped baseline runs that ``run_arm`` re-checks a sealed run against are made too."""
    listing = A.listed_tests({NEW: text.encode("utf-8")})
    assert not isinstance(listing, str), listing
    saved, w.boundary = w.boundary, world.StubBoundary("enforced")
    try:
        out = gateruns.run_collect(w, "collect", _diff(w, text), listing, [NEW])
        assert out.outcome == "sealed", out
        if baselines:
            world.fill_baselines(w, None, seeds=(0,))
    finally:
        w.boundary = saved
    return out.seal


_SEALS: dict[str, object] = {}


def seal_of(text=world.GOOD_NEW_TEST):
    """The Seal of ``text``, made once (a Seal holds data only, no path of a world)."""
    if text not in _SEALS:
        with world.harden_world() as w:
            _SEALS[text] = _seal(w, text)
    return _SEALS[text]


def _rabbit(w, text=world.GOOD_NEW_TEST, rabbit: str = world.CAUGHT_PATCH) -> str:
    """The Proposed_Diff joined with one rabbit patch, so one ``git apply``."""
    return _join(_diff(w, text), rabbit) if rabbit else _join(_diff(w, text))

def _join(*patches: str) -> str:
    return "".join(p if p.endswith("\n") else p + "\n" for p in patches)


def escape_proof(w, seal, patch: str, rabbit_id: str = "R1"):
    """The Escape_Proof as the pipeline builds it: one run per arm, the loop stops at the first fact that is not
    ``enforced`` (no retry), the judge, then ``with_isolation``. Returns ``(runs, proof)``."""
    runs = []
    for arm in ARMS:
        record, _per_id = gateruns.run_arm(w, f"{rabbit_id}-{arm}", patch, arm, 0, "escape", "escape", seal=seal)
        runs.append(record)
        if record.isolation is not None and record.isolation.result != "enforced":
            break
    judged = proofs.judge_escape({rabbit_id: runs}, seal)
    facts = [r.isolation for r in runs if r.isolation is not None]
    return runs, proofs.with_isolation(judged, facts)


def hole_of(runs, proof):
    """The Selected_Hole after the base proof passed: the escape proof is ``proof``; the later proofs never ran."""
    later = ProofResult("did not run", f"{proof.reason}", "cascade")
    done = {"base": ProofResult("passed", ""), "escape": proof, "fresh": later, "collateral": later}
    trees = [WorktreeIso("base", True, "enforced")]
    trees += [WorktreeIso(r.isolation.role, r.isolation.required, r.isolation.result)
              for r in runs if r.isolation is not None]
    return hole_state(HoleFacts("ok", "", "ok", "", done, trees))


def assert_closed_off(result: str, runs, proof, boundary_starts: int | None = None) -> None:
    assert proof.result == "did not run" and proof.cause == "isolation"
    assert proof.reason.startswith(f"proof isolation {result}:"), proof.reason
    assert proof.runs, "the voided runs are kept as DID_NOT_RUN"
    for stored in proof.runs:  # no CAUGHT is stored, with no failing id either
        assert stored.verdict == "DID_NOT_RUN" and stored.verdict != "CAUGHT"
        assert stored.failing_test_ids == () and stored.tests_executed == 0
        assert stored.reason.startswith(f"proof isolation {result}:"), stored.reason
    for r in runs:
        assert r.verdict != "CAUGHT"
    state, failing, reason = hole_of(runs, proof)
    assert (state, failing) == ("NOT CLOSED", "escape")
    assert reason.startswith(f"proof isolation {result}:"), reason
    if boundary_starts is not None:
        assert boundary_starts == 1, "no Gate_Run starts after the first fact that is not enforced"


# --- (a) a double that reports the result at the self-test, before any test ---------------------------------

@pytest.mark.parametrize("result", RESULTS)
def test_a_boundary_that_reports_the_result_at_the_self_test_voids_the_proof(result, gate_calls):
    with world.harden_world() as w:
        w.boundary = world.StubBoundary(result, reason="self-test said so")
        runs, proof = escape_proof(w, seal_of(), _rabbit(w))
        assert_closed_off(result, runs, proof, len(w.boundary.starts))
        assert runs[0].isolation.result == result and len(runs) == 1  # the arm loop stopped at the first fact
        assert proof.reason == f"proof isolation {result}: self-test said so"
        assert all(g is not None for g in gate_calls) and gate_calls  # a boundary object each time


# --- (a) a double that reports the result after a Gate_Run that really happened -----------------------------

@pytest.mark.parametrize("result", RESULTS)
def test_a_boundary_that_reports_the_result_after_a_gate_run_discards_the_caught_answer(result, gate_calls):
    with world.harden_world() as w:
        seal = _seal(w, baselines=True)
        control, control_proof = escape_proof(w, seal, _rabbit(w))
        # control: the same flow under an enforced boundary really runs the gate and sees the CAUGHT answer
        assert [r.verdict for r in control] == ["CAUGHT", "CAUGHT"]
        assert control_proof.cause != "isolation"
        w.boundary = world.StubBoundary("enforced", finish_result=result, reason="after the run")
        runs, proof = escape_proof(w, seal, _rabbit(w))
        assert_closed_off(result, runs, proof, len(w.boundary.starts))
        assert w.boundary.finished and w.boundary.finished[0].result == result
        assert proof.reason == f"proof isolation {result}: after the run"
        assert all(g is not None for g in gate_calls)


# --- (b) a real hostile test through LeakyBoundary -----------------------------------------------------------

def test_a_real_hostile_test_that_breaches_the_canary_is_compromised_and_never_a_catch(gate_calls):
    with world.harden_world() as w:
        seal = _seal(w, HOSTILE, baselines=True)
        w.boundary = world.LeakyBoundary("enforced")
        runs, proof = escape_proof(w, seal, _rabbit(w, HOSTILE, rabbit=""))
        assert runs[0].isolation.result == "compromised"
        assert runs[0].isolation.canary_result.startswith("changed")
        assert_closed_off("compromised", runs, proof, len(w.boundary.starts))
        assert "canary changed" in proof.reason
        # the hostile test really ran (no sandbox) and its own failure is not kept as a CAUGHT
        assert gate_calls and all(g is not None for g in gate_calls)
        # the same Leaky world with a harmless test is not voided: the voiding comes from the canary, not the double
        w.boundary = world.LeakyBoundary("enforced")
        quiet, _ = gateruns.run_arm(w, "quiet", world.CAUGHT_PATCH, "full", 0, "escape", "escape")
        assert quiet.verdict == "CAUGHT" and quiet.isolation.canary_result == "unchanged"


# --- no Gate_Run starts after the first fact that is not enforced ---------------------------------------------

def test_no_per_id_run_starts_after_a_shared_run_that_is_not_enforced():
    ids = (f"{NEW}::test_a", f"{NEW}::test_b")
    text = "def test_a():\n    assert True\n\n\ndef test_b():\n    assert True\n"
    with world.harden_world() as w:
        seal = _seal(w, text, baselines=True)
        boundary = world.StubBoundary("enforced", finish_result="denied", reason="no")
        w.boundary = boundary
        record, runs = gateruns.run_arm(w, "base-full-0", _diff(w, text), "full", 0, "base", "base", seal=seal,
                                        per_id=ids)
        assert record.verdict == "DID_NOT_RUN" and record.reason.startswith("proof isolation denied:")
        assert runs == () and len(boundary.starts) == 1


class _FlipsAfter(world.StubBoundary):
    """Enforced for its first ``n`` starts, then it reports ``result`` after each run."""

    def __init__(self, n: int, result: str) -> None:
        super().__init__("enforced")
        self._n, self._flip = n, result

    def start(self, proof, area, hole=None):
        iso = super().start(proof, area, hole)
        if len(self.starts) > self._n:
            self.finish_result = self._flip
        return iso


@pytest.mark.parametrize("result", RESULTS)
def test_the_per_id_loop_stops_at_the_first_fact_that_is_not_enforced(result):
    names = ("test_a", "test_b", "test_c")
    text = "".join(f"def {n}():\n    assert True\n\n\n" for n in names)
    ids = tuple(f"{NEW}::{n}" for n in names)
    with world.harden_world() as w:
        seal = _seal(w, text, baselines=True)
        boundary = _FlipsAfter(1, result)  # the shared run is enforced; the first per-id run is not
        w.boundary = boundary
        record, runs = gateruns.run_arm(w, "base-full-0", _diff(w, text), "full", 0, "base", "base", seal=seal,
                                        per_id=ids)
        assert record.isolation.result == "enforced"
        assert len(runs) == 1 and runs[0].answer == "no evidence", runs  # the other two ids never started
        assert runs[0].run.isolation.result == result and runs[0].run.verdict == "DID_NOT_RUN"
        assert runs[0].run.reason.startswith(f"proof isolation {result}:")
        assert len(boundary.starts) == 2  # the shared run and one per-id run, no more


# --- a worktree with required false never causes this -------------------------------------------------------

def _facts(role: str, required: bool, result: str) -> IsolationFacts:
    # An enforced boundary counts only with a passed self-test and an unchanged canary.
    held = result == "enforced"
    return IsolationFacts(role=role, path="x", required=required, mechanism=None, platform="test", result=result,
                          reason="r", self_test="passed" if held else "not run", readable_forbidden_paths=(),
                          writable_paths=(), canary_result="unchanged" if held else "not run")


def test_a_worktree_that_is_not_required_never_voids_a_proof():
    held = ProofResult("passed", "")
    for role in ("agent", "apply-check"):
        for result in ("not required", "unavailable", "denied", "compromised"):
            assert proofs.with_isolation(held, [_facts(role, False, result)]) is held
    mixed = [_facts("apply-check", False, "denied"), _facts("escape", True, "enforced")]
    assert proofs.with_isolation(held, mixed) is held
    # ... and a required worktree next to them still does
    bad = proofs.with_isolation(held, [*mixed, _facts("escape", True, "denied")])
    assert bad.result == "did not run" and bad.cause == "isolation"
    passed = {n: held for n in ("base", "escape", "fresh", "collateral")}
    trees = [WorktreeIso(r, True, "enforced") for r in ("base", "escape", "fresh", "collateral")]
    trees += [WorktreeIso("agent", False, "not required"), WorktreeIso("apply-check", False, "denied")]
    assert hole_state(HoleFacts("ok", "", "ok", "", passed, trees)) == ("CLOSED", None, "")


def test_the_apply_check_worktree_never_reaches_the_boundary_even_when_the_boundary_is_denied():
    text = world.GOOD_NEW_TEST.encode("utf-8")
    boundary = world.StubBoundary("denied", reason="no sandbox here")
    with world.harden_world(boundary=boundary) as w:
        diff = _diff(w).encode("utf-8")
        attempt = A.Attempt((A.StatusEntry("??", NEW),), {NEW: A.AttemptFile(NEW, text, True, False)})
        out = session.apply_check(w, diff, attempt, [NEW])
        assert out.ok and out.reason == ""
        assert out.facts.role == "apply-check" and out.facts.required is False
        assert out.facts.result == "not required"
        assert boundary.starts == []  # no test ran, so the boundary was never asked
        # and its facts, next to enforced required ones, do not void a proof
        held = ProofResult("passed", "")
        assert proofs.with_isolation(held, [out.facts, _facts("escape", True, "enforced")]) is held


# --- Property 17 ---------------------------------------------------------------------------------------------

@FAST
@given(result=st.sampled_from(RESULTS), when=st.sampled_from(("self-test", "after-run")),
       extra=st.lists(st.tuples(st.sampled_from(("agent", "apply-check")),
                                st.sampled_from(("not required", "unavailable", "denied", "compromised"))),
                      max_size=3))
def test_property_17_a_boundary_that_is_not_enforced_makes_the_proof_did_not_run(result, when, extra):
    """Property 17: for any non-enforced result, reported at the self-test or after a Gate_Run, with any
    non-required worktrees next to it, the proof is ``did not run`` with ``proof isolation <result>:`` as its
    reason, nothing is CAUGHT, the hole is NOT CLOSED at that proof and no further Gate_Run starts."""
    seal = seal_of()
    with recording_gate() as gate_calls, world.harden_world() as w:
        w.boundary = (world.StubBoundary(result, reason="p17") if when == "self-test"
                      else world.StubBoundary("enforced", finish_result=result, reason="p17"))
        runs, proof = escape_proof(w, seal, _rabbit(w))
        assert_closed_off(result, runs, proof, len(w.boundary.starts))
        assert runs[0].isolation.result == result and len(runs) == 1
        assert gate_calls and all(g is not None for g in gate_calls)
        # non-required worktrees (agent, apply-check) change nothing about the verdict
        again = proofs.with_isolation(proofs.judge_escape({"R1": runs}, seal),
                                      [_facts(r, False, s) for r, s in extra] + [runs[0].isolation])
        assert again.result == "did not run" and again.reason == proof.reason and again.cause == "isolation"


# --- the scope scans -----------------------------------------------------------------------------------------

def _calls_with_isolated_false(tree: ast.AST) -> list[int]:
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            for kw in node.keywords:
                if kw.arg == "isolated" and isinstance(kw.value, ast.Constant) and kw.value.value is False:
                    out.append(node.lineno)
            # a positional False in the ``isolated`` slot of run_arm (the eighth parameter)
            name = getattr(node.func, "attr", getattr(node.func, "id", ""))
            if name == "run_arm" and len(node.args) >= 8 and isinstance(node.args[7], ast.Constant) \
                    and node.args[7].value is False:
                out.append(node.lineno)
    return out


def test_gateruns_has_no_isolated_false_call():
    tree = ast.parse(GATE_PY.read_text(encoding="utf-8"))
    assert _calls_with_isolated_false(tree) == []
    # the scan itself sees the pattern it looks for
    assert _calls_with_isolated_false(ast.parse("f(isolated=False)\nrun_arm(a,b,c,d,e,f,g,False)")) == [1, 2]


def _except_calls_run_arm(tree: ast.AST) -> list[int]:
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler):
            for inner in ast.walk(node):
                if isinstance(inner, ast.Call):
                    name = getattr(inner.func, "attr", getattr(inner.func, "id", ""))
                    if name == "run_arm":
                        out.append(inner.lineno)
    return out


def test_the_except_clause_scan_sees_what_it_looks_for():
    bad = "try:\n    pass\nexcept OSError:\n    gateruns.run_arm(w)\n"
    good = "try:\n    gateruns.run_arm(w)\nexcept OSError:\n    pass\n"
    assert _except_calls_run_arm(ast.parse(bad)) == [4] and _except_calls_run_arm(ast.parse(good)) == []


@pytest.mark.skipif(importlib.util.find_spec("redrabbit.hardener.pipeline") is None,
                    reason="waits for job J4: redrabbit.hardener.pipeline is not on this branch")
def test_pipeline_has_no_except_clause_that_calls_run_arm_again():
    tree = ast.parse(PIPELINE_PY.read_text(encoding="utf-8"))
    assert _except_calls_run_arm(tree) == []
    assert _calls_with_isolated_false(tree) == []
