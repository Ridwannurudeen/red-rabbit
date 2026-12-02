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


def test_own_witness_that_still_passes_is_not_a_real_bug(monkeypatch):
    from _plant_world import repo_files

    files = repo_files()
    files["pkg/mod.py"] = BASE_MOD + "SPARE = 0\n"
    w = PlantWorld(files)
    try:
        ctx, _ = plant(w, monkeypatch, mode="proposal-own-witness-passes")
        (cand,) = ctx.planters["1"].candidates
        assert (cand.stage, cand.reason) == ("own witness", "bug is not real (exit code 0)")
        assert cand.reached_proof and cand in ctx.planters["1"].rejected
        assert promise_outcome(ctx, "1")[:2] == ("NOT TESTED", "no rabbit bred")
    finally:
        w.close()


def test_a_free_form_addition_is_outside_the_mutation_grammar(world, monkeypatch):
    ctx, _ = plant(world, monkeypatch, mode="edit-own-witness-passes")
    (cand,) = ctx.planters["1"].candidates
    assert cand.stage == "mutation" and "outside the mutation grammar" in cand.reason and not cand.reached_proof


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


# ------------------------------------------------------------------ task 5.2: the run and its failure paths

import subprocess
import sys

from redrabbit import containment
from redrabbit.headcount import HeadcountError
from redrabbit.planter import plantrecord
from redrabbit.worktree import WorktreeManager, WorktreeRemoveError

USAGE = ["pool: 1.00/100 credits used", "pool: 1.50/100 credits used"]


def whole_run(world, monkeypatch, ids=("1",), prefix=None, **script):
    """``pipeline.run`` on a plan of ``ids``. Returns (outcome, out folder)."""
    world.script(monkeypatch, **script)
    promises = tuple(Promise(i, f"WHEN clause {i} THEN the system SHALL give 1", 3) for i in ids)
    plan = dataclasses.replace(
        world.ctx.plan, promises=promises, selected_ids=tuple(ids),
        kiro_cli=tuple(prefix or world.ctx.plan.kiro_cli),
    )
    outcome = pipeline.run(plan, Limits(session=60, witness=120, usage=30))
    return outcome, Path(plan.out)


def out_names(out: Path) -> list[str]:
    if not out.exists():
        return []
    return sorted(p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file())


def load_record(out: Path):
    return plantrecord.loads((out / "planter-record.json").read_text(encoding="utf-8"))


def test_containment_error_exits_1_with_no_session_and_no_pytest(world, monkeypatch, capsys):
    def refuse(repo, *a, **k):
        raise containment.ContainmentError("containment is not installed")

    def no_pytest(*a, **k):
        raise AssertionError("pytest must not start")

    monkeypatch.setattr(containment, "verify", refuse)
    monkeypatch.setattr(pipeline, "run_witnesses", no_pytest)
    monkeypatch.setattr(pipeline, "run_witnesses_together", no_pytest)
    outcome, out = whole_run(world, monkeypatch, mode="edit-narrow-valid")
    assert outcome.exit_code == 1 and outcome.status == "containment"
    assert world.launches() == [] and not world.log.exists()
    assert world.worktrees() == 1 and world.live_entries() == []
    assert out_names(out) == ["planter-record.json"]
    record = load_record(out)
    assert record.run.status == "containment" and record.cost.sessions_started.total == 0
    assert record.cost.before is None and record.cost.after is None
    assert record.headcount.result == "not run"
    assert "containment is not installed" in capsys.readouterr().err


