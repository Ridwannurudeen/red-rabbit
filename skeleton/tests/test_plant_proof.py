"""Tests for planter/proof.py: the pure judge and the runner on a tiny repository."""

from __future__ import annotations

from dataclasses import dataclass, replace

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from _gitutil import git
from _plant_world import SPEC, PlantWorld
from redrabbit.planter.proof import OtherOutcome, ProofInputs, judge_proof, run_proof
from redrabbit.planter.witnessrun import WitnessRun


def wrun(exit_code=1, executed=1, failing=("test_w1.py::test_a",), timed_out=False, skipped=0, deselected=0):
    return WitnessRun(
        exit_code=None if timed_out else exit_code, selected=executed + skipped + deselected,
        executed=executed, skipped=skipped, deselected=deselected,
        failing_test_ids=tuple(failing), timed_out=timed_out, duration_seconds=0.0, stdout_excerpt="",
    )


def other(pid="2", ok=True, exit_code=0, failing=()):
    return OtherOutcome(pid, f"test_w{pid}.py", exit_code, ok, tuple(failing))


def inputs(**kw):
    base = dict(
        applies=True, apply_error="", own=wrun(), others=(other(),), covered=("2",),
        uncovered=(), base_green=True, did_not_run="",
    )
    base.update(kw)
    return ProofInputs(**base)


# ---- judge_proof ----

def test_rabbit_when_all_four_checks_pass():
    v = judge_proof(inputs())
    assert v.kind == "rabbit" and v.stage == "" and v.collateral == ()
    assert set(v.checks.values()) == {"pass"}


def test_refused_when_patch_does_not_apply():
    v = judge_proof(inputs(applies=False, apply_error="boom", own=None))
    assert (v.kind, v.stage) == ("refused", "apply")
    assert v.reason == "patch did not apply: boom"
    assert v.checks["applies"] == "fail" and v.checks["own_witness_fails"] == "not run"


@pytest.mark.parametrize("code", [0, 2, 3, 4, 5])
def test_bug_is_not_real_for_other_exit_codes(code):
    v = judge_proof(inputs(own=wrun(exit_code=code, failing=())))
    assert (v.kind, v.stage) == ("refused", "own witness")
    assert v.reason.startswith("bug is not real") and str(code) in v.reason


def test_exit_one_without_executed_or_failed_test_is_not_real():
    assert judge_proof(inputs(own=wrun(executed=0, failing=()))).reason.startswith("bug is not real")
    assert judge_proof(inputs(own=wrun(failing=()))).reason.startswith("bug is not real")


def test_own_witness_timeout_is_refused():
    v = judge_proof(inputs(own=wrun(timed_out=True, failing=())))
    assert (v.kind, v.reason) == ("refused", "own witness timed out")


def test_other_witness_timeout_is_collateral():
    t = other(ok=False, exit_code=None)
    v = judge_proof(inputs(others=(t,)))
    assert v.kind == "collateral" and v.collateral == (t,)


def test_collateral_lists_tripped_witnesses_and_test_ids():
    good = other("2")
    bad = other("3", ok=False, exit_code=1, failing=("test_w3.py::test_x",))
    v = judge_proof(inputs(others=(good, bad), covered=("2", "3")))
    assert (v.kind, v.stage) == ("collateral", "isolation")
    assert v.collateral == (bad,) and v.collateral[0].failing_test_ids == ("test_w3.py::test_x",)
    assert v.checks["isolation"] == "fail"


def test_partial_isolation_counts_as_pass():
    v = judge_proof(inputs(uncovered=("4",)))
    assert v.kind == "rabbit" and v.checks["isolation"] == "partial"


def test_base_not_green_is_refused_with_stage_base():
    v = judge_proof(inputs(base_green=False))
    assert (v.kind, v.stage) == ("refused", "base")
    assert v.checks["base_is_green"] == "fail"


def test_did_not_run_marks_no_check_as_pass():
    v = judge_proof(inputs(did_not_run="ContainError: x"))
    assert v.kind == "did_not_run" and v.reason == "ContainError: x"
    assert "pass" not in v.checks.values()


# Feature: planter, Property 1: Every rabbit is fully proven, and nothing else is written as one
# **Validates: Requirements 10.1, 10.2, 10.3, 10.4, 10.5, 10.6, 10.7, 10.10, 10.14, 10.15**
_owns = st.one_of(
    st.none(),
    st.builds(
        wrun,
        exit_code=st.sampled_from([0, 1, 2, 3, 4, 5]),
        executed=st.integers(0, 3),
        failing=st.sampled_from([(), ("t::a",)]),
        timed_out=st.booleans(),
    ),
)
_others = st.lists(
    st.builds(
        other, pid=st.sampled_from(["2", "3", "4"]), ok=st.booleans(),
        exit_code=st.sampled_from([None, 0, 1]), failing=st.sampled_from([(), ("t::b",)]),
    ),
    max_size=3,
)


