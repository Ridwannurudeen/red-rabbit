from redrabbit.hardener.gateruns import GateRunRecord


def test_record_preserves_raw_selected_ids_and_old_positional_isolation():
    selected = ("tests/test_a.py::test_one[x::y]", "tests/test_a.py::test_one[x::y]")
    marker = object()
    old = GateRunRecord("full", 0, "r", "CAUGHT", 1, 1, ("failure",), "", ("ran",), marker)
    assert old.isolation is marker
    assert old.selected_test_ids == ()
    recorded = GateRunRecord("full", 0, "r", "CAUGHT", 1, 1, ("failure",), "", ("ran",),
                             marker, selected)
    assert recorded.selected_test_ids == selected


def test_record_holds_the_judge_records_after_the_selected_ids_and_defaults_to_none():
    from redrabbit.hardener.collection import JudgeRecord

    pair = (JudgeRecord(True), JudgeRecord(True))
    plain = GateRunRecord("full", 0, "r", "ESCAPED", 0, 1, (), "")
    assert plain.judge is None
    held = GateRunRecord("full", 0, "r", "ESCAPED", 0, 1, (), "", ("a",), None, ("a",), pair)
    assert held.judge == pair and held.selected_test_ids == ("a",)


def test_per_id_run_validates_its_answer_and_arm():
    import pytest

    from redrabbit.hardener.gateruns import PER_ID_ANSWERS, PerIdRun

    run = GateRunRecord("full", 0, "r", "ESCAPED", 0, 1, (), "")
    assert PER_ID_ANSWERS == ("executed", "not executed", "caught", "no evidence")
    for answer in PER_ID_ANSWERS:
        assert PerIdRun("tests/test_x.py::test_a", "full", 0, answer, "", run).answer == answer
    with pytest.raises(ValueError):
        PerIdRun("tests/test_x.py::test_a", "full", 0, "passed", "", run)
    with pytest.raises(ValueError):
        PerIdRun("tests/test_x.py::test_a", "other", 0, "executed", "", run)

# ======================================================================================================
# run_arm and run_collect on real temporary repositories (tasks 3.3, 3.8, 3.14, 3.15, 3.16)
# The gate is the real SeededPytestGate; the boundary is a test double (no sandbox). No kiro-cli starts.
# ======================================================================================================

import dataclasses  # noqa: E402
import os  # noqa: E402

import pytest  # noqa: E402

import _harden_world as world  # noqa: E402
from _harden_world import no_real_kiro  # noqa: E402,F401
from redrabbit.hardener import attempt as A  # noqa: E402
from redrabbit.hardener import gateruns  # noqa: E402
from redrabbit.hardener.forbidden import Material  # noqa: E402

NEW = world.NEW_FILE
GIVEN_TEST = ("from hypothesis import given\nfrom hypothesis import strategies as st\nfrom app import value\n\n\n"
              "@given(st.integers())\ndef test_value_given(x):\n    assert value() == 1\n\n\n"
              "def test_value_plain():\n    assert value() == 1\n")


@pytest.fixture(autouse=True)
def _no_kiro(no_real_kiro):
    return no_real_kiro


def _diff(w, text=world.GOOD_NEW_TEST):
    return world.make_diff(w.plan.repo, {NEW: text.encode("utf-8")})


def _listing(text=world.GOOD_NEW_TEST):
    out = A.listed_tests({NEW: text.encode("utf-8")})
    assert not isinstance(out, str), out
    return out


def test_a_patch_that_does_not_apply_is_did_not_run_with_no_gate_start():
    boundary = world.StubBoundary("enforced")
    with world.harden_world(boundary=boundary) as w:
        record, runs = gateruns.run_arm(w, "R1", "diff --git a/nothing b/nothing\n--- a/nothing\n+++ b/nothing\n"
                                        "@@ -1 +1 @@\n-x\n+y\n", "full", 0, "escape", "escape")
        assert record.verdict == "DID_NOT_RUN" and record.reason.startswith("patch did not apply")
        assert runs == () and boundary.starts == []
        assert "R1" in w.ledger.plant_errors


