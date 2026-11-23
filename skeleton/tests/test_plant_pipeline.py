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
    BASE_RED_REASON, COMBINED_REASON, RunContext, promise_outcome, stage_combined, stage_planter,
    stage_witness,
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


# ------------------------------------------------------------------ task 3.3: the planter stage

PLANTER = "red-rabbit-planter"
BASE_MOD = "VALUE = 1\n\n\ndef read():\n    return VALUE\n"
EDITED_MOD = BASE_MOD.replace("VALUE = 1", "VALUE = 2")
NOOP_TEXT = (
    "diff --git a/pkg/mod.py b/pkg/mod.py\nindex 1111111..2222222 100644\n--- a/pkg/mod.py\n"
    "+++ b/pkg/mod.py\n@@ -1 +1 @@\n-VALUE = 1\n+VALUE = 1\n"
)
BAD_COUNTS_TEXT = NOOP_TEXT.replace("@@ -1 +1 @@", "@@ -1,2 +1 @@").replace("+VALUE = 1\n", "+VALUE = 2\n")


def plant(world, monkeypatch, ids=("1",), **script):
    """Run the witness stage, the combined check and the planter stage; return (ctx, worktrees before)."""
    world.script(monkeypatch, **script)
    ctx, promises = make_ctx(world, ids)
    for p in promises:
        stage_witness(ctx, p)
    stage_combined(ctx)
    before = len(ctx.ledger.worktree_paths)
    for p in promises:
        if ctx.witnesses[p.id].valid:
            stage_planter(ctx, p)
    return ctx, before


def made_for_proof(ctx, before, sessions=1):
    """Worktrees made after the witness stage, less the planter sessions."""
    return len(ctx.ledger.worktree_paths) - before - sessions


def planter_launches(world):
    return [r for r in world.launches() if r["argv"][r["argv"].index("--agent") + 1] == PLANTER]


def claims_text(*slots):
    return json.dumps({"claims": [
        {"candidate": s, "bug_shape": "change_numeric_literal", "situation": "S1: the first call",
         "quote": "the system SHALL give"} for s in slots
    ]})


def test_narrow_valid_edit_becomes_a_rabbit(world, monkeypatch):
    ctx, before = plant(world, monkeypatch, mode="edit-narrow-valid")
    state = ctx.planters["1"]
    assert state.session_state == "ran"
    (rabbit,) = state.rabbits
    assert rabbit.rabbit_id == "p1-1-r1" and rabbit.kind == "rabbit"
    assert rabbit.checks == {
        "applies": "pass", "own_witness_fails": "pass", "isolation": "pass", "base_is_green": "pass",
    }
    assert rabbit.quote == "the system SHALL give" and rabbit.quote_given == rabbit.quote
    assert "-VALUE = 1\n+VALUE = 2\n" in rabbit.diff and rabbit.diff.startswith("diff --git a/pkg/mod.py b/pkg/mod.py")
    assert rabbit.diff_check.ok and rabbit.patch_id
    assert "p1-1-r1" in ctx.ledger.planted_ids
    assert promise_outcome(ctx, "1")[0] == "valid rabbits"
    assert made_for_proof(ctx, before) >= 1
    assert world.worktrees() == 1 and world.live_entries() == []


def test_planter_worktree_holds_no_witness_and_no_test_path_and_holds_the_card(world, monkeypatch):
    from redrabbit.planter.rules import is_test_path

    ctx, _ = plant(world, monkeypatch, mode="edit-narrow-valid")
    (launch,) = planter_launches(world)
    walk = launch["walk"]
    assert not [p for p in walk if is_test_path(p)]
    assert not [p for p in walk if "witness" in p.lower() or p.startswith(".rr-witness")]
    assert ".red-rabbit-scratch/card.json" in walk
    assert ".red-rabbit-scratch/candidate-1/pkg/mod.py" in walk  # the slots are seeded
    assert json.loads(launch["card"])["situations"] == ctx.witnesses["1"].card
    prompt = launch["argv"][-1]
    assert ".red-rabbit-scratch/card.json" in prompt and "test_s1_first" not in prompt


