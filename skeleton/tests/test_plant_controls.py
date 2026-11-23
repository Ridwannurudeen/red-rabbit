"""Tests for the controls: the pure judges, the control stage and the Controls_Folder."""

from __future__ import annotations

import dataclasses
import json

import pytest

from _plant_world import PlantWorld, no_real_kiro, repo_files  # noqa: F401 - fixture
from redrabbit import procguard
from redrabbit.manifest import load_rabbits
from redrabbit.planter import candidates as slotmod
from redrabbit.planter.controls import ControlResult, judge_clean, judge_loud
from redrabbit.planter.diffcheck import DiffCheck, check_diff
from redrabbit.planter.output import write_out_folder
from redrabbit.planter.pipeline import (
    RunContext, stage_combined, stage_controls, stage_planter, stage_witness,
)
from redrabbit.planter.plan import Limits, PlantOutcome
from redrabbit.planter.proof import ProofInputs
from redrabbit.planter.witnessrun import WitnessRun
from redrabbit.records import Promise

MOD = "VALUE = 1\nOTHER = 5\n\n\ndef read():\n    return VALUE\n"
REPO_TEST = (
    "from pkg.mod import OTHER, read\n\n\n"
    "def test_read():\n    assert read() == 1\n\n\n"
    "def test_other():\n    assert OTHER == 5\n"
)
OK_DIFF = DiffCheck(True, "", ("pkg/mod.py",), 1, 2)
NOOP_TEXT = (
    "diff --git a/pkg/mod.py b/pkg/mod.py\nindex 1111111..2222222 100644\n--- a/pkg/mod.py\n"
    "+++ b/pkg/mod.py\n@@ -1 +1 @@\n-VALUE = 1\n+VALUE = 1\n"
)


@pytest.fixture(autouse=True)
def _clean_escapes(no_real_kiro):  # noqa: F811
    procguard.take_escapes()
    yield
    procguard.take_escapes()


@pytest.fixture
def world():
    files = repo_files()
    files["pkg/mod.py"] = MOD
    files["tests/test_mod.py"] = REPO_TEST
    w = PlantWorld(files)
    yield w
    w.close()


def run_controls_stage(world, monkeypatch, controls=True, **script):
    world.script(monkeypatch, **script)
    promises = (Promise("1", "WHEN the value is read THEN the system SHALL give 1", 3),)
    plan = dataclasses.replace(
        world.ctx.plan, promises=promises, selected_ids=("1",), controls=controls
    )
    ctx = RunContext(plan, world.ctx.ledger, world.ctx.scratch_store, Limits(session=60, witness=120))
    stage_witness(ctx, promises[0])
    stage_combined(ctx)
    assert ctx.witnesses["1"].valid
    stage_controls(ctx)
    return ctx


def by_mode(ctx):
    return {c.mode: c for c in ctx.controls}


def control_launches(world):
    return [r for r in world.launches() if r["argv"][r["argv"].index("--agent") + 1] == "red-rabbit-planter"]


# ---------------------------------------------------------------- pure judges

def own(exit_code=1, executed=1, failing=("test_w1.py::test_s1",), timed_out=False):
    return WitnessRun(exit_code, 1, executed, 0, 0, tuple(failing), timed_out, 0.1, "")


def proof_inputs(applies=True, run=None, dnr=""):
    return ProofInputs(applies, "" if applies else "bad hunk", run, (), (), (), True, dnr)


def test_judge_loud_valid_when_diff_passes_patch_applies_and_own_witness_fails():
    assert judge_loud(OK_DIFF, proof_inputs(run=own())) == (True, "")


@pytest.mark.parametrize(
    "diff, p, text",
    [
        (None, proof_inputs(run=own()), "no diff"),
        (DiffCheck(False, "not narrow", (), 3, 20), proof_inputs(run=own()), "not narrow"),
        (OK_DIFF, proof_inputs(applies=False), "patch did not apply"),
        (OK_DIFF, proof_inputs(run=own(exit_code=0, failing=())), "bug is not real"),
        (OK_DIFF, proof_inputs(run=own(exit_code=None, timed_out=True)), "timed out"),
        (OK_DIFF, proof_inputs(dnr="ContainError: x"), "ContainError"),
    ],
)
def test_judge_loud_invalid_outcomes(diff, p, text):
    ok, reason = judge_loud(diff, p)
    assert not ok and text in reason


