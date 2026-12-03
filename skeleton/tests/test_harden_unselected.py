"""Property 12 (task 4.6) and the Unselected_Hole example tests (task 5.7).

Validates: Requirements 2.10, 2.11, 3.7, 15.5, 15.6, 15.7, 16.2, 16.7, 17.1, 19.13.

Property 12: every Hole of the input Drill_Record appears exactly once, unselected ones are ``NOT RUN`` and never
CLOSED, no Promise that is not a Hole appears, and only a selected CLOSED entry gets a ``git apply`` line. The
generator draws the Promises (escaped, caught, no rabbit, NOT TESTED in the raw JSON, plus rabbits of a
Promise that is not in the spec), a partial selection (empty meaning all, a single Hole, all but one) and any
outcome of the selected Holes. It checks ``assemble_promises``, ``apply_lines`` and the file list of the
Out_Folder. (Task 4.6 names ``test_harden_output.py`` for the file-list check; that file belongs to another
job, so the check is here.)

The example tests run the command line once, for real, with the stand-in ``kiro-cli``, ``StubBoundary(enforced)``
and a fake breeder, on two Holes with ``--promise`` naming one. No test starts kiro-cli.
"""

from __future__ import annotations

import contextlib
import dataclasses
import io
import os
import shutil
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

import _harden_standins as standins
import _harden_world as world
import test_harden_pipeline as tp
from redrabbit.hardener import cli, hardenrecord, holes, output, pipeline
from redrabbit.records import DrillRecord, Promise

import test_harden_cli as tc
PROPERTY = settings(max_examples=40, deadline=None)
FAILING = ("hardener session", "attempt check", "base", "escape", "fresh", "collateral")


# ---------------------------------------------------------------------------------------------
# Property 12
# ---------------------------------------------------------------------------------------------

KINDS = ("escaped", "caught", "no rabbit", "not tested")


@st.composite
def drawn(draw):
    n = draw(st.integers(min_value=1, max_value=5))
    kinds = [draw(st.sampled_from(KINDS)) for _ in range(n)]
    outside = draw(st.integers(min_value=0, max_value=2))
    hole_positions = [i for i, k in enumerate(kinds) if k == "escaped"]
    mode = draw(st.sampled_from(("all", "single", "all but one")))
    named: list[int] = []
    if hole_positions and mode == "single":
        named = [draw(st.sampled_from(hole_positions))]
    elif len(hole_positions) > 1 and mode == "all but one":
        skip = draw(st.sampled_from(hole_positions))
        named = [i for i in hole_positions if i != skip]
    outcomes = [draw(st.sampled_from(("CLOSED",) + FAILING)) for _ in range(n)]
    with_diff = [draw(st.booleans()) for _ in range(n)]
    return kinds, outside, named, outcomes, with_diff


def _record(kinds, outside) -> tuple[DrillRecord, list[Promise], dict[str, str]]:
    promises = [Promise(f"AC-{i + 1}", f"text {i + 1}", i + 1) for i in range(len(kinds))]
    rabbits, answers, raw = [], {}, {}
    for i, kind in enumerate(kinds):
        pid = promises[i].id
        if kind == "no rabbit":
            continue
        rid = f"r{i + 1}"
        rabbits.append(tp._rabbit(rid, pid, "diff", f"{rid} claim"))
        answers.update(tp._answers(rid, "CAUGHT" if kind == "caught" else "ESCAPED"))
        if kind == "not tested":
            raw[pid] = "no witness"
    for k in range(outside):
        rid = f"o{k}"
        rabbits.append(tp._rabbit(rid, f"OUT-{k}", "diff", f"{rid} claim"))
        answers.update(tp._answers(rid, "ESCAPED"))
    record = DrillRecord(
        base_commit="0" * 40, spec_file="s", spec_hash="0" * 64, rabbits=rabbits, answers=answers,
        baseline_answers={}, worktree_paths=[], planted_count=len(rabbits), started_at="t0", ended_at="t1",
        commands=[], python_version="3", pytest_version="9", hypothesis_version="6", git_version="2",
        reviewer_answers_present=False, criteria=list(promises))
    return record, promises, raw