@settings(max_examples=100, deadline=None)
@given(
    applies=st.booleans(), own=_owns, others=_others, uncovered=st.sampled_from([(), ("9",)]),
    base_green=st.booleans(), dnr=st.sampled_from(["", "StripError: x"]),
)
def test_property_rabbit_only_when_all_checks_pass(applies, own, others, uncovered, base_green, dnr):
    v = judge_proof(ProofInputs(applies, "e", own, tuple(others), (), uncovered, base_green, dnr))
    own_ok = (
        own is not None and not own.timed_out and own.exit_code == 1
        and own.executed >= 1 and len(own.failing_test_ids) >= 1
    )
    expected = not dnr and applies and own_ok and all(o.ok for o in others) and base_green
    assert (v.kind == "rabbit") == expected
    if dnr:
        assert v.kind == "did_not_run"
    if any(not o.ok for o in others) and not dnr and applies and own_ok:
        assert v.kind == "collateral"
    if v.kind == "rabbit":
        assert all(c in ("pass", "partial") for c in v.checks.values())
    if dnr:
        assert "pass" not in v.checks.values()


# ---- run_proof on a tiny repository ----

FILES = {
    "pkg/__init__.py": "",
    "pkg/shared.py": "N = 1\n",
    "pkg/a.py": "from pkg.shared import N\n\n\ndef a():\n    return N\n",
    "pkg/b.py": "from pkg.shared import N\n\n\ndef b():\n    return N + 1\n",
    "tests/__init__.py": "",
    "tests/helper.py": "VALUE = 1\n",
    f"{SPEC}/requirements.md": "# R\n",
}
W1 = "from pkg.a import a\n\n\ndef test_a():\n    assert a() == 1\n"
W2 = "from pkg.b import b\n\n\ndef test_b():\n    assert b() == 2\n"


@dataclass
class Cand:
    rabbit_id: str
    promise_id: str
    diff: str


@pytest.fixture
def world():
    w = PlantWorld(FILES)
    w.ctx.plan = replace(w.ctx.plan, selected_ids=("1", "2"))
    yield w
    w.close()


def make_diff(world, path, old, new):
    target = world.repo / path
    text = target.read_text(encoding="utf-8")
    assert old in text
    with open(target, "w", encoding="utf-8", newline="") as fh:
        fh.write(text.replace(old, new))
    diff = git(world.repo, "diff").stdout
    git(world.repo, "checkout", "--", path)
    return diff


WITNESSES = {"1": ("test_w1.py", W1), "2": ("test_w2.py", W2)}


def test_run_proof_real_bug_is_a_rabbit(world):
    d = make_diff(world, "pkg/a.py", "return N", "return N + 1")
    v = run_proof(world.ctx, Cand("r1", "1", d), WITNESSES)
    assert v.kind == "rabbit", v
    assert "r1" in world.ctx.ledger.planted_ids
    assert world.live_entries() == [] and world.worktrees() == 1


def test_run_proof_patch_that_does_not_apply(world):
    bad = (
        "diff --git a/pkg/a.py b/pkg/a.py\n--- a/pkg/a.py\n+++ b/pkg/a.py\n@@ -1,2 +1,2 @@\n"
        "-nothing like it\n+x\n y\n"
    )
    v = run_proof(world.ctx, Cand("r2", "1", bad), WITNESSES)
    assert (v.kind, v.stage) == ("refused", "apply")
    assert "r2" in world.ctx.ledger.plant_errors and "r2" not in world.ctx.ledger.planted_ids


def test_run_proof_change_no_witness_notices(world):
    d = make_diff(world, "pkg/b.py", "return N + 1", "return 1 + N")
    v = run_proof(world.ctx, Cand("r3", "1", d), WITNESSES)
    assert v.kind == "refused" and v.reason.startswith("bug is not real")


def test_run_proof_change_trips_another_witness(world):
    d = make_diff(world, "pkg/shared.py", "N = 1", "N = 5")
    v = run_proof(world.ctx, Cand("r4", "1", d), WITNESSES)
    assert v.kind == "collateral"
    assert [o.promise_id for o in v.collateral] == ["2"]
    assert v.collateral[0].failing_test_ids


def test_run_proof_partial_when_other_promise_has_no_witness(world):
    d = make_diff(world, "pkg/a.py", "return N", "return N + 1")
    v = run_proof(world.ctx, Cand("r5", "1", d), {"1": WITNESSES["1"]})
    assert v.kind == "rabbit" and v.checks["isolation"] == "partial"


def test_witness_importing_repository_test_module_fails_after_strip(world):
    imp = "from tests.helper import VALUE\n\n\ndef test_a():\n    assert VALUE == 1\n"
    d = make_diff(world, "pkg/a.py", "return N", "return N + 1")
    v = run_proof(world.ctx, Cand("r6", "1", d), {"1": ("test_w1.py", imp)})
    assert v.kind == "refused" and v.reason.startswith("bug is not real")
    assert "pass" != v.checks["own_witness_fails"]


def test_run_proof_with_an_own_witness_that_never_started_is_did_not_run(world, monkeypatch):
    # Requirement 19.8: an unstarted witness is did-not-run, never "bug is not real" from the
    # launcher's exit status.
    from redrabbit.planter import witnessrun
    from redrabbit.procguard import ContainedProcess

    d = make_diff(world, "pkg/a.py", "return N", "return N + 1")
    monkeypatch.setattr(witnessrun, "run_contained", lambda cmd, *a, **k: ContainedProcess(
        list(cmd), 1, "", "bwrap: execvp python: No such file or directory\n", target_exec=False))
    v = run_proof(world.ctx, Cand("r9", "1", d), WITNESSES)
    assert v.kind == "did_not_run", v
    assert "could not start" in v.reason and v.own is None