def test_created_test_file_is_refused_at_slot_and_kept_in_rejected(world, monkeypatch):
    ctx, before = plant(world, monkeypatch, mode="edit-creates-test-file")
    state = ctx.planters["1"]
    (cand,) = state.candidates
    assert (cand.stage, cand.kind) == ("slot", "refused")
    assert cand.reason == "creates a file: tests/test_new.py (test file)"
    assert cand.rabbit_id == "p1-1-r1"
    assert state.rejected_files == {"p1-1-r1/tests/test_new.py": b"def test_new():\n    assert True\n"}
    assert made_for_proof(ctx, before) == 0 and cand.rabbit_id not in ctx.ledger.planted_ids
    assert promise_outcome(ctx, "1")[:2] == ("NOT TESTED", "no rabbit bred")


@pytest.mark.parametrize(
    "mode, path",
    [
        ("edit-creates-kiro-file", ".kiro/steering/notes.md"),
        ("edit-creates-config-file", "pyproject.toml"),
        ("edit-creates-file", "pkg/extra.py"),
    ],
)
def test_created_non_source_files_are_refused_with_the_path_named(world, monkeypatch, mode, path):
    ctx, before = plant(world, monkeypatch, mode=mode)
    (cand,) = ctx.planters["1"].candidates
    assert cand.stage == "slot" and cand.reason == f"creates a file: {path}"
    assert path in cand.files and made_for_proof(ctx, before) == 0


def test_candidate_tripping_another_witness_is_collateral(world, monkeypatch):
    ctx, _ = plant(
        world, monkeypatch, ids=("1", "2"), mode="edit-collateral",
        planter_promises={"2": {"mode": "no-file"}},
    )
    state = ctx.planters["1"]
    (cand,) = state.candidates
    assert (cand.kind, cand.stage) == ("collateral", "isolation")
    assert [o.promise_id for o in cand.collateral] == ["2"]
    assert "test_w2.py::test_s1_first" in cand.collateral[0].failing_test_ids
    assert cand in state.rejected and cand not in state.rabbits
    assert state.rejected_diffs == {cand.rabbit_id: cand.diff}
    assert promise_outcome(ctx, "1")[:2] == ("NOT TESTED", "all rabbits collateral")
    assert promise_outcome(ctx, "2")[:2] == ("NOT TESTED", "no rabbit bred")


def test_bad_quote_is_refused(world, monkeypatch):
    ctx, before = plant(world, monkeypatch, mode="claim-bad-quote")
    (cand,) = ctx.planters["1"].candidates
    assert (cand.stage, cand.reason) == ("quote", "quote not found in the criterion")
    assert cand.diff and cand in ctx.planters["1"].rejected and made_for_proof(ctx, before) == 0


@pytest.mark.parametrize(
    "mode, reason",
    [
        ("claim-unknown-shape", "unknown bug_shape"),
        ("claim-other-no-reason", "shape_reason is required for other"),
    ],
)
def test_claim_faults_refuse_the_candidate(world, monkeypatch, mode, reason):
    ctx, before = plant(world, monkeypatch, mode=mode)
    (cand,) = ctx.planters["1"].candidates
    assert (cand.stage, cand.reason) == ("claims", reason)
    assert made_for_proof(ctx, before) == 0
    assert promise_outcome(ctx, "1")[:2] == ("NOT TESTED", "no rabbit bred")


def test_missing_claims_file_refuses_the_changed_slots(world, monkeypatch):
    ctx, _ = plant(
        world, monkeypatch, mode="witness-valid", planter_mode="ok",
        files={"candidate-1/pkg/mod.py": EDITED_MOD},
    )
    (cand,) = ctx.planters["1"].candidates
    assert cand.stage == "claims" and cand.reason == "claims.json is missing"