def _selected_entry(hole, outcome: str, with_diff: bool):
    closed = outcome == "CLOSED"
    folder = output.promise_folder_name(hole.position, hole.promise.id)
    keep = with_diff or closed  # a CLOSED entry always has its diff
    no_file = outcome in output.NO_DIFF_PROOFS
    return dataclasses.replace(
        pipeline.unselected_entry(hole), selected=True, state="CLOSED" if closed else "NOT CLOSED",
        failing_proof=None if closed else outcome, reason="" if closed else f"{outcome} did not pass",
        session={**pipeline._NO_SESSION, "ran": True, "launched": True},
        diff_path=f"{folder}/{output.DIFF_NAME}" if keep and not no_file else None,
        diff={"sha256": "0" * 64, "bytes": 3, "files": 1} if keep and not no_file else None)


@given(drawn())
@PROPERTY
def test_property_12_record_contents_of_a_run(case):
    kinds, outside, named_positions, outcomes, with_diff = case
    record, promises, raw = _record(kinds, outside)
    selection = holes.select_holes(record, raw, promises)
    named = [promises[i].id for i in named_positions]
    selected, unselected = holes.partition(selection, named)
    plan = pipeline.HardenPlan(
        repo=Path("repo"), record_path=Path("drill-record.json"), record=record, record_sha256="0" * 64, spec=None,
        spec_folder=Path("spec"), selection=selection, selected=selected, unselected=unselected,
        tests_path="tests", fresh=1, planter_out=Path("po"), out=Path("out"), kiro_cli=("k",))
    by_id = {p.id: i for i, p in enumerate(promises)}
    results = {h.promise.id: pipeline.HoleOutcome(_selected_entry(h, outcomes[by_id[h.promise.id]],
                                                                with_diff[by_id[h.promise.id]]))
               for h in selected}
    entries = pipeline.assemble_promises(plan, results)

    hole_ids = [h.promise.id for h in selection.holes]
    assert [e.promise_id for e in entries] == hole_ids and len(set(hole_ids)) == len(hole_ids)
    expected_holes = [p.id for p, k in zip(promises, kinds) if k == "escaped"]
    assert hole_ids == expected_holes  # no caught, untested, rabbit-less or outside-spec Promise appears
    assert [e.promise_position for e in entries] == sorted(e.promise_position for e in entries)
    chosen = set(named) if named else set(hole_ids)
    assert {e.promise_id for e in entries if e.selected} == chosen
    for e in entries:
        if e.promise_id in chosen:
            assert e is results[e.promise_id].entry
            continue
        assert (e.state, e.reason, e.failing_proof, e.selected) == ("NOT RUN", "not selected", None, False)
        assert e.diff_path is None and e.diff is None and e.files_written == []
        assert e.session["ran"] == "not started" and e.session["launched"] is False
        assert e.isolation.worktrees == [] and e.fresh_rabbits == []
        assert all(e.proofs[n]["result"] == "did not run" and e.proofs[n]["reason"] == "not selected"
                   and e.proofs[n]["runs"] == [] for n in hardenrecord.PROOFS)
    assert all(e.state != "CLOSED" for e in entries if not e.selected)
    if selected:
        with pytest.raises(KeyError):
            pipeline.assemble_promises(plan, {k: v for k, v in list(results.items())[1:]})

    mapping = {"promises": [dataclasses.asdict(e) for e in entries], "stopped": None,
               "headcount": {"result": "passed"}}
    lines = output.apply_lines(mapping, Path("repo"), Path("out"))
    closed = [e for e in entries if e.selected and e.state == "CLOSED"]
    assert len(lines) == (len(closed) + 1 if closed else 0)
    if closed:
        assert lines[0] == output.POSIX_NOTE
        for line, e in zip(lines[1:], closed):
            assert line.startswith("git -C ") and e.diff_path in line.replace("\\", "/")
        for e in entries:
            if e not in closed:
                assert not any(output.promise_folder_name(e.promise_position, e.promise_id) + "/" in
                               line.replace("\\", "/") for line in lines)

    diffs = {e.promise_id: b"diff\n" for e in entries if e.diff_path is not None}
    with tempfile.TemporaryDirectory(prefix="rr-p12-") as tmp:
        folder = Path(tmp) / "out"
        written = output.write_out_folder(folder, mapping, diffs)
        found = sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file())
        expected = sorted([output.RECORD_NAME, *(e.diff_path for e in entries if e.diff_path is not None)])
        assert found == expected and written[-1] == folder / output.RECORD_NAME
        for e in entries:  # an Unselected_Hole never gets a folder
            if not e.selected:
                assert not (folder / output.promise_folder_name(e.promise_position, e.promise_id)).exists()


