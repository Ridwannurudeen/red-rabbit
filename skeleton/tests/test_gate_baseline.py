"""Tests for drill.run_gate_with_baseline using real temporary git repositories."""

from __future__ import annotations

from pathlib import Path

import pytest

from _gitutil import git, install_containment, make_repo, remove_tree
from redrabbit.drill import DrillLedger, run_gate_with_baseline
from redrabbit.gate import SeededPytestGate
from redrabbit.records import Rabbit

GREEN_FILES = {
    "mod.py": "VALUE = 1\n",
    "test_mod.py": "import mod\n\n\ndef test_value():\n    assert mod.VALUE == 1\n",
}
RED_FILES = {
    **GREEN_FILES,
    "test_red.py": "def test_red():\n    assert False\n",
}
PATCH_CAUGHT = "--- a/mod.py\n+++ b/mod.py\n@@ -1 +1 @@\n-VALUE = 1\n+VALUE = 2\n"
PATCH_BROKEN = "--- a/missing.py\n+++ b/missing.py\n@@ -1 +1 @@\n-x\n+y\n"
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

    def build(files: dict[str, str]):
        repo, sha = make_repo(files)
        repos.append(repo)
        install_containment(repo)
        return repo, sha

    yield build
    for repo in repos:
        remove_tree(repo)


@pytest.fixture
def gate_calls(monkeypatch):
    """Record every SeededPytestGate.run call while still running it for real."""
    calls: list[tuple[Path, str, int]] = []
    real = SeededPytestGate.run

    def spy(self, worktree, arm, seed, timeout=None):
        calls.append((Path(worktree), arm, seed))
        return real(self, worktree, arm, seed, timeout)

    monkeypatch.setattr(SeededPytestGate, "run", spy)
    return calls


def test_red_baseline_skips_every_mutant(make, gate_calls):
    repo, sha = make(RED_FILES)
    ledger = DrillLedger()
    rabbits = [(rabbit("r1"), PATCH_CAUGHT), (rabbit("r2"), PATCH_ESCAPED)]
    answers = run_gate_with_baseline(repo, sha, "examples", 0, rabbits, ledger)
    assert set(answers) == {"r1", "r2"}
    assert all(a.verdict == "DID_NOT_RUN" for a in answers.values())
    assert ledger.planted_count == 0
    assert ledger.planted_ids == set()
    assert ledger.skipped_ids == {"r1", "r2"}
    assert len(gate_calls) == 1  # the baseline only
    assert len(ledger.worktree_paths) == 1


def test_green_baseline_runs_mutants(make):
    repo, sha = make(GREEN_FILES)
    ledger = DrillLedger()
    rabbits = [(rabbit("r1"), PATCH_CAUGHT), (rabbit("r2"), PATCH_ESCAPED)]
    answers = run_gate_with_baseline(repo, sha, "examples", 0, rabbits, ledger)
    assert answers["r1"].verdict == "CAUGHT"
    assert answers["r2"].verdict == "ESCAPED"
    assert ledger.planted_count == 2
    assert len(ledger.worktree_paths) == 3  # baseline + two mutants


def test_baseline_runs_once_per_arm_and_seed(make, gate_calls):
    repo, sha = make(GREEN_FILES)
    ledger = DrillLedger()
    rabbits = [(rabbit("r1"), PATCH_CAUGHT)]
    run_gate_with_baseline(repo, sha, "examples", 0, rabbits, ledger)
    assert len(gate_calls) == 2  # baseline + mutant
    run_gate_with_baseline(repo, sha, "examples", 0, rabbits, ledger)
    assert len(gate_calls) == 3  # mutant only: baseline came from the cache
    run_gate_with_baseline(repo, sha, "examples", 1, rabbits, ledger)
    assert len(gate_calls) == 5  # a new seed needs a new baseline


def test_baseline_answer_stored_under_arm_seed_key(make):
    repo, sha = make(GREEN_FILES)
    ledger = DrillLedger()
    answers = run_gate_with_baseline(
        repo, sha, "full", 3, [(rabbit("r1"), PATCH_CAUGHT)], ledger
    )
    assert list(ledger.baseline_answers) == [("full", 3)]
    baseline = ledger.baseline_answers[("full", 3)]
    assert baseline.exit_code == 0
    assert baseline.verdict == "ESCAPED"
    assert baseline is not answers["r1"]
    assert "r1" not in ledger.baseline_answers
    assert all(isinstance(k, tuple) and len(k) == 2 for k in ledger.baseline_answers)


def test_worktrees_are_removed_after_success(make):
    repo, sha = make(GREEN_FILES)
    ledger = DrillLedger()
    run_gate_with_baseline(repo, sha, "examples", 0, [(rabbit("r1"), PATCH_CAUGHT)], ledger)
    assert ledger.worktree_paths
    assert not any(Path(p).exists() for p in ledger.worktree_paths)


