"""Headcount_Record tests of the planter, on real temporary git repositories.

Feature: planter, Property 12: The headcount counts back (the record half).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

import _gitutil
from _gitutil import git, install_containment, make_repo, remove_tree
from redrabbit import containment, drill, guardscratch, headcount, live
from redrabbit.drill import DrillLedger
from redrabbit.headcount import HeadcountError, run_headcount
from redrabbit.planter.headcountrec import build_headcount_record, make_listed_rabbit
from redrabbit.planter.history import HistoryIndex
from redrabbit.records import drill_record_to_dict
from redrabbit.worktree import PatchApplyError

BASE_LINES = [f"v{i} = {i}" for i in range(8)]
HISTORY_VALUE = 9


def _file_text(lines: list[str]) -> str:
    return "\n".join(lines) + "\n"


def edit_diff(lines: list[str], i: int, old: str, new: str) -> str:
    """A one-line diff over ``lines`` with up to three context lines each side."""
    start = max(0, i - 3)
    end = min(len(lines), i + 4)
    body: list[str] = []
    for j in range(start, end):
        if j == i:
            body.append(f"-{old}")
            body.append(f"+{new}")
        else:
            body.append(f" {lines[j]}")
    count = end - start
    return (
        "diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n"
        f"@@ -{start + 1},{count} +{start + 1},{count} @@\n" + "\n".join(body) + "\n"
    )


def make_diff(kind: str, line: int, n: int) -> str:
    """One of: good (applies, new), bad (context does not match), noop, inverted, history."""
    old = BASE_LINES[line]
    if kind == "good":
        return edit_diff(BASE_LINES, line, old, f"v{line} = {100 + n}")
    if kind == "bad":
        return edit_diff(BASE_LINES, line, f"v{line} = nowhere", f"v{line} = {100 + n}")
    if kind == "noop":
        return edit_diff(BASE_LINES, line, old, old)
    if kind == "inverted":
        # Reverse of the history commit: applies nowhere forward, its reverse is in the base tree.
        return edit_diff(BASE_LINES, 0, f"v0 = {HISTORY_VALUE}", BASE_LINES[0])
    if kind == "history":
        return edit_diff(BASE_LINES, 0, BASE_LINES[0], f"v0 = {HISTORY_VALUE}")
    raise AssertionError(kind)


def make_world() -> tuple[Path, str]:
    """A repo with containment installed. Base is the first commit; HEAD holds the history edit."""
    repo, base = make_repo({"a.py": _file_text(BASE_LINES)})
    install_containment(repo)
    changed = list(BASE_LINES)
    changed[0] = f"v0 = {HISTORY_VALUE}"
    (repo / "a.py").write_text(_file_text(changed), encoding="utf-8", newline="")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "history edit")
    return repo, base


def snapshots(repo: Path) -> tuple[dict, str]:
    remote = containment.snapshot_remotes(repo)
    files = guardscratch.snapshot_sha256(guardscratch.repo_files_snapshot(repo, []))
    return remote, files


def try_in_worktrees(
    repo: Path, base: str, ledger: DrillLedger, rid: str, diff: str, tries: int
) -> None:
    """What a proof does: a live worktree, the patch tried, the ledger told."""
    for n in range(tries):
        try:
            with drill.live_worktree(repo, base, f"{rid}-{n}", diff, ledger):
                ledger.planted_ids.add(rid)
        except PatchApplyError as exc:
            ledger.plant_errors[rid] = str(exc)


def record_for(repo, base, snaps, listed, ledger):
    remote, files = snaps
    return build_headcount_record(
        repo=repo,
        base_commit=base,
        spec_file=".kiro/specs/demo",
        spec_hash="0" * 64,
        listed=listed,
        ledger=ledger,
        remote_snapshot=remote,
        repo_files_sha256=files,
        started_at="t0",
        ended_at="t1",
    )


@pytest.fixture
def world():
    repo, base = make_world()
    try:
        yield repo, base
    finally:
        remove_tree(repo)


def test_one_patch_applies_one_does_not_and_the_headcount_passes(world):
    repo, base = world
    snaps = snapshots(repo)
    ledger = DrillLedger()
    good = make_diff("good", 3, 0)
    bad = make_diff("bad", 4, 1)
    listed = [
        make_listed_rabbit(repo, "cand-0", "AC-1", good, "claim", "situation"),
        make_listed_rabbit(repo, "cand-1", "AC-1", bad, "claim", "situation"),
    ]
    try_in_worktrees(repo, base, ledger, "cand-0", good, 1)
    try_in_worktrees(repo, base, ledger, "cand-1", bad, 1)

    record = record_for(repo, base, snaps, listed, ledger)

    assert [r.rabbit_id for r in record.rabbits] == ["cand-0", "cand-1"]
    assert record.planted_count == 1
    assert record.skipped_rabbit_ids == ["cand-1"]
    assert "cand-1" in record.plant_errors
    assert len(record.worktree_paths) == 2
    report = run_headcount(repo, record)
    assert report.planted_count == report.counted_back_count == 1
    assert report.leftover_worktrees == []
    assert live.read_live(repo).state == "empty"


def test_candidate_refused_before_a_worktree_exists_is_not_listed(world):
    repo, base = world
    snaps = snapshots(repo)
    ledger = DrillLedger()
    tried = make_diff("good", 2, 0)
    listed = [make_listed_rabbit(repo, "cand-0", "AC-1", tried, "claim", "situation")]
    try_in_worktrees(repo, base, ledger, "cand-0", tried, 1)
    # cand-1 was refused at the quote check: no worktree, so it is never listed.
    record = record_for(repo, base, snaps, listed, ledger)
    assert "cand-1" not in {r.rabbit_id for r in record.rabbits}
    assert "cand-1" not in record.plant_errors
    assert "cand-1" not in record.skipped_rabbit_ids
    assert len(record.worktree_paths) == 1
    run_headcount(repo, record)


def test_history_refused_candidate_is_not_listed_and_the_headcount_passes(world):
    repo, base = world
    snaps = snapshots(repo)
    ledger = DrillLedger()
    reverted = make_diff("history", 0, 0)
    fine = make_diff("good", 5, 1)

    held = HistoryIndex(repo).find({"cand-0": reverted, "cand-1": fine})
    assert set(held) == {"cand-0"}

    listed = [make_listed_rabbit(repo, "cand-1", "AC-1", fine, "claim", "situation")]
    try_in_worktrees(repo, base, ledger, "cand-1", fine, 1)
    record = record_for(repo, base, snaps, listed, ledger)
    assert "cand-0" not in {r.rabbit_id for r in record.rabbits}
    run_headcount(repo, record)

    # Had the history candidate been listed, the headcount would have refused the run.
    both = [make_listed_rabbit(repo, "cand-0", "AC-1", reverted, "claim", "situation")] + listed
    ledger2 = DrillLedger(planted_ids={"cand-0", "cand-1"})
    with pytest.raises(HeadcountError, match="cand-0"):
        run_headcount(repo, record_for(repo, base, snaps, both, ledger2))


def test_listing_an_id_twice_or_planting_an_unlisted_id_is_refused(world):
    repo, base = world
    r = make_listed_rabbit(repo, "cand-0", "AC-1", make_diff("good", 1, 0), "c", "s")
    with pytest.raises(ValueError):
        record_for(repo, base, ({}, ""), [r, r], DrillLedger())
    with pytest.raises(ValueError):
        record_for(repo, base, ({}, ""), [r], DrillLedger(planted_ids={"ghost"}))


# Feature: planter, Property 12: The headcount counts back
# **Validates: Requirements 3.3, 3.7, 3.8, 3.9, 8.12, 16.7**
_entries = st.lists(
    st.tuples(
        st.sampled_from(["good", "bad", "noop", "inverted", "history"]),
        st.integers(min_value=0, max_value=7),
        st.booleans(),  # control
        st.integers(min_value=1, max_value=2),  # worktrees the patch is tried in
    ),
    min_size=0,
    max_size=5,
)


@settings(max_examples=10, deadline=None)
@given(entries=_entries)
def test_property_12_the_headcount_counts_back(entries):
    repo, base = make_world()
    try:
        snaps = snapshots(repo)
        diffs: dict[str, str] = {}
        tries: dict[str, int] = {}
        for n, (kind, line, is_control, count) in enumerate(entries):
            rid = f"{'ctl' if is_control else 'cand'}-{n}"
            diffs[rid] = make_diff(kind, line, n)
            tries[rid] = count

        # The history check runs before any worktree exists. It must flag exactly
        # what the headcount's own walk would flag if these diffs were listed.
        found = HistoryIndex(repo).find(diffs)
        everything = [
            make_listed_rabbit(repo, rid, "AC-1", text, "claim", "situation")
            for rid, text in diffs.items()
        ]
        ledger_all = DrillLedger(planted_ids=set(diffs))
        record_all = record_for(repo, base, snaps, everything, ledger_all)
        leaked = {rid for _ref, rid in headcount._leaked_refs(repo, record_all)}
        assert set(found) == leaked
        if leaked:
            with pytest.raises(HeadcountError, match="refs reaching a rabbit"):
                run_headcount(repo, record_all)

        # What is flagged is refused before a worktree. The rest is tried.
        ledger = DrillLedger()
        listed = [r for r in everything if r.rabbit_id not in found]
        for r in listed:
            try_in_worktrees(repo, base, ledger, r.rabbit_id, r.patch, tries[r.rabbit_id])
        record = record_for(repo, base, snaps, listed, ledger)

        ids = {r.rabbit_id for r in record.rabbits}
        assert ids == {r.rabbit_id for r in listed}
        assert not (ids & set(found))
        # The counting identity.
        assert record.planted_count == len(record.rabbits) - len(record.skipped_rabbit_ids)
        assert set(record.skipped_rabbit_ids) == {i for i in ids if i not in ledger.planted_ids}
        # Every skipped id is in plant_errors.
        assert set(record.skipped_rabbit_ids) <= set(record.plant_errors)
        # The record is what the codec returns.
        assert json.dumps(drill_record_to_dict(record), sort_keys=True)
        # On a real repository the headcount passes: no worktree left, nothing live.
        report = run_headcount(repo, record)
        assert report.leftover_worktrees == []
        assert report.planted_count == report.counted_back_count
        assert live.read_live(repo).state == "empty"
    finally:
        remove_tree(repo)


# ------------------------------------------------------------------ task 5.3: the end-to-end matrix
#
# One @given test runs the whole ``plant`` pipeline (through ``replay.main``) once per example, on a
# small real repository with scripted stand-ins, and asserts Properties 1, 4, 12 and 16 on the result.
# No test starts kiro-cli.

from _plant_world import USAGE_ANSWERS, failing_witness_files, make_multi_world, run_plant_cli
from redrabbit.planter import plantrecord

WITNESS_MODES = [
    "witness-valid", "witness-one-bad-test", "witness-fails-base", "no-file", "launch-fail", "write-denied",
]
PLANTER_MODES = [
    "edit-narrow-valid", "edit-two-valid", "edit-collateral", "edit-history-revert",
    "edit-own-witness-passes", "claim-bad-quote", "no-file", "launch-fail", "write-denied",
]
VALID_WITNESS = ("witness-valid", "witness-one-bad-test")
SESSION_FAILURES = ("launch-fail", "write-denied")


def _load_record(out: Path):
    return plantrecord.loads((out / "planter-record.json").read_text(encoding="utf-8"))


# Feature: planter, Property 1: Every rabbit in rabbits.json is proved (end to end)
# Feature: planter, Property 4: Every promise is accounted for exactly once (end to end)
# Feature: planter, Property 12: The headcount counts back (end to end)
# Feature: planter, Property 16: A launch failure is never read as a model decision (end to end)
# **Validates: Requirements 4.1, 4.2, 4.4, 4.11, 10.7, 10.12, 11.5, 11.6, 11.7, 11.8, 12.13, 16.1, 16.2, 16.3, 16.4, 16.5, 16.6, 16.7, 16.10, 16.16**
@settings(max_examples=10, deadline=None)
@given(
    n=st.integers(min_value=1, max_value=3),
    per=st.integers(min_value=1, max_value=2),
    use_select=st.booleans(),
    mask=st.lists(st.booleans(), min_size=3, max_size=3),
    wmodes=st.lists(st.sampled_from(WITNESS_MODES), min_size=3, max_size=3),
    pmodes=st.lists(st.sampled_from(PLANTER_MODES), min_size=3, max_size=3),
)
def test_end_to_end_matrix_properties_1_4_12_16(n, per, use_select, mask, wmodes, pmodes):
    ids = [str(k) for k in range(1, n + 1)]
    select = [pid for pid, keep in zip(ids, mask) if keep] if use_select else []
    selected = select or ids
    script = {
        "multi": True, "mode": "witness-valid", "usage": USAGE_ANSWERS,
        "promises": {pid: {"mode": wmodes[k]} for k, pid in enumerate(ids)},
        "planter_promises": {pid: {"mode": pmodes[k]} for k, pid in enumerate(ids)},
    }
    w = make_multi_world(n)
    try:
        code, out = run_plant_cli(w, script, per=per, select=select)
        assert code == 0

        # Property 12 (end to end): the headcount passed, no worktree is left, the live list is empty.
        record = _load_record(out)
        assert record.headcount.result == "passed"
        assert record.headcount.planted_count == record.headcount.counted_back_count
        assert w.worktrees() == 1
        assert w.live_entries() == []

        # Property 4 (end to end): every promise appears exactly once, with a state and a reason.
        assert [p.promise_id for p in record.promises] == ids
        for p in record.promises:
            assert p.state in ("valid rabbits", "NOT TESTED")
            if p.state == "NOT TESTED":
                assert p.reason_code and p.reason and not p.rabbits
            else:
                assert p.reason_code is None and p.rabbits
            if p.promise_id not in selected:
                assert (p.state, p.reason_code) == ("NOT TESTED", "not selected")
        table = plantcli_table(record)
        assert [line.split(":", 1)[0] for line in table.splitlines()] == ids

        # Property 16 (end to end): a launch failure or a platform refusal is never read as a
        # model decision.
        for k, p in enumerate(record.promises):
            if p.promise_id not in selected:
                continue
            # A planter session only runs when the promise kept a valid witness, so the planter
            # mode only counts then.
            failed_session = wmodes[k] in SESSION_FAILURES or (
                wmodes[k] in VALID_WITNESS and pmodes[k] in SESSION_FAILURES
            )
            if wmodes[k] in SESSION_FAILURES:
                assert (p.state, p.reason_code) == ("NOT TESTED", "no witness")
            elif wmodes[k] in VALID_WITNESS and pmodes[k] in SESSION_FAILURES:
                assert (p.state, p.reason_code) == ("NOT TESTED", "did not run")
            if failed_session:
                assert p.reason_code not in ("witness invalid", "no rabbit bred")

        # Property 1 (end to end): rabbits.json names proved rabbits and nothing else.
        manifest = json.loads((out / "rabbits.json").read_text(encoding="utf-8"))["rabbits"]
        listed = [e["diff"][: -len(".diff")] for e in manifest]
        proved = {r.rabbit_id: r for p in record.promises for r in p.rabbits}
        assert sorted(listed) == sorted(proved)
        assert sorted(f.name[: -len(".diff")] for f in out.glob("*.diff")) == sorted(listed)
        refused = {r.rabbit_id for p in record.promises for r in p.rejected}
        assert not refused & set(listed)
        assert not [i for i in listed if i.startswith("ctl-")] and not (out / "controls").exists()
        witness_for = {e["diff"][: -len(".diff")]: f"test_w{e['criterion']}.py" for e in manifest}
        for rid, r in proved.items():
            iso = r.proof.isolation
            assert (r.proof.applies, r.proof.own_witness_fails, r.proof.base_is_green) == ("pass",) * 3
            assert iso.result == ("partial" if iso.uncovered else "pass")
            assert all(o.exit_code == 0 for o in iso.others)
            # The test re-applies the written diff and runs the written witnesses itself.
            failing = failing_witness_files(w, out, f"{rid}.diff")
            assert failing == {witness_for[rid]}, (rid, failing)
    finally:
        w.close()


def plantcli_table(record) -> str:
    from redrabbit.planter import cli as plantcli

    return plantcli.promise_table(record)