def test_removal_failure_writes_the_record_only_and_starts_no_further_session(world, monkeypatch, capsys):
    real = WorktreeManager.remove
    state = {}

    def failing(self, path, repo=None):
        state.setdefault("stuck", str(path))
        if str(path) == state["stuck"]:
            raise WorktreeRemoveError(f"forced failure for {path}")
        return real(self, path, repo)

    monkeypatch.setattr(WorktreeManager, "remove", failing)
    outcome, out = whole_run(world, monkeypatch, ids=("1", "2"), mode="edit-narrow-valid")
    assert outcome.exit_code == 1 and outcome.status == "removal failed"
    assert len(world.launches()) == 1  # no session after the stuck worktree
    assert out_names(out) == ["planter-record.json"]
    record = load_record(out)
    assert record.run.status == "removal failed" and record.headcount.result == "failed"
    assert record.cost.sessions_started.total == 1
    assert record.promises[1].reason_code == "did not run"
    err = capsys.readouterr()
    assert "forced failure" in err.err and "planter-record.json" in err.out
    monkeypatch.setattr(WorktreeManager, "remove", real)
    real(WorktreeManager(), Path(state["stuck"]), world.repo)


def test_headcount_error_writes_the_record_only_and_exits_1(world, monkeypatch, capsys):
    def boom(repo, record):
        raise HeadcountError("count mismatch forced")

    monkeypatch.setattr(pipeline, "run_headcount", boom)
    outcome, out = whole_run(world, monkeypatch, mode="edit-narrow-valid")
    assert outcome.exit_code == 1 and outcome.status == "headcount failed"
    assert out_names(out) == ["planter-record.json"]
    record = load_record(out)
    assert record.headcount.result == "failed" and "count mismatch forced" in record.headcount.message
    shown = capsys.readouterr()
    assert "count mismatch forced" in shown.err and "planter-record.json" in shown.out
    assert world.worktrees() == 1 and world.live_entries() == []


def test_double_red_base_commit_stops_the_run_and_exits_1(world, monkeypatch, capsys):
    outcome, out = whole_run(
        world, monkeypatch, ids=("1", "2", "3"), mode="witness-valid",
        promises=counted(world, **{"2": [4], "3": [5]}),
    )
    assert outcome.exit_code == 1 and outcome.status == "base red"
    assert out_names(out) == ["planter-record.json"]
    assert agents_used(world) == ["red-rabbit-witness"] * 3  # no planter session
    record = load_record(out)
    assert record.run.status == "base red"
    for entry in record.promises:
        assert (entry.state, entry.reason_code) == ("NOT TESTED", "witness invalid")
    assert record.promises[2].witness.invalid_reason == BASE_RED_REASON
    assert BASE_RED_REASON in capsys.readouterr().err


@pytest.mark.skipif(sys.platform != "win32", reason="a detached child escapes the job object on Windows only")
def test_detached_child_records_an_escape_and_later_stages_did_not_run(world, monkeypatch):
    outcome, out = whole_run(world, monkeypatch, ids=("1", "2"), mode="detached-child")
    assert len(world.launches()) == 1  # no further session after the escape
    record = load_record(out)
    assert record.sessions[0].escapes and "outside the job" in record.sessions[0].escapes[0]
    assert len(record.sessions) == 1
    assert (record.promises[1].state, record.promises[1].reason_code) == ("NOT TESTED", "did not run")
    assert record.cost.sessions_started.total == 1


def test_run_with_no_rabbit_writes_an_empty_manifest_and_exits_0(world, monkeypatch, capsys):
    outcome, out = whole_run(world, monkeypatch, mode="witness-valid")
    assert outcome.exit_code == 0 and outcome.status == "completed"
    assert json.loads((out / "rabbits.json").read_text(encoding="utf-8")) == {"rabbits": []}
    assert load_record(out).promises[0].reason_code == "no rabbit bred"
    shown = capsys.readouterr().out
    assert "the drill cannot run on this folder" in shown
    assert f"{out}: 0 rabbits, 2 Kiro sessions started" in shown


def git_state(repo: Path) -> dict:
    def g(*args):
        return subprocess.run(
            ["git", *args], cwd=str(repo), capture_output=True, encoding="utf-8", errors="replace", check=True,
        ).stdout

    return {
        "refs": g("for-each-ref", "--format=%(refname) %(objectname)"),
        "head": g("rev-parse", "HEAD"),
        "config": g("config", "--local", "--list"),
        "index": g("ls-files", "-s"),
        "status": g("status", "--porcelain", "--untracked-files=all"),
        "tree": sorted(
            (p.relative_to(repo).as_posix(), p.read_bytes()) for p in repo.rglob("*")
            if p.is_file() and ".git" not in p.relative_to(repo).parts
        ),
    }