def test_baseline_worktree_is_removed_when_gate_raises(make, monkeypatch):
    repo, sha = make(GREEN_FILES)
    ledger = DrillLedger()

    def boom(self, worktree, arm, seed, timeout=None):
        assert Path(worktree).exists()
        raise RuntimeError("gate exploded")

    monkeypatch.setattr(SeededPytestGate, "run", boom)
    # A crashed baseline is an answer, not a crash: run_gate_with_baseline survives it
    # the way safe_run survives a mutant gate crash (finding 5). The worktree is still
    # removed, the crashed baseline is recorded under the (arm, seed) key, and a
    # DID_NOT_RUN baseline is not green, so no mutant worktree is made.
    answers = run_gate_with_baseline(repo, sha, "examples", 0, [(rabbit("r1"), PATCH_CAUGHT)], ledger)
    assert answers["r1"].verdict == "DID_NOT_RUN"
    assert len(ledger.worktree_paths) == 1
    assert not Path(ledger.worktree_paths[0]).exists()
    assert list(ledger.baseline_answers) == [("examples", 0)]
    assert "gate exploded" in ledger.baseline_answers[("examples", 0)].reason
    assert ledger.planted_count == 0


def test_mutant_worktree_is_removed_when_gate_raises(make, monkeypatch):
    repo, sha = make(GREEN_FILES)
    ledger = DrillLedger()
    real = SeededPytestGate.run
    state = {"calls": 0}

    def flaky(self, worktree, arm, seed, timeout=None):
        state["calls"] += 1
        if state["calls"] == 2:
            raise RuntimeError("mutant run exploded")
        return real(self, worktree, arm, seed, timeout)

    monkeypatch.setattr(SeededPytestGate, "run", flaky)
    answers = run_gate_with_baseline(
        repo, sha, "examples", 0, [(rabbit("r1"), PATCH_CAUGHT)], ledger
    )
    # safe_run turns the crash into DID_NOT_RUN; the worktree is still removed.
    assert answers["r1"].verdict == "DID_NOT_RUN"
    assert "mutant run exploded" in answers["r1"].reason
    assert len(ledger.worktree_paths) == 2
    assert not any(Path(p).exists() for p in ledger.worktree_paths)
    assert git(repo, "worktree", "list", "--porcelain").stdout.count("worktree ") == 1


def test_planted_count_is_distinct_rabbits_not_worktrees(make):
    repo, sha = make(GREEN_FILES)
    ledger = DrillLedger()
    rabbits = [(rabbit("r1"), PATCH_CAUGHT), (rabbit("r2"), PATCH_ESCAPED)]
    for arm in ("examples", "full"):
        run_gate_with_baseline(repo, sha, arm, 0, rabbits, ledger)
    assert ledger.planted_ids == {"r1", "r2"}
    assert ledger.planted_count == 2
    assert len(ledger.worktree_paths) == 2 * 3  # baseline + two mutants per arm


def test_patch_that_does_not_apply_is_recorded_and_not_planted(make):
    repo, sha = make(GREEN_FILES)
    ledger = DrillLedger()
    rabbits = [(rabbit("good"), PATCH_CAUGHT), (rabbit("bad"), PATCH_BROKEN)]
    answers = run_gate_with_baseline(repo, sha, "examples", 0, rabbits, ledger)
    assert answers["good"].verdict == "CAUGHT"
    assert answers["bad"].verdict == "DID_NOT_RUN"
    assert ledger.planted_ids == {"good"}
    assert ledger.planted_count == 1
    assert set(ledger.plant_errors) == {"bad"}
    assert "git apply failed" in ledger.plant_errors["bad"]
    assert not any(Path(p).exists() for p in ledger.worktree_paths)
    assert git(repo, "worktree", "list", "--porcelain").stdout.count("worktree ") == 1


def test_non_patch_worktree_errors_are_not_swallowed(make, monkeypatch):
    from redrabbit.worktree import WorktreeError, WorktreeManager

    repo, sha = make(GREEN_FILES)
    real_create = WorktreeManager.create

    calls: list[int] = []

    def failing(self, repo_arg, commit, path=None, entry=None):
        calls.append(1)
        if len(calls) > 1:  # the first call is the baseline worktree
            raise WorktreeError("worktree add failed")
        return real_create(self, repo_arg, commit, path, entry)

    monkeypatch.setattr(WorktreeManager, "create", failing)
    with pytest.raises(WorktreeError, match="worktree add failed"):
        run_gate_with_baseline(
            repo, sha, "examples", 0, [(rabbit("r1"), PATCH_CAUGHT)], DrillLedger()
        )

def test_uninstalled_repo_raises_before_any_worktree_is_allocated_or_created(monkeypatch):
    from redrabbit.containment import ContainmentError
    from redrabbit.worktree import WorktreeManager

    repo, sha = make_repo(GREEN_FILES)  # containment is NOT installed
    touched: list[str] = []
    real_allocate, real_create = WorktreeManager.allocate_path, WorktreeManager.create

    def allocate(self, *args, **kwargs):
        touched.append("allocate_path")
        return real_allocate(self, *args, **kwargs)

    def create(self, *args, **kwargs):
        touched.append("create")
        return real_create(self, *args, **kwargs)

    monkeypatch.setattr(WorktreeManager, "allocate_path", allocate)
    monkeypatch.setattr(WorktreeManager, "create", create)
    ledger = DrillLedger()
    try:
        with pytest.raises(ContainmentError):
            run_gate_with_baseline(repo, sha, "examples", 0, [(rabbit("r1"), PATCH_CAUGHT)], ledger)
        assert touched == []
        assert ledger.worktree_paths == []
        assert git(repo, "worktree", "list", "--porcelain").stdout.count("worktree ") == 1
    finally:
        remove_tree(repo)