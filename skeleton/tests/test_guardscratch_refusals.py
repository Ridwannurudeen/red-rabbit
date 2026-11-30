"""A hardened Git refusal must never mean that the guard has no repository."""

from __future__ import annotations

import subprocess

import pytest

from _gitutil import install_containment, make_repo, remove_tree
from redrabbit import _guard, guardscratch as gs, live
from redrabbit.drill import DrillLedger, run_all_gates
from redrabbit.gateapi import GateContext, safe_run
from redrabbit.githookgate import GitHookGate
from redrabbit.hookreplay import HookReplayGate
from test_guardscratch import rabbit


@pytest.fixture
def repo():
    repo, _sha = make_repo({"a.txt": "one\n"})
    try:
        yield repo
    finally:
        remove_tree(repo)


@pytest.fixture
def refused_repo(repo):
    (repo / ".git" / "objects" / "info" / "alternates").write_text(
        "unused\n", encoding="utf-8"
    )
    return repo


@pytest.mark.parametrize("lookup", [gs.guard_repo, gs.git_common_dir])
def test_discovery_raises_with_the_hardened_refusal_reason(refused_repo, lookup):
    with pytest.raises(gs.RepoStateError, match="borrows objects from another repository"):
        lookup(refused_repo)


@pytest.mark.parametrize("lookup", [gs.guard_repo, gs.git_common_dir])
def test_discovery_still_returns_none_outside_a_repository(tmp_path, lookup):
    assert lookup(tmp_path) is None


@pytest.mark.parametrize("lookup", [gs.guard_repo, gs.git_common_dir])
def test_git_exit_128_is_distinct_from_a_hardened_refusal(tmp_path, monkeypatch, lookup):
    monkeypatch.setattr(
        gs, "_git", lambda args, cwd: subprocess.CompletedProcess(
            args, 128, "", "fatal: not a git repository\n"
        )
    )
    assert lookup(tmp_path) is None


def test_refused_repository_is_never_copied_or_run(refused_repo, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("a refused repository reached scratch allocation, copying or execution")

    monkeypatch.setattr(gs.WorktreeManager, "allocate_path", staticmethod(forbidden))
    monkeypatch.setattr(gs, "copy_tree_no_follow", forbidden)
    monkeypatch.setattr(gs, "run_contained", forbidden)
    with pytest.raises(gs.RepoStateError, match="borrows objects from another repository"):
        with gs.guard_scratch("hook-replay", rabbit(), GateContext(guard_root=refused_repo)):
            pytest.fail("a refused repository yielded a scratch session")


@pytest.mark.parametrize("gate,layer", [
    (HookReplayGate(), "workspace_hook"), (GitHookGate(), "git_hook")
])
def test_safe_gate_reports_refused_repository_as_did_not_run(refused_repo, monkeypatch, gate, layer):
    def forbidden(*args, **kwargs):
        pytest.fail("a refused repository reached scratch allocation")

    monkeypatch.setattr(gs.WorktreeManager, "allocate_path", staticmethod(forbidden))
    answer = safe_run(gate, GateContext(guard_root=refused_repo), rabbit(layer=layer))
    assert answer.verdict == "DID_NOT_RUN"
    assert "RepoStateError" in answer.reason
    assert "borrows objects from another repository" in answer.reason
    assert answer.commands == []


def test_repository_snapshot_cannot_omit_a_refused_git_directory(refused_repo):
    with pytest.raises(gs.RepoStateError, match="borrows objects from another repository"):
        gs.repo_files_snapshot(refused_repo)


def test_common_dir_refusal_cleans_up_without_registering_or_copying(repo, tmp_path, monkeypatch):
    install_containment(repo)
    scratch = tmp_path / "scratch"
    removed = []
    real_git = gs._git

    def git(args, cwd):
        if "--git-common-dir" in args:
            return _guard.GitRefused(args, 128, "", "red-rabbit: refused: injected common dir\n")
        return real_git(args, cwd)

    def forbidden(*args, **kwargs):
        pytest.fail("a refused common directory reached registration, copying or execution")

    monkeypatch.setattr(gs, "_git", git)
    monkeypatch.setattr(gs.WorktreeManager, "allocate_path", staticmethod(lambda root: scratch))
    monkeypatch.setattr(gs, "_scratch_removed", lambda path: removed.append(path))
    monkeypatch.setattr(live, "register", forbidden)
    monkeypatch.setattr(gs, "copy_tree_no_follow", forbidden)
    monkeypatch.setattr(gs, "run_contained", forbidden)
    with pytest.raises(gs.RepoStateError, match="injected common dir"):
        with gs.guard_scratch("hook-replay", rabbit(), GateContext(guard_root=repo)):
            pytest.fail("a refused common directory yielded a scratch session")
    assert removed == [scratch]
    assert not scratch.exists()
    assert live.read_live(repo).state == "empty"
    assert not live.baseline_path(repo).exists()


def test_process_gate_preflight_propagates_refusal_before_dispatch(refused_repo, monkeypatch):
    gate = HookReplayGate()
    ledger = DrillLedger()

    def forbidden(*args, **kwargs):
        pytest.fail("a refused guard repository reached gate dispatch")

    monkeypatch.setattr(gate, "run", forbidden)
    with pytest.raises(gs.RepoStateError, match="borrows objects from another repository"):
        run_all_gates(
            None, None, [(rabbit(), "")], [gate], ledger,
            context=GateContext(guard_root=refused_repo),
        )
    assert ledger.worktree_paths == []
    assert ledger.commands == []