def test_a_full_run_writes_the_folder_and_leaves_the_repository_unchanged(world, monkeypatch, capsys):
    before = git_state(world.repo)
    outcome, out = whole_run(world, monkeypatch, mode="edit-narrow-valid", usage=USAGE)
    assert outcome.exit_code == 0 and outcome.status == "completed"
    assert git_state(world.repo) == before
    assert world.worktrees() == 1 and world.live_entries() == []
    names = out_names(out)
    assert "p1-1-r1.diff" in names and "rabbits.json" in names and "planter-record.json" in names
    assert "witnesses/test_w1.py" in names
    manifest = json.loads((out / "rabbits.json").read_text(encoding="utf-8"))
    assert [r["criterion"] for r in manifest["rabbits"]] == ["1"]
    record = load_record(out)
    assert record.headcount.result == "passed" and record.headcount.planted_count == 1
    assert record.promises[0].state == "valid rabbits" and len(record.promises[0].rabbits) == 1
    assert record.cost.credits_used == pytest.approx(0.5)
    shown = capsys.readouterr().out
    assert "1: valid rabbits (-), 1 rabbits" in shown
    assert f"{out}: 1 rabbits, 2 Kiro sessions started" in shown


def test_session_count_counts_launched_sessions_only(world, monkeypatch):
    outcome, out = whole_run(world, monkeypatch, mode="edit-narrow-valid", usage=USAGE)
    record = load_record(out)
    assert [s.launched for s in record.sessions] == [True, True]
    assert record.cost.sessions_started == plantrecord.SessionCounts(1, 1, 0, 2)
    assert record.cost.before is not None and record.cost.after is not None


def test_a_run_that_starts_no_session_holds_count_0_and_the_first_reading_only(world, monkeypatch):
    missing = [str(world.scratch / "no-such-kiro-cli")]
    outcome, out = whole_run(world, monkeypatch, prefix=missing, mode="witness-valid")
    assert outcome.exit_code == 0
    record = load_record(out)
    assert all(not s.launched for s in record.sessions)
    assert record.cost.sessions_started.total == 0
    assert record.cost.before is not None and record.cost.after is None
    assert world.launches() == []


def test_scratch_store_is_removed_at_the_end(world, monkeypatch):
    import tempfile

    tmp = Path(tempfile.gettempdir())
    before = set(tmp.glob("redrabbit-plant-*"))
    whole_run(world, monkeypatch, mode="witness-valid")
    assert set(tmp.glob("redrabbit-plant-*")) == before


# ------------------------------------------------------------------ task 5.3: scripted full runs (examples)
#
# Full runs of ``python -m redrabbit plant`` through ``replay.main``. The matrix over modes is in
# ``test_plant_properties.py``. No test starts kiro-cli.

from _plant_world import SPEC, USAGE_ANSWERS, failing_witness_files, make_multi_world, run_plant_cli, standin_pids
from redrabbit.inputs import read_requirements
from redrabbit.manifest import load_rabbits
from redrabbit.planter import cli as plantcli
from redrabbit.replay import main as redrabbit_main

MULTI_OK = {
    "multi": True, "mode": "witness-valid", "planter_mode": "edit-narrow-valid", "usage": USAGE_ANSWERS,
}


@pytest.fixture(scope="module")
def full_run(tmp_path_factory):
    """One scripted full run on two promises: both witnesses valid, one rabbit each."""
    from _gitutil import remove_tree

    w = make_multi_world(2)
    import io
    from contextlib import redirect_stdout

    buf = io.StringIO()
    with redirect_stdout(buf):
        code, out = run_plant_cli(w, MULTI_OK)
    try:
        yield w, code, out, buf.getvalue()
    finally:
        w.close()


