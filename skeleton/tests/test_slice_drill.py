"""Slice tasks 5.4 and 5.6: the skipped list and end-to-end drill tests.

Real temporary repositories in the system temp dir; the reviewer is a stand-in script.
No test starts kiro-cli.
"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from _slice_world import World
from redrabbit import drillcmd, live
import importlib
from redrabbit.drill import DrillLedger
from redrabbit.inputs import InputError
from redrabbit.records import drill_record_from_dict
from redrabbit.worktree import WorktreeManager, WorktreeRemoveError

replay_module = importlib.import_module("redrabbit.replay")

IDS = st.lists(st.from_regex(r"[a-z][a-z0-9]{0,5}", fullmatch=True), unique=True, max_size=8)


# Feature: slice, Property 15: The skipped list follows the gates and the ledger
@settings(max_examples=100, deadline=None)
@given(
    ids=IDS,
    skipped=st.sets(st.integers(0, 7)),
    planted=st.sets(st.integers(0, 7)),
    errored=st.sets(st.integers(0, 7)),
    gates=st.sets(st.sampled_from(["examples", "full", "reviewer"])),
)
def test_skipped_list_follows_gates_and_ledger(ids, skipped, planted, errored, gates):
    """**Validates: Requirements 5.4**"""
    pick = lambda s: {ids[i] for i in s if i < len(ids)}  # noqa: E731
    ledger = DrillLedger()
    ledger.skipped_ids = pick(skipped)
    ledger.planted_ids = pick(planted)
    ledger.plant_errors = {i: "x" for i in pick(errored)}
    got = drillcmd.skipped_ids(ids, ledger, sorted(gates))
    if not ({"examples", "full"} & gates):
        assert got == ids
    else:
        expected = [
            i for i in ids
            if i in ledger.skipped_ids and i not in ledger.planted_ids
            and i not in ledger.plant_errors
        ]
        assert got == expected


@pytest.fixture
def world(monkeypatch):
    w = World()
    w.env(monkeypatch)
    yield w
    w.close()


def _run(argv, capsys):
    code = replay_module.main(argv)
    cap = capsys.readouterr()
    return code, cap.out, cap.err


def test_help_lists_commands(capsys):
    with pytest.raises(SystemExit) as info:
        replay_module.main(["--help"])
    assert info.value.code == 0
    out = capsys.readouterr().out
    for name in ("replay", "drill", "render"):
        assert name in out


def test_argument_defaults_and_kiro_cli_parsing():
    import argparse

    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command")
    drillcmd.add_subparsers(sub)
    base = ["drill", "--repo", "r", "--spec", "s", "--rabbits", "b", "--out", "o"]
    args = parser.parse_args(base)
    assert args.gates == ["examples", "full", "reviewer"]
    assert args.seeds == [0]
    assert args.kiro_cli == ["kiro-cli"]
    assert args.reviewer_agent is None
    assert parser.parse_args(base + ["--kiro-cli", "a", "b"]).kiro_cli == ["a", "b"]
    with pytest.raises(SystemExit) as info:
        parser.parse_args(base + ["--kiro-cli"])
    assert info.value.code == 2
    with pytest.raises(InputError, match="--kiro-cli"):
        drillcmd.check_kiro_cli([])
    with pytest.raises(InputError, match="--kiro-cli"):
        drillcmd.check_kiro_cli(["a", ""])
    assert drillcmd.check_kiro_cli(["a", "b"]) == ("a", "b")


def test_full_drill_and_render_match(world, capsys, tmp_path):
    code, out, err = _run(world.argv(), capsys)
    assert code == 0, err
    for name in ("drill-record.json", "promise-map.txt", "promise-map.html"):
        assert (world.out / name).is_file()
    with open(world.out / "drill-record.json", encoding="utf-8") as fh:
        record = drill_record_from_dict(json.load(fh))
    assert [c.id for c in record.criteria] == ["1", "2"]
    assert record.reviewer_settings is not None and record.reviewer_settings.kind == "user"
    assert record.reviewer_answers_present
    assert record.planted_count == 2
    assert "drill complete" in out
    assert world.worktrees() == 1
    assert live.read_live(world.repo).state == "empty"
    assert world.launches()  # the stand-in ran
    again = tmp_path / "again"
    code, _, err = _run(["render", "--record", str(world.out / "drill-record.json"),
                         "--out", str(again)], capsys)
    assert code == 0, err
    for name in ("promise-map.txt", "promise-map.html"):
        assert (again / name).read_bytes() == (world.out / name).read_bytes()


def test_patch_that_does_not_apply(world, capsys):
    (world.rabbits / "rabbit-1.diff").write_bytes(
        (world.rabbits / "rabbit-1.diff").read_bytes().replace(b"VALUE = 1", b"VALUE = 9"))
    code, _, err = _run(world.argv("--gates", "examples", agent=False), capsys)
    assert code == 1
    assert (world.out / "drill-record.json").is_file()
    assert not (world.out / "promise-map.txt").exists()
    assert not (world.out / "promise-map.html").exists()
    assert "error:" in err


def test_missing_containment(monkeypatch, capsys):
    w = World(install=False)
    w.env(monkeypatch)
    try:
        code, _, err = _run(w.argv(agent=False, *()), capsys)
        assert code == 1
        assert "containment install" in err
    finally:
        w.close()


def test_reviewer_only_drill_skips_every_rabbit(world, capsys):
    code, _, err = _run(world.argv("--gates", "reviewer"), capsys)
    assert code == 0, err
    with open(world.out / "drill-record.json", encoding="utf-8") as fh:
        record = drill_record_from_dict(json.load(fh))
    assert record.skipped_rabbit_ids == [r.rabbit_id for r in record.rabbits]


def test_console_print_replaces_unencodable(monkeypatch, capsys):
    raw = io.BytesIO()
    stream = io.TextIOWrapper(raw, encoding="ascii", errors="strict", newline="\n")
    monkeypatch.setattr(sys, "stdout", stream)
    drillcmd._print_console("caf\u00e9 \u2603\n")
    stream.flush()
    assert raw.getvalue() == b"caf? ?\n"


def test_kiro_cli_reaches_gate_context_unchanged(world, monkeypatch, capsys):
    seen = []
    real = drillcmd.run_all_gates

    def spy(*args, **kwargs):
        seen.append(kwargs["context"].kiro_cli)
        return real(*args, **kwargs)

    monkeypatch.setattr(drillcmd, "run_all_gates", spy)
    code, _, err = _run(world.argv("--gates", "reviewer"), capsys)
    assert code == 0, err
    assert seen == [(sys.executable, str(world.standin))]


def test_prefix_with_space_path_end_to_end(world, capsys):
    code, _, err = _run(world.argv("--gates", "examples", "reviewer"), capsys)
    assert code == 0, err
    launches = world.launches()
    assert launches
    for launch in launches:
        assert launch["argv"][0] == "chat"  # argv after the script: the prefix was split
    assert " " in str(world.standin)


def test_forced_removal_failure(world, monkeypatch, capsys):
    real_remove = WorktreeManager.remove
    state = {"stuck": None, "attempted": []}

    def remove(self, path, repo=None):
        state["attempted"].append(str(path))
        if state["stuck"] is None:
            state["stuck"] = str(path)
        if str(path) == state["stuck"]:
            raise WorktreeRemoveError(f"forced failure for {path}")
        return real_remove(self, path, repo)

    # Keep the live-list entry of the stuck worktree: fail inside the gate run too.
    monkeypatch.setattr(WorktreeManager, "remove", remove)
    calls = []
    import redrabbit.headcount as headcount_module

    real_headcount = drillcmd.run_headcount

    def spy_headcount(repo, record):
        calls.append(1)
        return real_headcount(repo, record)

    monkeypatch.setattr(drillcmd, "run_headcount", spy_headcount)
    code, _, err = _run(world.argv("--gates", "examples", agent=False), capsys)
    assert code == 1
    assert calls == [1]
    assert (world.out / "drill-record.json").is_file()
    with open(world.out / "drill-record.json", encoding="utf-8") as fh:
        drill_record_from_dict(json.load(fh))
    assert not (world.out / "promise-map.txt").exists()
    assert not (world.out / "promise-map.html").exists()
    assert "could not remove" in err
    assert state["stuck"] in err or Path(state["stuck"]).name in err
    del headcount_module
    # Undo the wrapper, then clean the stuck worktree so the temp folder can go.
    monkeypatch.undo()
    for p in set(state["attempted"]):
        real_remove(WorktreeManager(), Path(p), world.repo)


def test_live_worktree_is_the_public_name_of_the_private_one():
    from redrabbit import drill

    assert drill.live_worktree is drill._live_worktree