def test_judge_loud_needs_no_isolation():
    p = ProofInputs(True, "", own(), (), (), ("2",), True, "")
    assert judge_loud(OK_DIFF, p) == (True, "")


GOOD_ARMS = {"examples": "ESCAPED", "full": "ESCAPED"}


def test_judge_clean_valid():
    assert judge_clean(OK_DIFF, 2, True, GOOD_ARMS) == (True, "")


@pytest.mark.parametrize(
    "diff, lines, green, arms, text",
    [
        (None, 2, True, GOOD_ARMS, "no diff"),
        (DiffCheck(False, "not narrow", (), 3, 20), 2, True, GOOD_ARMS, "not narrow"),
        (OK_DIFF, 0, True, GOOD_ARMS, "no change"),
        (OK_DIFF, 2, False, GOOD_ARMS, "not green"),
        (OK_DIFF, 2, True, {"examples": "CAUGHT", "full": "ESCAPED"}, "examples arm answered CAUGHT"),
        (OK_DIFF, 2, True, {"examples": "ESCAPED", "full": "CAUGHT"}, "full arm answered CAUGHT"),
        (OK_DIFF, 2, True, {"examples": "ESCAPED"}, "full arm did not run"),
    ],
)
def test_judge_clean_invalid_outcomes(diff, lines, green, arms, text):
    ok, reason = judge_clean(diff, lines, green, arms)
    assert not ok and text in reason


def test_judge_clean_red_baseline_is_invalid_with_that_reason():
    arms = {"examples": "DID_NOT_RUN", "full": "DID_NOT_RUN"}
    ok, reason = judge_clean(OK_DIFF, 2, True, arms, {"examples": "baseline is red"})
    assert not ok and "baseline is red" in reason


# ---------------------------------------------------------------- the control stage

def test_controls_are_in_their_own_folder_only(world, monkeypatch, tmp_path):
    ctx = run_controls_stage(world, monkeypatch, mode="witness-valid", planter_mode="control-loud")
    # Both sessions play the loud edit here; the clean one is invalid for its own reasons.
    loud = by_mode(ctx)["loud"]
    assert loud.valid and loud.rabbit_id == "ctl-loud-1" and loud.path == "controls/ctl-loud-1.diff"
    outcome = PlantOutcome(controls=ctx.controls, control_diffs=ctx.control_diffs)
    out = tmp_path / "out"
    write_out_folder(out, outcome)
    top = json.loads((out / "rabbits.json").read_text(encoding="utf-8"))
    assert top == {"rabbits": []}
    assert not list(out.glob("*.diff")) and (out / "controls" / "ctl-loud-1.diff").is_file()
    manifest = json.loads((out / "controls" / "rabbits.json").read_text(encoding="utf-8"))
    (item,) = manifest["rabbits"]
    assert item["diff"] == "ctl-loud-1.diff" and item["criterion"] == "1"
    assert item["description"] == "control loud: S1: the first call"
    loaded = load_rabbits(out / "controls", world.repo, [Promise("1", "text", 3)])
    assert [r.rabbit_id for r, _ in loaded] == ["ctl-loud-1"]


def test_both_valid_controls_get_their_ids_and_descriptions(world, monkeypatch, tmp_path):
    ctx = run_controls_stage(
        world, monkeypatch, mode="witness-valid",
        planter_mode="control-loud",
    )
    assert [c.rabbit_id for c in ctx.controls] == ["ctl-loud-1", "ctl-clean-1"]
    # a clean control that breaks the witness is invalid and goes to rejected/ with its reason
    clean = by_mode(ctx)["clean"]
    assert not clean.valid and "not green" in clean.reason
    assert ctx.control_rejected_diffs == {"ctl-clean-1": clean.diff}
    outcome = PlantOutcome(
        controls=ctx.controls, control_diffs=ctx.control_diffs, rejected_diffs=ctx.control_rejected_diffs,
    )
    out = tmp_path / "out"
    write_out_folder(out, outcome)
    assert (out / "rejected" / "ctl-clean-1.diff").is_file()
    assert not (out / "controls" / "ctl-clean-1.diff").exists()