def test_full_run_exit_code_and_folder_layout(full_run):
    w, code, out, _printed = full_run
    assert code == 0
    names = out_names(out)
    assert [n for n in names if "/" not in n] == [
        "p1-1-r1.diff", "p2-2-r1.diff", "planter-record.json", "rabbits.json",
    ]
    assert {"witnesses/test_w1.py", "witnesses/test_w2.py", "witnesses/card_w1.json"} <= set(names)
    assert not [n for n in names if n.startswith("witnesses/invalid/")]
    assert not [n for n in names if n.startswith(("rejected/", "controls/"))]
    assert w.worktrees() == 1 and w.live_entries() == []
    record = load_record(out)
    assert [p.state for p in record.promises] == ["valid rabbits", "valid rabbits"]
    assert record.headcount.result == "passed" and record.headcount.planted_count == 2


def test_a_second_run_into_the_same_folder_exits_2(full_run, monkeypatch):
    w, _code, out, _ = full_run
    code, _ = run_plant_cli(w, MULTI_OK, out=out)
    assert code == 2


def test_written_folder_loads_with_load_rabbits(full_run):
    w, _code, out, _ = full_run
    criteria = read_requirements(w.repo, w.sha, Path(SPEC)).criteria
    loaded = load_rabbits(out, w.repo, criteria)
    assert [(r.rabbit_id, r.promise_id) for r, _text in loaded] == [("p1-1-r1", "1"), ("p2-2-r1", "2")]


def test_every_written_rabbit_fails_its_own_witness_only(full_run):
    w, _code, out, _ = full_run
    assert failing_witness_files(w, out, None) == set()
    assert failing_witness_files(w, out, "p1-1-r1.diff") == {"test_w1.py"}
    assert failing_witness_files(w, out, "p2-2-r1.diff") == {"test_w2.py"}


def test_the_written_folder_can_be_drilled_with_no_reviewer(full_run, capsys):
    w, _code, out, _ = full_run
    drill_out = w.scratch / "drill-out"
    code = redrabbit_main([
        "drill", "--repo", str(w.repo), "--spec", SPEC, "--rabbits", str(out), "--out", str(drill_out),
        "--gates", "examples",
    ])
    shown = capsys.readouterr()
    assert code == 0, shown.err
    assert (drill_out / "drill-record.json").is_file() and (drill_out / "promise-map.txt").is_file()
    agents = {r["argv"][r["argv"].index("--agent") + 1] for r in w.launches()}
    assert agents == {"red-rabbit-witness", "red-rabbit-planter"}  # no reviewer in the plant run
    assert len(w.launches()) == 4


def test_promise_table_is_printed_and_matches_the_record(full_run):
    _w, _code, out, printed = full_run
    table = plantcli.promise_table(load_record(out))
    assert table == "1: valid rabbits (-), 1 rabbits\n2: valid rabbits (-), 1 rabbits\n"
    assert table in printed
    assert f"plant: wrote {out}: 2 rabbits, 4 Kiro sessions started" in printed


def test_promise_table_names_the_reason_code_of_a_promise_with_no_witness():
    w = make_multi_world(2)
    try:
        script = dict(MULTI_OK, promises={"2": {"mode": "launch-fail"}})
        code, out = run_plant_cli(w, script)
        assert code == 0
        table = plantcli.promise_table(load_record(out))
        assert table.splitlines() == ["1: valid rabbits (-), 1 rabbits", "2: NOT TESTED (no witness), 0 rabbits"]
    finally:
        w.close()


def test_every_session_launch_has_v3_after_chat_and_none_trusts_all_tools(full_run):
    w, _code, _out, _ = full_run
    with open(w.log, encoding="utf-8") as fh:
        records = [json.loads(line) for line in fh if line.strip()]
    sessions = [r for r in records if not r.get("usage")]
    assert len(sessions) == 4 and len(records) == 6  # two /usage readings
    for r in sessions:
        argv = r["argv"]
        assert argv[argv.index("chat") + 1] == "--v3"
    for r in records:
        assert "--trust-all-tools" not in r["argv"] and "-a" not in r["argv"]


