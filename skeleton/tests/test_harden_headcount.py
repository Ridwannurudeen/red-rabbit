"""Property 15 (the merged ledger satisfies the headcount arithmetic) and the Requirement 19.14 rule 4.9 example.

Feature: hardener, Property 15. Validates: Requirements 4.9, 4.10, 13.12.
"""

from __future__ import annotations

import atexit
from types import SimpleNamespace

import pytest
from hypothesis import given, settings, strategies as st

from _gitutil import install_containment, make_repo, remove_tree
from redrabbit.drill import DrillLedger
from redrabbit.hardener import headcountrec
from redrabbit.hardener.fresh import FreshCandidate
from redrabbit.headcount import run_headcount
from redrabbit.records import CodeRabbit

PATCH = "--- a/f.txt\n+++ b/f.txt\n@@ -1 +1 @@\n-one\n+rabbit\n"
_REPO: list = []


def _repo():
    if not _REPO:
        path, sha = make_repo({"f.txt": "one\n"})
        install_containment(path)
        _REPO.append((path, sha))
        atexit.register(remove_tree, path)
    return _REPO[0]


def _world(drill_rabbits=()):
    repo, sha = _repo()
    record = SimpleNamespace(base_commit=sha, spec_file=".kiro/specs/x", spec_hash="0" * 64,
                             rabbits=list(drill_rabbits))
    return SimpleNamespace(repo=repo, plan=SimpleNamespace(
        repo=repo, record=record, spec=SimpleNamespace(criteria=())))


def _drill_rabbit(rid: str) -> CodeRabbit:
    return CodeRabbit(rabbit_id=rid, promise_id="AC-1", patch=PATCH, patch_id="a" * 40, claim="c",
                      situation="s", status="planted")


def _cand(k: int, applied: bool, error: str = "") -> FreshCandidate:
    return FreshCandidate(
        rabbit_id=f"fresh-p1-AC-1-r{k}", planter_rabbit_id=f"p1-AC-1-r{k}", patch=PATCH,
        patch_id=f"{k:040x}", claim="c", situation="s", bug_shape="b", quote="q", accepted=applied,
        reject_stage="" if applied else "apply", applied=applied, apply_error="" if applied else error)


def _build(drill_ids, planted_drill, flags):
    drills = [_drill_rabbit(i) for i in drill_ids]
    hard = DrillLedger(planted_ids=set(planted_drill), worktree_paths=["/tmp/a"])
    tried = [_cand(k, ok, "error: patch failed" if k % 2 else "") for k, ok in enumerate(flags, 1)]
    planter = DrillLedger(worktree_paths=["/tmp/b"], commands=[["git", "x"]])
    ledger = headcountrec.merge_ledgers(hard, planter, tried)
    rec = headcountrec.build_headcount_record(_world(drills), ledger, drills, tried, {}, "", "t0", "t1")
    return rec, drills, tried


@settings(max_examples=10, deadline=None)
@given(n_drill=st.integers(0, 4), data=st.data(), flags=st.lists(st.booleans(), max_size=5))
def test_property_15_the_merged_ledger_satisfies_the_headcount_arithmetic(n_drill, data, flags):
    drill_ids = [f"p1-AC-1-r{i}" for i in range(1, n_drill + 1)]
    planted_drill = data.draw(st.sets(st.sampled_from(drill_ids)) if drill_ids else st.just(set()))
    rec, drills, tried = _build(drill_ids, planted_drill, flags)
    ids = [r.rabbit_id for r in rec.rabbits]
    assert len(set(ids)) == len(ids)
    skipped = set(rec.skipped_rabbit_ids)
    assert rec.planted_count == len(ids) - len(skipped)
    assert skipped <= set(rec.plant_errors)
    for cand in tried:
        assert cand.rabbit_id in ids and cand.rabbit_id.startswith("fresh-")
        assert (cand.rabbit_id in skipped) == (not cand.applied)
    assert not {c.rabbit_id for c in tried} & {d.rabbit_id for d in drills}
    assert set(rec.worktree_paths) == {"/tmp/a", "/tmp/b"}


def test_rule_4_9_planted_and_rejected_fresh_candidates_are_both_counted():
    tried = [_cand(1, True), _cand(2, False, "error: patch failed: f.txt:1")]
    ledger = headcountrec.merge_ledgers(DrillLedger(), None, tried)
    rec = headcountrec.build_headcount_record(_world(), ledger, [], tried, {}, "", "t0", "t1")
    assert [r.rabbit_id for r in rec.rabbits] == ["fresh-p1-AC-1-r1", "fresh-p1-AC-1-r2"]
    assert all(r.rabbit_id.startswith("fresh-") for r in rec.rabbits)
    assert rec.planted_count == 1
    assert rec.skipped_rabbit_ids == ["fresh-p1-AC-1-r2"]
    assert rec.plant_errors == {"fresh-p1-AC-1-r2": "error: patch failed: f.txt:1"}
    repo, _ = _repo()
    report = run_headcount(repo, rec)
    assert report.planted_count == report.counted_back_count == 1


def test_a_fresh_id_equal_to_a_drill_record_id_is_refused():
    clash = _drill_rabbit("fresh-p1-AC-1-r1")
    tried = [_cand(1, True)]
    ledger = headcountrec.merge_ledgers(DrillLedger(), None, tried)
    with pytest.raises(ValueError, match="Drill_Record"):
        headcountrec.build_headcount_record(_world([clash]), ledger, [], tried, {}, "", "t0", "t1")


def test_a_fresh_id_without_the_prefix_or_listed_twice_is_refused():
    bad = _cand(1, True)
    object.__setattr__(bad, "rabbit_id", "p1-AC-1-r1")
    with pytest.raises(ValueError, match="prefix"):
        headcountrec.merge_ledgers(DrillLedger(), None, [bad])
    with pytest.raises(ValueError, match="twice"):
        headcountrec.merge_ledgers(DrillLedger(), None, [_cand(1, True), _cand(1, False)])


def test_merge_ledgers_changes_neither_input_and_never_calls_skipped_ids(monkeypatch):
    from redrabbit import drillcmd

    monkeypatch.setattr(drillcmd, "skipped_ids", lambda *a, **k: pytest.fail("skipped_ids called"))
    hard = DrillLedger(planted_ids={"x"}, worktree_paths=["/tmp/a"])
    planter = DrillLedger(worktree_paths=["/tmp/b"])
    tried = [_cand(1, True)]
    merged = headcountrec.merge_ledgers(hard, planter, tried)
    assert hard.planted_ids == {"x"} and hard.worktree_paths == ["/tmp/a"] and planter.worktree_paths == ["/tmp/b"]
    assert merged.planted_ids == {"x", "fresh-p1-AC-1-r1"}