def test_a_worktree_error_is_did_not_run(monkeypatch):
    from redrabbit.worktree import WorktreeError, WorktreeManager

    def boom(self, *a, **k):
        raise WorktreeError("no room")

    monkeypatch.setattr(WorktreeManager, "create", boom)
    with world.harden_world() as w:
        record, _runs = gateruns.run_arm(w, "R1", None, "full", 0, "base", "base")
        assert record.verdict == "DID_NOT_RUN" and "no room" in record.reason
        assert record.reason.startswith("worktree could not be created")


def test_a_removal_failure_is_did_not_run_with_the_cause(monkeypatch):
    from redrabbit.worktree import WorktreeManager

    real = WorktreeManager.remove
    state = {"fail": True}

    def remove(self, path, repo, *a, **k):
        if state["fail"]:
            raise OSError("the folder is held open")
        return real(self, path, repo, *a, **k)

    monkeypatch.setattr(WorktreeManager, "remove", remove)
    with world.harden_world() as w:
        record, runs = gateruns.run_arm(w, "R1", None, "full", 0, "base", "base")
        assert record.verdict == "DID_NOT_RUN" and runs == ()
        assert record.reason.startswith("worktree removal not confirmed: ")
        assert "held open" in record.reason
        state["fail"] = False
        for entry in list(w.ledger.retained_entries):  # tidy the retained worktree
            real(WorktreeManager(), type(w.plan.repo)(entry.path), w.plan.repo)


def test_a_prep_fault_is_did_not_run_forbidden_material_on_disk_and_no_gate_start():
    secret = "def test_value_is_one"
    boundary = world.StubBoundary("enforced")
    with world.harden_world(boundary=boundary, material=Material(needles=(secret,))) as w:
        record, runs = gateruns.run_arm(w, "R1", _diff(w), "full", 0, "base", "base")
        assert record.verdict == "DID_NOT_RUN" and runs == ()
        assert record.reason == f"forbidden material on disk: {NEW}", record.reason
        assert boundary.starts == []  # no gate started
        assert record.isolation is not None and record.isolation.result != "enforced"


@pytest.mark.parametrize("result", ["unavailable", "denied", "compromised"])
def test_an_isolation_fact_other_than_enforced_discards_a_caught_answer(result):
    with world.harden_world(boundary=world.StubBoundary("enforced", finish_result=result,
                                                         reason="the mechanism said so")) as w:
        record, _ = gateruns.run_arm(w, "R1", world.CAUGHT_PATCH, "full", 0, "escape", "escape")
        assert record.verdict == "DID_NOT_RUN" and record.verdict != "CAUGHT"
        assert record.reason == f"proof isolation {result}: the mechanism said so"
        assert record.isolation.result == result


def test_a_run_with_an_enforced_boundary_keeps_the_caught_answer_and_the_executed_ids():
    with world.harden_world() as w:
        record, _ = gateruns.run_arm(w, "R1", world.CAUGHT_PATCH, "full", 0, "escape", "escape")
        assert record.verdict == "CAUGHT" and record.isolation.result == "enforced"
        assert record.isolation.mechanism == "test-double"
        assert record.failing_test_ids == ("tests/test_app.py::test_value",)
        assert record.executed_test_ids == ("tests/test_app.py::test_value",)
        assert record.selected_test_ids == ("tests/test_app.py::test_value",)
        assert record.judge is not None and len(record.judge) == 2
        assert [i.node_id for i in record.judge[0].items] == list(record.selected_test_ids)
        let, _ = gateruns.run_arm(w, "R2", world.LET_THROUGH_PATCH, "full", 0, "escape", "escape")
        assert let.verdict == "ESCAPED" and let.executed_test_ids == ("tests/test_app.py::test_value",)


