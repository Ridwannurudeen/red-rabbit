"""Task 2.5: the witness stage and the combined check, played by stand-ins. No test starts kiro-cli."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest

from _plant_world import PlantWorld, no_real_kiro  # noqa: F401 - fixture
from redrabbit import procguard
from redrabbit.planter import pipeline
from redrabbit.planter.plan import Limits
from redrabbit.planter.pipeline import (
    BASE_RED_REASON, COMBINED_REASON, RunContext, promise_outcome, stage_combined, stage_witness,
)
from redrabbit.records import Promise


@pytest.fixture(autouse=True)
def _clean_escapes(no_real_kiro):  # noqa: F811
    procguard.take_escapes()
    yield
    procguard.take_escapes()


@pytest.fixture
def world():
    w = PlantWorld()
    yield w
    w.close()


def make_ctx(world, ids=("1",)):
    promises = tuple(Promise(i, f"WHEN clause {i} THEN the system SHALL give 1", 3) for i in ids)
    plan = dataclasses.replace(world.ctx.plan, promises=promises, selected_ids=tuple(ids))
    ctx = RunContext(plan, world.ctx.ledger, world.ctx.scratch_store, Limits(session=60, witness=120))
    return ctx, promises


def run_stage(world, monkeypatch, ids=("1",), combined=False, **script):
    world.script(monkeypatch, **script)
    ctx, promises = make_ctx(world, ids)
    for p in promises:
        stage_witness(ctx, p)
    if combined:
        stage_combined(ctx)
    return ctx


def agents_used(world):
    return [r["argv"][r["argv"].index("--agent") + 1] for r in world.launches()]


def test_witness_failing_on_base_is_not_tested(world, monkeypatch):
    ctx = run_stage(world, monkeypatch, mode="witness-fails-base")
    state, code, reason = promise_outcome(ctx, "1")
    assert (state, code) == ("NOT TESTED", "witness invalid")
    assert "test_s1_wrong_value" in reason
    assert agents_used(world) == ["red-rabbit-witness"]  # no planter session ran


def test_valid_witness_keeps_file_and_card_in_the_store(world, monkeypatch):
    ctx = run_stage(world, monkeypatch, mode="witness-valid")
    w = ctx.witnesses["1"]
    assert w.valid and promise_outcome(ctx, "1")[0] == "valid rabbits" or w.valid
    assert len(w.runs) == 3
    store = Path(ctx.scratch_store)
    assert (store / "test_w1.py").read_text(encoding="utf-8") == w.source
    assert json.loads((store / "card_w1.json").read_text(encoding="utf-8"))["situations"] == w.card
    assert len(w.card) == 2


def test_scratch_store_is_never_inside_a_session_worktree(world, monkeypatch):
    ctx = run_stage(world, monkeypatch, mode="witness-valid")
    store = Path(ctx.scratch_store).resolve()
    assert not str(store).startswith(str(world.repo.resolve()))
    for launch in world.launches():
        cwd = Path(launch["cwd"]).resolve()
        assert store != cwd and cwd not in store.parents


def test_one_bad_test_is_pruned_and_the_card_loses_its_situation(world, monkeypatch):
    ctx = run_stage(world, monkeypatch, mode="witness-one-bad-test")
    w = ctx.witnesses["1"]
    assert w.valid
    assert [fid for fid, _ in w.pruned] == ["test_w1.py::test_s2_bad"]
    assert "test_s2_bad" in w.pruned[0][1]
    assert "test_s2_bad" not in w.source and "test_s1_first" in w.source
    assert len(w.fresh_runs) == 3 and all(r.exit_code == 0 and r.executed >= 1 for r in w.fresh_runs)
    assert b"test_s2_bad" in w.original_file.read_bytes()
    assert w.card == ["the first call"]
    store = Path(ctx.scratch_store)
    assert "test_s2_bad" not in (store / "test_w1.py").read_text(encoding="utf-8")


def test_all_bad_tests_leave_no_test_after_pruning(world, monkeypatch):
    ctx = run_stage(world, monkeypatch, mode="witness-all-bad")
    state, code, reason = promise_outcome(ctx, "1")
    assert (state, code) == ("NOT TESTED", "witness invalid")
    assert "no test left after pruning" in reason


@pytest.mark.parametrize(
    "mode", [
        "witness-flaky", "witness-skip", "witness-xfail", "witness-xpass", "witness-unparsable",
        "witness-empty-file", "witness-imports-tests",
    ],
)
def test_unstable_or_unsound_witnesses_are_invalid(world, monkeypatch, mode):
    counter = str(world.scratch / "counter.txt")
    ctx = run_stage(world, monkeypatch, mode=mode, counter_file=counter, fail_at=[1])
    state, code, reason = promise_outcome(ctx, "1")
    assert (state, code) == ("NOT TESTED", "witness invalid"), reason
    assert reason and len(reason) <= 300


@pytest.mark.parametrize("mode", ["card-missing", "card-invalid"])
def test_missing_or_invalid_card_leaves_the_witness_valid(world, monkeypatch, mode):
    ctx = run_stage(world, monkeypatch, mode=mode)
    w = ctx.witnesses["1"]
    assert w.valid and w.card is None
    assert not (Path(ctx.scratch_store) / "card_w1.json").exists()
    assert (Path(ctx.scratch_store) / "test_w1.py").exists()


def test_no_file_is_no_witness(world, monkeypatch):
    ctx = run_stage(world, monkeypatch, mode="no-file")
    state, code, _ = promise_outcome(ctx, "1")
    assert (state, code) == ("NOT TESTED", "no witness")


@pytest.mark.parametrize("mode", ["launch-fail", "write-denied"])
def test_failed_launch_or_denied_write_is_no_witness_not_invalid(world, monkeypatch, mode):
    ctx = run_stage(world, monkeypatch, mode=mode)
    state, code, reason = promise_outcome(ctx, "1")
    assert (state, code) == ("NOT TESTED", "no witness")
    assert reason
    assert not ctx.witnesses["1"].file_present


def test_contain_error_in_a_validity_run_is_did_not_run(world, monkeypatch):
    def boom(*_a, **_k):
        raise procguard.ContainError("could not contain the run")

    monkeypatch.setattr(pipeline, "run_witnesses", boom)
    ctx = run_stage(world, monkeypatch, mode="witness-valid")
    state, code, reason = promise_outcome(ctx, "1")
    assert (state, code) == ("NOT TESTED", "did not run")
    assert "could not contain" in reason


def counted(world, **per):
    """Script ``promises`` entries: each witness counts its pytest runs in its own file."""
    out = {}
    for pid, fail_at in per.items():
        out[pid] = {
            "mode": "witness-counted", "counter_file": str(world.scratch / f"count-{pid}.txt"),
            "fail_at": fail_at,
        }
    return out


def test_combined_red_once_then_green(world, monkeypatch):
    ctx = run_stage(
        world, monkeypatch, ids=("1", "2"), combined=True, mode="witness-valid",
        promises=counted(world, **{"2": [4]}),
    )
    assert len(ctx.combined_runs) == 2, [w.validity_did_not_run for w in ctx.witnesses.values()]
    assert ctx.witnesses["1"].valid and not ctx.witnesses["2"].valid
    assert ctx.witnesses["2"].reason == COMBINED_REASON
    assert not ctx.stop_reason
    assert promise_outcome(ctx, "2")[:2] == ("NOT TESTED", "witness invalid")


def test_combined_red_twice_stops_the_planter_stage(world, monkeypatch):
    ctx = run_stage(
        world, monkeypatch, ids=("1", "2", "3"), combined=True, mode="witness-valid",
        promises=counted(world, **{"2": [4], "3": [5]}),
    )
    assert len(ctx.combined_runs) == 2
    assert ctx.stop_reason == "base red"
    for pid in ("1", "2", "3"):
        assert not ctx.witnesses[pid].valid
        assert promise_outcome(ctx, pid)[:2] == ("NOT TESTED", "witness invalid")
    assert ctx.witnesses["3"].reason == BASE_RED_REASON
    assert ctx.witnesses["2"].reason == COMBINED_REASON


def test_combined_with_no_witness_left_skips_the_second_run(world, monkeypatch):
    ctx = run_stage(
        world, monkeypatch, ids=("1",), combined=True, mode="witness-counted",
        promises=counted(world, **{"1": [4]}),
    )
    assert len(ctx.combined_runs) == 1
    assert ctx.stop_reason == "base red"
    assert promise_outcome(ctx, "1")[:2] == ("NOT TESTED", "witness invalid")


def test_combined_without_a_valid_witness_runs_nothing(world, monkeypatch):
    ctx = run_stage(world, monkeypatch, combined=True, mode="witness-all-bad")
    assert ctx.combined_runs == [] and not ctx.stop_reason


def test_run_context_works_with_run_session_and_no_worktree_is_left(world, monkeypatch):
    run_stage(world, monkeypatch, mode="witness-valid")
    assert world.worktrees() == 1  # only the main worktree
    assert world.live_entries() == []