def test_a_diff_for_an_unselected_hole_is_refused_and_nothing_is_written(tmp_path):
    record, promises, raw = _record(["escaped", "escaped"], 0)
    selection = holes.select_holes(record, raw, promises)
    entry = pipeline.unselected_entry(selection.holes[1])
    mapping = {"promises": [dataclasses.asdict(entry)], "stopped": None, "headcount": {"result": "passed"}}
    with pytest.raises(ValueError):
        output.write_out_folder(tmp_path / "out", mapping, {entry.promise_id: b"diff\n"})
    assert not (tmp_path / "out").exists()


def test_an_empty_selection_selects_every_hole_and_leaves_no_unselected_hole():
    record, promises, raw = _record(["escaped", "caught", "escaped"], 1)
    selection = holes.select_holes(record, raw, promises)
    selected, unselected = holes.partition(selection, [])
    assert [h.promise.id for h in selected] == ["AC-1", "AC-3"] and unselected == ()


# ---------------------------------------------------------------------------------------------
# Task 5.7: a run through the command line with one of two Holes selected
# ---------------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def unselected_run(tmp_path_factory):
    if world.planter_capabilities_missing():
        pytest.skip("planter capabilities not merged")
    tmp = tmp_path_factory.mktemp("unselected")
    w = tc.make_world(tmp, contained=True)
    patches = {**w.patches,
               "fresh-caught": tc._patch(w.repo, "app.py", "return x * 2", "return x * 4"),
               "fresh-through": tc._patch(w.repo, "app.py", "return x * 3", "return x * 3 - 0")}
    prefix = standins.write_standin(tmp / "stand in")
    boundary = tp.PipelineBoundary("enforced")
    breeder = tp.fake_breeder(patches, "one-caught")
    stdout, stderr = io.StringIO(), io.StringIO()
    with pytest.MonkeyPatch.context() as mp:
        kept = [e for e in os.environ.get("PATH", "").split(os.pathsep)
                if not (e and any((Path(e) / n).exists() for n in ("kiro-cli", "kiro-cli.exe", "kiro-cli.cmd")))]
        mp.setenv("PATH", os.pathsep.join(kept))
        assert shutil.which("kiro-cli") is None
        tp._files_env(mp, {tp.NEW: tp.NEW_TEST})
        mp.setattr(cli.isolation, "OsBoundary", lambda **kwargs: boundary)
        mp.setattr(cli.planterbridge, "PlanterBreeder", lambda plan: breeder)
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = cli.run_harden(["--repo", str(w.repo), "--spec", tc.SPEC, "--record", str(w.record),
                                   "--out", str(w.out), "--promise", "AC-1", "--confirm-credits",
                                   "--kiro-cli", *prefix])
    loaded = hardenrecord.load_file(w.out / output.RECORD_NAME) if (w.out / output.RECORD_NAME).exists() else None
    try:
        yield SimpleNamespace(world=w, code=code, out=stdout.getvalue(), err=stderr.getvalue(), loaded=loaded,
                              breeder=breeder, boundary=boundary)
    finally:
        with contextlib.suppress(Exception):
            world.drop_repo(w.repo)


def _entry(run, pid: str):
    return next(p for p in run.loaded.promises if p.promise_id == pid)


def test_the_run_completes_and_the_record_loads(unselected_run):
    run = unselected_run
    assert run.code == 0, (run.out, run.err)
    assert run.loaded is not None and run.loaded.headcount["result"] == "passed" and run.loaded.stopped is None


def test_the_record_holds_both_promises_exactly_once_in_position_order(unselected_run):
    ids = [p.promise_id for p in unselected_run.loaded.promises]
    assert ids == ["AC-1", "AC-3"]  # AC-2 was caught by a gate, so it is no Hole and is not in the record
    assert [p.promise_position for p in unselected_run.loaded.promises] == [1, 3]