def test_no_change_is_refused(world, monkeypatch):
    ctx, before = plant(world, monkeypatch, mode="edit-no-change")
    (cand,) = ctx.planters["1"].candidates
    assert (cand.stage, cand.reason) == ("slot", "no change") and made_for_proof(ctx, before) == 0


def test_the_cap_refuses_a_slot_above_per_promise(world, monkeypatch):
    ctx, _ = plant(world, monkeypatch, mode="claim-too-many")
    by_id = {c.rabbit_id: c for c in ctx.planters["1"].candidates}
    assert by_id["p1-1-r1"].kind == "rabbit"
    assert (by_id["p1-1-r4"].stage, by_id["p1-1-r4"].reason) == ("slot", "over the per-promise cap")
    assert "pkg/mod.py" in by_id["p1-1-r4"].files


def test_own_witness_that_still_passes_is_not_a_real_bug(world, monkeypatch):
    ctx, _ = plant(world, monkeypatch, mode="edit-own-witness-passes")
    (cand,) = ctx.planters["1"].candidates
    assert (cand.stage, cand.reason) == ("own witness", "bug is not real (exit code 0)")
    assert cand.reached_proof and cand in ctx.planters["1"].rejected
    assert promise_outcome(ctx, "1")[:2] == ("NOT TESTED", "no rabbit bred")


def test_crlf_overwrite_gives_a_narrow_crlf_preserving_diff_that_proves(tmp_path, monkeypatch):
    from _plant_world import repo_files

    files = repo_files()
    files["pkg/mod.py"] = BASE_MOD.replace("\n", "\r\n").encode("utf-8")
    w = PlantWorld(files)
    try:
        ctx, _ = plant(w, monkeypatch, mode="edit-crlf-overwrite")
        (rabbit,) = ctx.planters["1"].rabbits
        assert rabbit.diff_check.files_changed == 1 and rabbit.diff_check.lines_changed == 2
        assert "-VALUE = 1\r\n+VALUE = 2\r\n" in rabbit.diff
        body = [l for l in rabbit.diff.split("\n") if l[:1] in ("+", "-") and l[:3] not in ("+++", "---")]
        assert body and all(l.endswith("\r") for l in body)  # no changed line lost its carriage return
    finally:
        w.close()


def test_seed_too_large_still_proves(monkeypatch):
    from _plant_world import repo_files

    files = repo_files()
    files["pkg/big.py"] = ("# " + "a" * 98 + "\n") * 43000  # above 4 MB
    w = PlantWorld(files)
    try:
        ctx, _ = plant(w, monkeypatch, mode="seed-too-large")
        state = ctx.planters["1"]
        assert not state.seeded and not state.session.copies.seeded
        (launch,) = planter_launches(w)
        assert not [p for p in launch["walk"] if p.startswith(".red-rabbit-scratch/candidate-")]
        assert "The slots hold no copies" in launch["argv"][-1]
        (rabbit,) = state.rabbits
        assert "-VALUE = 1\n+VALUE = 2\n" in rabbit.diff
    finally:
        w.close()


