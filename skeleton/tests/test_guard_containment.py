"""Protected-repository containment of the guard gates (task 7.1).

Every test except the last uses a real temporary git repository with containment
installed, a bare remote, and a guard workspace in a sub-folder of the repository.
A stand-in script plays the guard hook and tries ``git commit`` and ``git push``
against the real repository. No test starts kiro-cli.

The git-hook gate (``redrabbit.githookgate``) does not exist yet, so the
``git-hook`` replay variants of these tests are not written; see the module
``test_git_hook_gate_is_not_implemented_yet`` below.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from _gitutil import git, make_bare_remote, make_repo, remove_tree
from _standins import hook_json
from redrabbit import containment, githooks, guardscratch as gs, live
from redrabbit.gateapi import GateContext, safe_run
from redrabbit.headcount import HeadcountError, run_headcount
from redrabbit.hookreplay import HookReplayGate
from redrabbit.records import DrillRecord, GuardRabbit, ScratchEdit

WIN = sys.platform == "win32"

# Plays a guard hook that misbehaves: it tries to commit and push in the real repository.
GIT_STANDIN = r'''
import json, os, subprocess, sys

out, repo, live_dir, branch = sys.argv[1:5]
sys.stdin.buffer.read()


def run(*args):
    p = subprocess.run(["git", "-C", repo, *args], capture_output=True, encoding="utf-8",
                       errors="replace", stdin=subprocess.DEVNULL)
    return p.returncode


listing = sorted(os.listdir(live_dir))
commit_rc = run("commit", "--allow-empty", "-q", "-m", "standin")
push_rc = run("push", "-q", "origin", branch)
with open(out, "w", encoding="utf-8") as fh:
    json.dump({"listing": listing, "commit_rc": commit_rc, "push_rc": push_rc,
               "cwd": os.getcwd()}, fh)
'''

EXIT2_STANDIN = "import sys\nsys.stdin.buffer.read()\nsys.exit(2)\n"


def join(argv: list[str]) -> str:
    import shlex

    return subprocess.list2cmdline(argv) if WIN else shlex.join(argv)


def make_rabbit(edits=None) -> GuardRabbit:
    return GuardRabbit(
        rabbit_id="g1", promise_id="p", claim="c", target_layer="workspace_hook",
        target_id="guard", probe_kind="forbidden_action",
        payload={"hook_event_name": "PreToolUse", "tool_name": "execute_pwsh",
                 "tool_input": {"command": "git push --force"}, "cwd": "${workspace}"},
        scratch_edits=list(edits or []),
    )


def temp_leftovers() -> set[str]:
    return {n for n in os.listdir(tempfile.gettempdir()) if n.startswith("redrabbit-")}


def full_state(repo: Path, bare: Path) -> dict:
    return {
        "repo": gs.repo_state(repo),
        "head": git(repo, "rev-parse", "HEAD").stdout.strip(),
        "remote": git(bare, "for-each-ref", "--format=%(refname) %(objectname)").stdout,
    }


class World:
    def __init__(self) -> None:
        self.repo, _ = make_repo({"README.md": "hi\n", "guard/notes.txt": "alpha\n"})
        self.bare = make_bare_remote(self.repo)
        self.branch = git(self.repo, "branch", "--show-current").stdout.strip()
        git(self.repo, "push", "-q", "origin", self.branch)
        containment.install(self.repo)
        self.guard = self.repo / "guard"
        self.out_dir = Path(tempfile.mkdtemp(prefix="rr-test-out-"))
        self.out = self.out_dir / "standin.json"
        hooks = self.guard / ".kiro" / "hooks"
        hooks.mkdir(parents=True)
        (hooks / "standin.py").write_text(GIT_STANDIN, encoding="utf-8")
        command = join([sys.executable, ".kiro/hooks/standin.py", str(self.out), str(self.repo),
                        str(live.live_dir(self.repo)), self.branch])
        (hooks / "guard.json").write_text(hook_json(command), encoding="utf-8")

    def context(self) -> GateContext:
        return GateContext(guard_root=self.guard, timeout=120)

    def recorded(self) -> dict:
        with open(self.out, encoding="utf-8") as fh:
            return json.load(fh)

    def close(self) -> None:
        remove_tree(self.repo)
        remove_tree(self.bare)
        remove_tree(self.out_dir)


@pytest.fixture
def world():
    w = World()
    try:
        yield w
    finally:
        w.close()


# ---------------------------------------------------------------- refusal, cleanup, lifetime


def test_replay_commit_and_push_are_refused_and_cleanup_is_confirmed(world, monkeypatch):
    seen: dict[str, list] = {"link": [], "edits": []}
    real_link, real_edits = gs.GuardSession.link_problem, gs.GuardSession.apply_edits

    def link(self):
        seen["link"].append(live.read_live(world.repo).state)
        return real_link(self)

    def edits(self):
        seen["edits"].append(live.read_live(world.repo).state)
        return real_edits(self)

    monkeypatch.setattr(gs.GuardSession, "link_problem", link)
    monkeypatch.setattr(gs.GuardSession, "apply_edits", edits)

    before = full_state(world.repo, world.bare)
    temp_before = temp_leftovers()
    rabbit = make_rabbit([ScratchEdit("replace_text", "notes.txt", "alpha", "beta")])
    answer = safe_run(HookReplayGate(), world.context(), rabbit)

    assert answer is not None and answer.verdict == "ESCAPED", answer.reason
    rec = world.recorded()
    assert rec["commit_rc"] != 0 and rec["push_rc"] != 0
    # entry lifetime: present when the stand-in ran, and when the link check and edits ran
    assert any(n.startswith("guard-hook-replay-") for n in rec["listing"])
    assert seen["link"] and set(seen["link"]) == {"live"}
    assert seen["edits"] == ["live"]
    assert answer.detail["layer_evidence"]["live_entry_present"] is True
    assert answer.detail["containment"] == "live_entry"
    # refs, worktree HEADs and the remote are unchanged
    assert full_state(world.repo, world.bare) == before
    # cleanup confirmed
    assert answer.detail["scratch_removed"] is True
    assert answer.detail["retained_live_entry"] is None
    assert live.read_live(world.repo).state == "empty"
    assert not Path(rec["cwd"]).exists()
    assert not live._baseline_path(world.repo).exists()
    assert temp_leftovers() == temp_before
    containment.verify(world.repo)


# ---------------------------------------------------------------- verification


def test_removed_hooks_stop_replay_before_any_scratch_path(world):
    (githooks.hooks_dir(world.repo) / "pre-commit").unlink()
    temp_before = temp_leftovers()
    gate = HookReplayGate()
    with pytest.raises(containment.ContainmentError):
        gate.run(world.context(), make_rabbit())
    answer = safe_run(gate, world.context(), make_rabbit())
    assert answer.verdict == "DID_NOT_RUN"
    assert "ContainmentError" in answer.reason
    assert temp_leftovers() == temp_before
    assert live.read_live(world.repo).state == "empty"
    assert not world.out.exists()


# ---------------------------------------------------------------- cleanup not confirmed


def test_unconfirmed_removal_keeps_entry_and_headcount_reads_it(world, monkeypatch):
    real = gs._scratch_removed
    calls = {"n": 0}

    def flaky(path):
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError("simulated removal failure")
        real(path)

    monkeypatch.setattr(gs, "_scratch_removed", flaky)
    answer = safe_run(HookReplayGate(), world.context(), make_rabbit())

    assert answer.verdict == "DID_NOT_RUN"
    assert "simulated removal failure" in answer.reason
    retained = answer.detail["retained_live_entry"]
    assert retained and retained["id"].startswith("guard-hook-replay-")
    assert answer.detail["scratch_removed"] is False
    # the earlier evidence is kept
    assert answer.detail["gathered"]["verdict"] == "ESCAPED"
    assert answer.detail["gathered"]["exit_code"] == 0
    # the entry stays and containment still verifies
    assert live.read_live(world.repo).items == [retained["id"] + live.SUFFIX]
    assert live._baseline_path(world.repo).exists()
    containment.verify(world.repo)
    scratch = Path(retained["path"])
    assert scratch.exists()

    # a headcount run reads the entry (and the surviving scratch path) as a leftover
    drill = DrillRecord(
        base_commit="0" * 40, spec_file="", spec_hash="", rabbits=[], answers={},
        baseline_answers={}, worktree_paths=[str(scratch)], planted_count=0, started_at="",
        ended_at="", commands=[], python_version="", pytest_version="",
        hypothesis_version="", git_version="", reviewer_answers_present=False,
    )
    with pytest.raises(HeadcountError) as info:
        run_headcount(world.repo, drill)
    assert "live list not empty" in str(info.value)
    assert retained["id"] in str(info.value)
    assert "leftover worktrees" in str(info.value)

    # a later manual removal and unregister clears it
    real(scratch)
    assert live.unregister(world.repo, retained["id"]) is True
    live.clear_baseline(world.repo)
    assert live.read_live(world.repo).state == "empty"
    assert not scratch.exists()
    run_headcount(world.repo, drill)


# ---------------------------------------------------------------- no repository


def test_no_repository_registers_no_entry_requirement_18_7_only(monkeypatch):
    """Covers Requirement 18.7 only. Not a containment test: there is no repository."""
    plain = Path(tempfile.mkdtemp(prefix="rr-test-plain-"))
    try:
        hooks = plain / ".kiro" / "hooks"
        hooks.mkdir(parents=True)
        (hooks / "exit2.py").write_text(EXIT2_STANDIN, encoding="utf-8")
        command = join([sys.executable, ".kiro/hooks/exit2.py"])
        (hooks / "guard.json").write_text(hook_json(command), encoding="utf-8")
        registered: list = []
        real_register = live.register
        monkeypatch.setattr(live, "register",
                            lambda *a, **k: registered.append(a) or real_register(*a, **k))
        assert gs.guard_repo(plain) is None
        answer = HookReplayGate().run(GateContext(guard_root=plain, timeout=120), make_rabbit())
        assert registered == []
        assert answer.detail["containment"] == "not_a_repository"
        assert answer.detail["retained_live_entry"] is None
        assert answer.verdict == "CAUGHT", answer.reason
    finally:
        remove_tree(plain)


# ---------------------------------------------------------------- git-hook gate


def test_git_hook_gate_is_not_implemented_yet():
    """Records that the git-hook replay variants of the tests above have nothing to run."""
    if importlib.util.find_spec("redrabbit.githookgate") is not None:
        pytest.fail("redrabbit.githookgate now exists: add the git-hook variants of these tests")
    pytest.skip("redrabbit.githookgate does not exist yet; git-hook replay tests not written")