def test_the_unselected_hole_is_not_run_with_no_diff_and_no_failing_proof(unselected_run):
    e = _entry(unselected_run, "AC-3")
    assert (e.selected, e.state, e.reason, e.failing_proof) == (False, "NOT RUN", "not selected", None)
    assert e.diff_path is None and e.diff is None and e.files_written == []
    assert all(e.proofs[n]["result"] == "did not run" and e.proofs[n]["reason"] == "not selected"
               for n in hardenrecord.PROOFS)
    first = _entry(unselected_run, "AC-1")
    assert first.state == "CLOSED" and first.selected, (first.reason, first.failing_proof, unselected_run.out,
                                                        unselected_run.err)


def test_the_printed_table_shows_the_unselected_hole(unselected_run):
    lines = unselected_run.out.splitlines()
    assert "AC-3  NOT RUN  not selected" in lines
    assert any(ln.startswith("AC-1  CLOSED (machine-proved, person sign-off pending)") for ln in lines)
    assert "CLOSED: 1  NOT CLOSED: 0  NOT RUN: 1" in lines[-1]


def test_no_apply_line_names_the_unselected_hole(unselected_run):
    apply = [ln for ln in unselected_run.out.splitlines() if ln.startswith("git -C ")]
    assert len(apply) == 1 and "p1-AC-1" in apply[0] and "AC-3" not in apply[0]
    assert not (unselected_run.world.out / "p3-AC-3").exists()
    assert sorted(p.name for p in unselected_run.world.out.iterdir()) == ["harden-record.json", "p1-AC-1"]


def test_no_worktree_or_session_was_created_for_the_unselected_hole(unselected_run):
    run = unselected_run
    e = _entry(run, "AC-3")
    assert e.session["ran"] == "not started" and e.session["launched"] is False and e.isolation.worktrees == []
    assert run.loaded.sessions_started["hardener"] == 1
    assert [req.promise.id for req in run.breeder.calls] == ["AC-1"]
    paths = {w.path for p in run.loaded.promises for w in p.isolation.worktrees}
    assert paths and all(w.path in paths for w in _entry(run, "AC-1").isolation.worktrees)
    assert not any("AC-3" in str(path) for path in paths)
    assert world.git(run.world.repo, "worktree", "list", "--porcelain").stdout.count("worktree ") == 1


def test_the_loader_rejects_closed_with_selected_false(unselected_run):
    data = hardenrecord.to_dict(unselected_run.loaded)
    data["promises"][1]["state"] = "CLOSED"
    with pytest.raises(hardenrecord.RecordError, match="unselected promise must be NOT RUN"):
        hardenrecord.validate(data)


def test_the_loader_rejects_not_run_with_selected_true(unselected_run):
    data = hardenrecord.to_dict(unselected_run.loaded)
    data["promises"][1]["selected"] = True
    with pytest.raises(hardenrecord.RecordError, match="selected promise cannot be NOT RUN"):
        hardenrecord.validate(data)


def test_the_loader_rejects_an_unselected_hole_with_a_diff_or_another_reason(unselected_run):
    data = hardenrecord.to_dict(unselected_run.loaded)
    data["promises"][1]["reason"] = "something else"
    with pytest.raises(hardenrecord.RecordError, match="not selected"):
        hardenrecord.validate(data)
    data = hardenrecord.to_dict(unselected_run.loaded)
    data["promises"][1]["diff_path"] = "p3-AC-3/proposed-tests.diff"
    data["promises"][1]["diff"] = {"sha256": "0" * 64, "bytes": 1, "files": 1}
    with pytest.raises(hardenrecord.RecordError):
        hardenrecord.validate(data)


def test_the_record_file_and_the_repo_are_unchanged_by_the_run(unselected_run):
    run = unselected_run
    status = world.git(run.world.repo, "status", "--porcelain", "--untracked-files=all").stdout
    assert [ln for ln in status.splitlines() if ".kiro/red-rabbit" not in ln] == []
    assert run.world.record.is_file()