def test_no_process_of_the_standin_is_left_running(full_run):
    w, _code, _out, _ = full_run
    assert standin_pids(w) == []


# ------------------------------------------- trusted edit construction and the contextual proof

def test_a_proposal_becomes_a_rabbit_that_keeps_its_semantics_runner_context_and_failure_evidence(world, monkeypatch):
    from redrabbit.planter import plantrecord as pr

    ctx, _ = plant(world, monkeypatch, mode="proposal-narrow-valid")
    (rabbit,) = ctx.planters["1"].rabbits
    assert "-VALUE = 1\n+VALUE = 2\n" in rabbit.diff
    assert rabbit.mutation.rule == "change_numeric_literal" and rabbit.semantics == "context-free"
    assert dict(rabbit.own_runner)["pytest_loaded"] is True
    (failure, *_) = rabbit.own_failures
    assert failure.kind == "failure" and failure.phase == "call" and failure.test_id.startswith("test_w1.py::")
    entry = pipeline._rabbit_entry(ctx, rabbit)
    assert entry.semantics == "context-free" and entry.mutation["rule"] == "change_numeric_literal"
    assert entry.witness_after.runner["process"] == "pytest" and entry.witness_after.runner["argv"][0] == "python"
    assert entry.witness_after.failures[0].phase == "call"
    assert entry.proof.replay == pr.NO_ADAPTER_REPLAY and entry.proof.claim == "witness failure"
    saved = pr._rabbit_to(entry)["proof"]
    assert saved["claim"] == "witness failure" and saved["replay"]["status"] == "not replayed"
    assert "no neutral adapter" in saved["replay"]["reason"]
    shown = json.dumps(entry.witness_after.runner)
    assert str(world.repo) not in shown and "rr-witness-run" not in shown


def test_a_witness_aware_edit_is_refused_before_any_proof_worktree(world, monkeypatch):
    ctx, before = plant(world, monkeypatch, mode="edit-test-aware-a")  # case A of the review
    (cand,) = ctx.planters["1"].candidates
    assert cand.stage == "mutation" and not cand.reached_proof and "pkg/mod.py" in cand.files
    assert made_for_proof(ctx, before) == 0
    assert promise_outcome(ctx, "1")[:2] == ("NOT TESTED", "no rabbit bred")
    assert "outside the mutation grammar" in ctx.planters["1"].summary


def test_a_mutation_in_a_pre_existing_test_aware_branch_is_refused_with_the_stage_semantics(monkeypatch):
    from _plant_world import repo_files

    files = repo_files()
    files["pkg/mod.py"] = "import sys\n\n\ndef read():\n    if 'pytest' in sys.modules:\n        return 1\n    return 2\n"
    w = PlantWorld(files)
    try:
        ctx, before = plant(w, monkeypatch, mode="proposal-aware")
        (cand,) = ctx.planters["1"].candidates
        assert cand.stage == "semantics" and not cand.reached_proof and "pytest" in cand.reason
        assert made_for_proof(ctx, before) == 0
    finally:
        w.close()


def test_a_slice_that_cannot_be_resolved_leaves_the_rabbit_unverified_not_refused(monkeypatch):
    from _plant_world import repo_files
    from redrabbit.planter import plantrecord as pr
    from redrabbit.planter.output import _rabbit_description

    files = repo_files()
    files["pkg/mod.py"] = BASE_MOD
    files["pkg/other.py"] = "def broken(:\n"
    w = PlantWorld(files)
    try:
        ctx, _ = plant(w, monkeypatch, mode="proposal-narrow-valid")
        (rabbit,) = ctx.planters["1"].rabbits
        assert rabbit.semantics == "unresolved" and "does not parse" in rabbit.semantics_reason
        entry = pipeline._rabbit_entry(ctx, rabbit)
        assert entry.semantics == "unverified" and "does not parse" in entry.semantics_reason
        assert _rabbit_description(entry).endswith("]") and "[semantics unverified:" in _rabbit_description(entry)
        assert pr.RabbitEntry.__dataclass_fields__["semantics"].default == "unverified"
    finally:
        w.close()
