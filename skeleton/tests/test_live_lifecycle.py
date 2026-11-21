"""Live-list lifecycle of drill worktrees: entries stay until removal is confirmed."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from _gitutil import install_containment, make_repo, remove_tree
from redrabbit import containment, live
from redrabbit.drill import DrillLedger, RetainedEntry, run_gate_with_baseline
from redrabbit.records import Rabbit
from redrabbit.worktree import WorktreeManager

GREEN_FILES = {
    "mod.py": "VALUE = 1\n",
    "test_mod.py": "import mod\n\n\ndef test_value():\n    assert mod.VALUE == 1\n",
}
PATCH_CAUGHT = "--- a/mod.py\n+++ b/mod.py\n@@ -1 +1 @@\n-VALUE = 1\n+VALUE = 2\n"
PATCH_ESCAPED = "--- a/mod.py\n+++ b/mod.py\n@@ -1 +1 @@\n-VALUE = 1\n+VALUE = 1  # same\n"


def rabbit(rabbit_id: str) -> Rabbit:
    return Rabbit(
        rabbit_id=rabbit_id,
        promise_id="1",
        patch="",
        patch_id="0" * 40,
        claim="c",
        situation="s",
        status="planted",
    )


@pytest.fixture
def make():
    repos: list[Path] = []

    def build():
        repo, sha = make_repo(GREEN_FILES)
        repos.append(repo)
        install_containment(repo)
        return repo, sha

    yield build
    for repo in repos:
        remove_tree(repo)


def live_state(repo: Path) -> str:
    return live.read_live(repo).state


def baseline_present(repo: Path) -> bool:
    return live._baseline_path(repo).exists()


def fail_nth_removal(monkeypatch, nth: int):
    """Make the nth WorktreeManager.remove call raise; the others run for real."""
    real = WorktreeManager.remove
    state = {"calls": 0, "failed_path": None}

    def remove(self, path, repo=None):
        state["calls"] += 1
        if state["calls"] == nth:
            state["failed_path"] = Path(path)
            raise OSError("simulated removal failure")
        return real(self, path, repo) if repo is not None else real(self, path)

    monkeypatch.setattr(WorktreeManager, "remove", remove)
    return state


def test_failed_removal_retains_entry_and_keeps_drill_going(make, monkeypatch):
    repo, sha = make()
    state = fail_nth_removal(monkeypatch, 2)  # call 1 = baseline, call 2 = r1
    ledger = DrillLedger()
    rabbits = [(rabbit("r1"), PATCH_CAUGHT), (rabbit("r2"), PATCH_ESCAPED)]

    answers = run_gate_with_baseline(repo, sha, "examples", 0, rabbits, ledger)

    stuck = state["failed_path"]
    assert answers["r1"].verdict == "DID_NOT_RUN"
    assert answers["r1"].detail["gathered"]["verdict"] == "CAUGHT"
    kept_id = answers["r1"].detail["retained_live_entry"]["id"]
    assert kept_id.startswith("r1-examples-0-")
    assert answers["r1"].detail["retained_live_entry"] == {"id": kept_id, "path": str(stuck)}
    assert answers["r2"].verdict == "ESCAPED"
    assert ledger.retained_entries == [RetainedEntry(kept_id, str(stuck))]
    assert live_state(repo) != "empty"
    assert live.read_live(repo).items == [f"{kept_id}.live"]
    assert baseline_present(repo)
    containment.verify(repo)

    # Later manual removal and unregister clears it.
    WorktreeManager().remove(stuck, repo)
    assert not stuck.exists()
    assert live.unregister(repo, kept_id) is True
    assert live_state(repo) == "empty"
    live.clear_baseline(repo)
    assert not baseline_present(repo)


def test_path_that_survives_removal_is_retained(make, monkeypatch):
    repo, sha = make()
    real = WorktreeManager.remove
    seen: list[Path] = []

    def remove(self, path, repo_arg=None):
        seen.append(Path(path))
        real(self, path, repo_arg) if repo_arg is not None else real(self, path)
        if len(seen) == 2:
            Path(path).mkdir()  # reappears: removal returned but path is present

    monkeypatch.setattr(WorktreeManager, "remove", remove)
    ledger = DrillLedger()
    answers = run_gate_with_baseline(
        repo, sha, "examples", 0, [(rabbit("r1"), PATCH_CAUGHT)], ledger
    )
    assert answers["r1"].verdict == "DID_NOT_RUN"
    kept_id = answers["r1"].detail["retained_live_entry"]["id"]
    assert kept_id.startswith("r1-examples-0-")
    assert (live.live_dir(repo) / f"{kept_id}.live").exists()
    assert baseline_present(repo)
    remove_tree(seen[1])


def test_confirmed_removals_leave_list_empty_and_baseline_cleared(make):
    repo, sha = make()
    ledger = DrillLedger()
    rabbits = [(rabbit("r1"), PATCH_CAUGHT), (rabbit("r2"), PATCH_ESCAPED)]
    answers = run_gate_with_baseline(repo, sha, "examples", 0, rabbits, ledger)
    assert answers["r1"].verdict == "CAUGHT"
    assert ledger.retained_entries == []
    assert live_state(repo) == "empty"
    assert not baseline_present(repo)
    assert all(not Path(p).exists() for p in ledger.worktree_paths)


def test_registered_before_path_exists_and_never_unregistered_while_path_exists(
    make, monkeypatch
):
    repo, sha = make()
    events: list[tuple[str, str, bool]] = []
    paths: dict[str, str] = {}
    real_register, real_unregister = live.register, live.unregister

    def register(repo_arg, rabbit_id, worktree):
        paths[rabbit_id] = str(worktree)
        events.append(("register", rabbit_id, os.path.lexists(worktree)))
        return real_register(repo_arg, rabbit_id, worktree)

    def unregister(repo_arg, rabbit_id):
        events.append(("unregister", rabbit_id, os.path.lexists(paths[rabbit_id])))
        return real_unregister(repo_arg, rabbit_id)

    monkeypatch.setattr(live, "register", register)
    monkeypatch.setattr(live, "unregister", unregister)
    run_gate_with_baseline(
        repo, sha, "examples", 0, [(rabbit("r1"), PATCH_CAUGHT)], DrillLedger()
    )
    registers = [e for e in events if e[0] == "register"]
    unregisters = [e for e in events if e[0] == "unregister"]
    assert len(registers) == 2 and len(unregisters) == 2
    assert all(existed is False for _, _, existed in registers)
    assert all(existed is False for _, _, existed in unregisters)


@settings(max_examples=10, deadline=None)
@given(fail_index=st.integers(min_value=0, max_value=1))
def test_only_the_failing_worktree_is_retained(fail_index):
    repo, sha = make_repo(GREEN_FILES)
    install_containment(repo)
    real = WorktreeManager.remove
    calls = {"n": 0, "path": None}

    def remove(self, path, repo_arg=None):
        calls["n"] += 1
        if calls["n"] == fail_index + 2:
            calls["path"] = Path(path)
            raise OSError("boom")
        return real(self, path, repo_arg)

    WorktreeManager.remove = remove
    try:
        ledger = DrillLedger()
        rabbits = [(rabbit("r1"), PATCH_CAUGHT), (rabbit("r2"), PATCH_ESCAPED)]
        answers = run_gate_with_baseline(repo, sha, "examples", 0, rabbits, ledger)
    finally:
        WorktreeManager.remove = real
    try:
        ids = ["r1", "r2"]
        stuck_rabbit = ids[fail_index]
        assert len(ledger.retained_entries) == 1
        stuck_id = ledger.retained_entries[0].id
        assert stuck_id.startswith(f"{stuck_rabbit}-examples-0-")
        assert answers[stuck_rabbit].verdict == "DID_NOT_RUN"
        assert (live.live_dir(repo) / f"{stuck_id}.live").exists()
        assert baseline_present(repo)
        WorktreeManager().remove(calls["path"], repo)
        live.unregister(repo, stuck_id)
        assert live_state(repo) == "empty"
    finally:
        remove_tree(repo)


def test_retained_entry_on_seed_0_does_not_stop_seed_1(make, monkeypatch):
    """Req 18.11: a kept entry must not crash the next seed with LiveListError."""
    repo, sha = make()
    state = fail_nth_removal(monkeypatch, 2)  # call 1 = seed-0 baseline, call 2 = r1 on seed 0
    ledger = DrillLedger()
    rabbits = [(rabbit("r1"), PATCH_CAUGHT)]

    seed0 = run_gate_with_baseline(repo, sha, "examples", 0, rabbits, ledger)
    assert seed0["r1"].verdict == "DID_NOT_RUN"
    assert len(ledger.retained_entries) == 1

    seed1 = run_gate_with_baseline(repo, sha, "examples", 1, rabbits, ledger)
    assert seed1["r1"].verdict == "CAUGHT"
    assert seed1["r1"].detail["seed"] == 1
    assert len(ledger.retained_entries) == 1  # only the seed-0 worktree is kept
    kept = ledger.retained_entries[0]
    assert live.read_live(repo).items == [f"{kept.id}.live"]

    WorktreeManager().remove(state["failed_path"], repo)
    live.unregister(repo, kept.id)
    live.clear_baseline(repo)


def test_retained_answer_keeps_its_seed_and_pytest_fields(make, monkeypatch):
    repo, sha = make()
    state = fail_nth_removal(monkeypatch, 2)
    ledger = DrillLedger()
    answers = run_gate_with_baseline(repo, sha, "examples", 7, [(rabbit("r1"), PATCH_CAUGHT)], ledger)
    detail = answers["r1"].detail
    assert answers["r1"].verdict == "DID_NOT_RUN"
    assert answers["r1"].seed == 7
    assert detail["seed"] == 7 and detail["arm"] == "examples"
    assert detail["tests_selected"] == detail["gathered"]["detail"]["tests_selected"] >= 1
    for key in ("tests_executed", "failing_test_ids", "warnings"):
        assert key in detail
    assert detail["retained_live_entry"]["id"] == ledger.retained_entries[0].id

    WorktreeManager().remove(state["failed_path"], repo)
    live.unregister(repo, ledger.retained_entries[0].id)
    live.clear_baseline(repo)