def test_no_session_and_no_controls_folder_without_the_flag(world, monkeypatch, tmp_path):
    ctx = run_controls_stage(
        world, monkeypatch, controls=False, mode="witness-valid", planter_mode="control-loud"
    )
    assert ctx.controls == [] and control_launches(world) == []
    assert not any(s.role == "control" for s in ctx.sessions)
    out = tmp_path / "out"
    write_out_folder(out, PlantOutcome(controls=ctx.controls, control_diffs=ctx.control_diffs))
    assert not (out / "controls").exists()


def test_two_control_sessions_are_counted_when_controls_is_set(world, monkeypatch):
    ctx = run_controls_stage(world, monkeypatch, mode="witness-valid", planter_mode="control-loud")
    assert [s.role for s in ctx.sessions] == ["witness", "control", "control"]
    assert ctx.sessions_started == 3 and len(control_launches(world)) == 2
    assert world.worktrees() == 1 and world.live_entries() == []


def test_clean_control_valid_when_witnesses_green_and_both_arms_escape(world, monkeypatch):
    ctx = run_controls_stage(world, monkeypatch, mode="witness-valid", planter_mode="control-clean")
    clean = by_mode(ctx)["clean"]
    assert clean.valid, clean.reason
    assert clean.arms == {"examples": "ESCAPED", "full": "ESCAPED"}
    assert clean.proof == {"applies": "pass", "witnesses_green": "pass"}
    assert "-    return VALUE\n+    return (VALUE)\n" in clean.diff
    assert clean.reason == "S1: the first call" and ctx.control_diffs["ctl-clean-1"] == clean.diff
    loud = by_mode(ctx)["loud"]  # the clean rewrite does not break the promise
    assert not loud.valid and "bug is not real" in loud.reason


def test_clean_control_that_a_gate_blocks_is_invalid(world, monkeypatch):
    ctx = run_controls_stage(
        world, monkeypatch, mode="witness-valid", planter_mode="control-clean-gate-blocked"
    )
    clean = by_mode(ctx)["clean"]
    assert not clean.valid and clean.proof["witnesses_green"] == "pass"
    assert clean.arms is not None and "CAUGHT" in clean.arms.values()
    assert "a gate blocks the clean control" in clean.reason
    assert "ctl-clean-1" not in ctx.control_diffs and "ctl-clean-1" in ctx.control_rejected_diffs


def test_clean_control_with_a_no_op_change_is_refused(world, monkeypatch):
    ctx = run_controls_stage(world, monkeypatch, mode="witness-valid", planter_mode="control-clean-noop")
    clean = by_mode(ctx)["clean"]
    assert not clean.valid and clean.stage == "slot" and "no change" in clean.reason
    assert not clean.reached_worktree and clean.diff == ""


def test_clean_control_with_a_no_op_hunk_is_refused_before_a_worktree(world, monkeypatch):
    monkeypatch.setattr(slotmod, "compute_diff", lambda changed: slotmod.DiffResult("diff", NOOP_TEXT, ""))
    ctx = run_controls_stage(world, monkeypatch, mode="witness-valid", planter_mode="control-clean")
    clean = by_mode(ctx)["clean"]
    assert not clean.valid and clean.reason == "no-op hunk" and not clean.reached_worktree
    assert clean.diff_check is not None and not clean.diff_check.ok
    assert check_diff(NOOP_TEXT).reason == "no-op hunk"


def test_record_entry_holds_kind_mode_expected_verdict_proof_and_path(world, monkeypatch):
    ctx = run_controls_stage(world, monkeypatch, mode="witness-valid", planter_mode="control-loud")
    loud = by_mode(ctx)["loud"].to_entry()
    assert (loud.kind, loud.mode, loud.expected_verdict) == ("control", "loud", "CAUGHT")
    assert loud.valid and loud.path == "controls/ctl-loud-1.diff" and loud.diff_check == "ok"
    assert loud.proof == {"applies": "pass", "own_witness_fails": "pass"}
    clean = by_mode(ctx)["clean"].to_entry()
    assert (clean.mode, clean.expected_verdict, clean.valid, clean.path) == ("clean", "ESCAPED", False, None)
    assert clean.reason


def test_control_result_is_frozen_and_keeps_its_fields():
    r = ControlResult("loud", "ctl-loud-1", "1", False, "why", None, {}, None)
    assert r.expected_verdict == "CAUGHT" and r.to_entry().diff_check == "not run"
    with pytest.raises(dataclasses.FrozenInstanceError):
        r.valid = True  # type: ignore[misc]