def test_the_examples_arm_skips_given_tests_and_the_full_arm_runs_them():
    with world.harden_world() as w:
        diff = _diff(w, GIVEN_TEST)
        examples, _ = gateruns.run_arm(w, "R1", diff, "examples", 0, "base", "base")
        full, _ = gateruns.run_arm(w, "R1", diff, "full", 0, "base", "base")
        assert "tests/test_new.py::test_value_given" not in examples.executed_test_ids
        assert "tests/test_new.py::test_value_given" in full.executed_test_ids
        assert "tests/test_new.py::test_value_plain" in examples.executed_test_ids
        assert len(full.executed_test_ids) == len(examples.executed_test_ids) + 1


def test_run_arm_has_no_unisolated_path():
    with world.harden_world() as w:
        with pytest.raises(ValueError):
            gateruns.run_arm(w, "R1", None, "full", 0, "base", "base", isolated=False)


def test_a_hostile_test_that_changes_the_canary_is_compromised_and_never_a_catch_with_the_leaky_boundary():
    # No sandbox: the hostile test really overwrites the canary in the tree. ``finish`` reports
    # ``compromised`` from the real canary check, and ``run_arm`` throws the (CAUGHT) answer away.
    hostile = ("from app import value\n\n\ndef test_value_hostile():\n"
               "    open('.rr-canary', 'w', encoding='utf-8').write('changed')\n    assert value() == 2\n")
    with world.harden_world(boundary=world.LeakyBoundary("enforced")) as w:
        record, _ = gateruns.run_arm(w, "R1", _diff(w, hostile), "full", 0, "escape", "escape")
        assert record.verdict == "DID_NOT_RUN"
        assert record.reason.startswith("proof isolation compromised: canary changed")
        assert record.isolation.result == "compromised" and record.isolation.canary_result.startswith("changed")
        quiet, _ = gateruns.run_arm(w, "R2", world.CAUGHT_PATCH, "full", 0, "escape", "escape")
        assert quiet.verdict == "CAUGHT" and quiet.isolation.canary_result == "unchanged"

# --- run_collect (task 3.14) -----------------------------------------------------------------------

def test_the_collect_only_pass_seals_an_honest_attempt_and_runs_no_test_body(tmp_path):
    marker = tmp_path / "body-ran"
    text = ("from app import value\n\n\ndef test_value_is_one():\n"
            f"    open(r'{marker}', 'w', encoding='utf-8').write('x')\n    assert value() == 1\n")
    boundary = world.StubBoundary("enforced")
    with world.harden_world(boundary=boundary) as w:
        out = gateruns.run_collect(w, "collect", _diff(w, text), _listing(text), [NEW])
        assert out.outcome == "sealed" and out.reason == "" and out.seal is not None
        assert [i.node_id for i in out.seal.items] == [f"{NEW}::test_value_is_one"]
        assert not marker.exists()  # no test body runs
        assert [proof for proof, _ in boundary.starts] == ["base"]  # the Base_Proof's self-test
        assert out.run.verdict == "DID_NOT_RUN" or out.run.reason == "collect only"
        assert out.prep.role == "base" and out.prep.fault == ""
        assert w.ledger.worktree_paths and not any(os.path.lexists(p) for p in w.ledger.worktree_paths)


def test_a_difference_between_the_listing_and_the_collection_refuses_the_attempt():
    text = ("import sys\n\n\ndef _inj():\n    assert True\n\n\nsys._getframe(0).f_globals['test_injected'] = _inj\n\n\n"
            "def test_a():\n    assert True\n")
    with world.harden_world() as w:
        out = gateruns.run_collect(w, "collect", _diff(w, text), _listing(text), [NEW])
        assert out.outcome == "refused" and out.seal is None
        assert "collection does not match the listing" in out.reason and "test_injected" in out.reason


def test_a_collection_error_refuses_the_attempt():
    text = "def __getattr__(name):\n    return 1\n\n\ndef test_a():\n    assert True\n"
    with world.harden_world() as w:
        out = gateruns.run_collect(w, "collect", _diff(w, text), _listing(text), [NEW])
        assert out.outcome == "refused" and out.seal is None and out.reason.startswith("collection failed")