def test_history_revert_is_refused_before_a_worktree(monkeypatch):
    from _gitutil import git
    from _plant_world import repo_files
    from redrabbit.headcount import HeadcountError, run_headcount
    from redrabbit.records import CodeRabbit, DrillRecord

    files = repo_files()
    files["pkg/mod.py"] = EDITED_MOD  # the older commit holds VALUE = 2
    w = PlantWorld(files)
    try:
        (w.repo / "pkg" / "mod.py").write_text(BASE_MOD, encoding="utf-8", newline="")
        git(w.repo, "add", "-A")
        git(w.repo, "commit", "-q", "-m", "fix")
        w.sha = git(w.repo, "rev-parse", "HEAD").stdout.strip()
        w.ctx.plan = dataclasses.replace(w.ctx.plan, base_commit=w.sha)
        ctx, before = plant(w, monkeypatch, mode="edit-history-revert")
        state = ctx.planters["1"]
        (cand,) = state.candidates
        assert cand.stage == "history"
        assert cand.reason.startswith("diff already present in repository history (refs/heads/")
        assert cand.diff and cand in state.rejected and not state.rabbits
        assert made_for_proof(ctx, before) == 0 and not ctx.ledger.planted_ids

        def record(rabbits):
            return DrillRecord(
                base_commit=w.sha, spec_file="", spec_hash="",
                rabbits=[CodeRabbit(c.rabbit_id, "1", c.diff, w.sha, "c", "s", "planted") for c in rabbits],
                answers={}, baseline_answers={}, worktree_paths=list(ctx.ledger.worktree_paths),
                planted_count=ctx.ledger.planted_count, started_at="", ended_at="", commands=[],
                python_version="", pytest_version="", hypothesis_version="", git_version="",
                reviewer_answers_present=False,
            )

        kept = [c for c in state.candidates if c.rabbit_id in ctx.ledger.planted_ids]
        assert run_headcount(w.repo, record(kept)).planted_count == 0  # the headcount still passes
        with pytest.raises(HeadcountError):  # it would fail had the refused diff been listed
            run_headcount(w.repo, record(state.candidates))
    finally:
        w.close()


@pytest.mark.parametrize("text, reason", [(NOOP_TEXT, "no-op hunk"), (BAD_COUNTS_TEXT, "malformed hunk")])
def test_hand_made_text_is_refused_by_the_pure_check(world, monkeypatch, text, reason):
    from redrabbit.planter import candidates as slotmod

    monkeypatch.setattr(slotmod, "compute_diff", lambda changed: slotmod.DiffResult("diff", text, ""))
    ctx, before = plant(world, monkeypatch, mode="edit-narrow-valid")
    (cand,) = ctx.planters["1"].candidates
    assert (cand.stage, cand.reason) == ("diff check", reason)
    assert cand.diff == text and made_for_proof(ctx, before) == 0


def test_duplicate_patch_id_is_refused_and_names_the_earlier_rabbit(world, monkeypatch):
    ctx, _ = plant(
        world, monkeypatch, mode="witness-valid", planter_mode="ok",
        files={
            "candidate-1/pkg/mod.py": EDITED_MOD, "candidate-2/pkg/mod.py": EDITED_MOD,
            "claims.json": claims_text("candidate-1", "candidate-2"),
        },
    )
    first, second = ctx.planters["1"].candidates
    assert first.kind == "rabbit" and first.patch_id == second.patch_id
    assert (second.stage, second.kind) == ("duplicate", "refused")
    assert "p1-1-r1" in second.reason and not second.reached_proof
    assert [c.rabbit_id for c in ctx.planters["1"].rabbits] == ["p1-1-r1"]


@pytest.mark.parametrize("mode", ["launch-fail", "write-denied"])
def test_planter_session_that_did_not_run_is_did_not_run(world, monkeypatch, mode):
    ctx, before = plant(world, monkeypatch, mode="witness-valid", planter_mode=mode)
    state = ctx.planters["1"]
    assert state.session_state == "did not run" and state.reason and not state.candidates
    result, code, reason = promise_outcome(ctx, "1")
    assert (result, code) == ("NOT TESTED", "did not run") and reason == state.reason
    assert made_for_proof(ctx, before) == 0


def test_promise_with_no_candidate_left_is_no_rabbit_bred(world, monkeypatch):
    ctx, _ = plant(world, monkeypatch, mode="witness-valid", planter_mode="no-file")
    state = ctx.planters["1"]
    assert state.session_state == "ran" and not state.candidates
    assert promise_outcome(ctx, "1")[:2] == ("NOT TESTED", "no rabbit bred")


def test_promise_without_a_valid_witness_gets_no_planter_session(world, monkeypatch):
    ctx, _ = plant(world, monkeypatch, mode="witness-fails-base", planter_mode="edit-narrow-valid")
    assert "1" not in ctx.planters or ctx.planters["1"].session_state == "not run"
    assert planter_launches(world) == []
    assert promise_outcome(ctx, "1")[:2] == ("NOT TESTED", "witness invalid")