@pytest.mark.parametrize("result", ["unavailable", "denied", "compromised"])
def test_a_collect_pass_without_an_enforced_boundary_makes_no_seal_and_is_cause_isolation(result):
    with world.harden_world(boundary=world.StubBoundary("enforced", finish_result=result,
                                                         reason="no sandbox")) as w:
        out = gateruns.run_collect(w, "collect", _diff(w), _listing(), [NEW])
        assert out.outcome == "isolation" and out.seal is None
        assert out.reason == f"proof isolation {result}: no sandbox"
        assert out.facts.result == result


def test_a_collect_pass_that_never_starts_a_test_for_a_double_that_is_not_enforced():
    with world.harden_world(boundary=world.StubBoundary("unavailable", reason="none here")) as w:
        out = gateruns.run_collect(w, "collect", _diff(w), _listing(), [NEW])
        assert out.outcome == "isolation" and out.seal is None


def test_a_patch_that_does_not_apply_or_a_prep_fault_is_a_platform_error_not_a_refusal():
    with world.harden_world() as w:
        bad = gateruns.run_collect(w, "collect", "diff --git a/x b/x\n--- a/x\n+++ b/x\n@@ -1 +1 @@\n-1\n+2\n",
                                   (), [])
        assert bad.outcome == "error" and bad.reason.startswith("patch did not apply")
    with world.harden_world(material=Material(needles=("def test_value_is_one",))) as w:
        out = gateruns.run_collect(w, "collect", _diff(w), _listing(), [NEW])
        assert out.outcome == "error" and out.reason == f"forbidden material on disk: {NEW}"


# --- the seal and the per-id runs of run_arm (task 3.15) ---------------------------------------------

def _sealed(w, text=world.GOOD_NEW_TEST):
    diff = _diff(w, text)
    out = gateruns.run_collect(w, "collect", diff, _listing(text), [NEW])
    assert out.outcome == "sealed", out
    world.fill_baselines(w, None, seeds=(0,))
    return diff, out.seal


def test_run_arm_rechecks_the_seal_against_the_baseline_of_the_same_arm_and_seed():
    with world.harden_world() as w:
        diff, seal = _sealed(w)
        ids = [i.node_id for i in seal.items]
        record, runs = gateruns.run_arm(w, "base-full-0", diff, "full", 0, "base", "base", seal=seal, per_id=ids)
        assert record.verdict == "ESCAPED" and len(runs) == 1 and runs[0].answer == "executed"
        # a seal that the collect phase of the run does not hold is a DID_NOT_RUN naming the fault
        other = dataclasses.replace(seal, items=(dataclasses.replace(seal.items[0], line=seal.items[0].line + 7),))
        record, runs = gateruns.run_arm(w, "base-full-0", diff, "full", 0, "base", "base", seal=other)
        assert record.verdict == "DID_NOT_RUN" and runs == ()
        assert record.reason, record
        # no baseline record for this arm and seed: the answer names the missing record
        w.baselines.clear()
        record, _ = gateruns.run_arm(w, "base-full-0", diff, "full", 0, "base", "base", seal=seal)
        assert record.verdict == "DID_NOT_RUN" and record.reason == "collection record not available"


def test_per_id_runs_each_take_their_own_scratch_and_label_and_name_exactly_one_id():
    with world.harden_world() as w:
        diff, seal = _sealed(w)
        ids = [i.node_id for i in seal.items]
        record, runs = gateruns.run_arm(w, "base-full-0", diff, "full", 0, "base", "base", seal=seal, per_id=ids)
        (one,) = runs
        assert one.run.selected_test_ids == (ids[0],) and one.run.label != record.label
        scratches = [s for _p, s in w.boundary.starts]
        assert len(scratches) == len(set(scratches))  # the collect pass, the baselines, the arm run, the id run
        assert scratches[-1] != scratches[-2] and scratches[-1].name.startswith("scratch-")
        assert record.judge is not None and one.run.judge is not None


def test_per_id_without_a_seal_is_refused():
    with world.harden_world() as w:
        with pytest.raises(ValueError):
            gateruns.run_arm(w, "R1", None, "full", 0, "base", "base", per_id=("tests/test_app.py::test_value",))
