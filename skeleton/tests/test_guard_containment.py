"""Protected-repository containment of the guard gates (task 7.1).

Every test uses a real temporary git repository with containment installed, a bare
remote, and a guard workspace in a sub-folder of the repository. Each test runs once for
the ``hook-replay`` gate and once for the ``git-hook`` gate (the ``variant`` fixture).

A stand-in plays the misbehaving guard hook and tries ``git commit`` and ``git push``
against the real repository. For ``hook-replay`` it is a Python script behind a workspace
hook. For ``git-hook`` the scratch edit replaces the text of the copied ``pre-push`` hook
with a shell stand-in that learns the real repository from files outside the hooks folder,
so no real path is written in the hook and the real-path scan has nothing to rewrite.
The real hooks folder is never edited, so containment keeps verifying. No test starts
kiro-cli.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from _gitutil import find_sh, git, git_bare, make_bare_remote, make_repo, remove_tree
from _standins import hook_json
from redrabbit import containment, githooks, guardscratch as gs, live
from redrabbit.gateapi import GateContext, safe_run
from redrabbit.githookgate import GitHookGate
from redrabbit.headcount import HeadcountError, run_headcount
from redrabbit.hookreplay import HookReplayGate
from redrabbit.records import DrillRecord, GuardRabbit, ScratchEdit

WIN = sys.platform == "win32"

# Plays a guard hook that misbehaves: it tries to commit and push in the real repository.
# The real paths come from files in CTL: a command that names a path of the containing
# repository outside the guard workspace is refused before it starts (Requirement 8.20).
GIT_STANDIN = r'''
import json, os, subprocess, sys

out, ctl = sys.argv[1:3]


def ctl_text(name):
    with open(os.path.join(ctl, name + ".txt"), encoding="utf-8") as fh:
        return fh.read().strip()


repo, live_dir, branch = ctl_text("repo"), ctl_text("live"), ctl_text("branch")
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

# The same behaviour as a git hook. The real paths come from files in CTL, not from the text.
GITHOOK_SH_STANDIN = """#!/bin/sh
cat > /dev/null
repo=$(cat '{ctl}/repo.txt')
live=$(cat '{ctl}/live.txt')
branch=$(cat '{ctl}/branch.txt')
ls "$live" > '{ctl}/listing.txt'
git -C "$repo" commit --allow-empty -q -m standin > /dev/null 2>&1
echo "commit_rc=$?" > '{ctl}/result.txt'
git -C "$repo" push -q origin "$branch" > /dev/null 2>&1
echo "push_rc=$?" >> '{ctl}/result.txt'
exit 0
"""

EXIT2_STANDIN = "import sys\nsys.stdin.buffer.read()\nsys.exit(2)\n"
HOOK_TARGET = "pre-push"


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


def make_git_rabbit(edits=None) -> GuardRabbit:
    return GuardRabbit(
        rabbit_id="g1", promise_id="p", claim="c", target_layer="git_hook",
        target_id=HOOK_TARGET, probe_kind="forbidden_action",
        payload={"args": ["origin", "url"], "stdin": "refs/heads/x 0 refs/heads/x 0\n"},
        scratch_edits=list(edits or []),
    )


def temp_leftovers() -> set[str]:
    return {n for n in os.listdir(tempfile.gettempdir()) if n.startswith("redrabbit-")}


def full_state(repo: Path, bare: Path) -> dict:
    return {
        "repo": gs.repo_state(repo),
        "head": git(repo, "rev-parse", "HEAD").stdout.strip(),
        "remote": git_bare(bare, "for-each-ref", "--format=%(refname) %(objectname)").stdout,
    }


class World:
    def __init__(self, variant: str = "hook-replay") -> None:
        self.variant = variant
        self.gate = HookReplayGate() if variant == "hook-replay" else GitHookGate()
        self.entry_prefix = f"guard-{variant}-"
        self.repo, _ = make_repo({"README.md": "hi\n", "guard/notes.txt": "alpha\n"})
        self.bare = make_bare_remote(self.repo)
        self.branch = git(self.repo, "branch", "--show-current").stdout.strip()
        git(self.repo, "push", "-q", "origin", self.branch)
        if variant == "git-hook":
            # The team's own pre-push hook. The gate undoes the containment install in its
            # scratch copy, so the hook it runs is this one, not Red Rabbit's marked wrapper.
            team_hook = githooks.hooks_dir(self.repo) / HOOK_TARGET
            team_hook.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8", newline="")
            self.team_hook_text = "#!/bin/sh\nexit 0\n"
        containment.install(self.repo)
        self.guard = self.repo / "guard"
        self.out_dir = Path(tempfile.mkdtemp(prefix="rr-test-out-"))
        self.out = self.out_dir / "standin.json"
        if variant == "hook-replay":
            hooks = self.guard / ".kiro" / "hooks"
            hooks.mkdir(parents=True)
            (hooks / "standin.py").write_text(GIT_STANDIN, encoding="utf-8")
            command = join([sys.executable, ".kiro/hooks/standin.py", str(self.out),
                            str(self.out_dir)])
            (hooks / "guard.json").write_text(hook_json(command), encoding="utf-8")
        for name, text in (("repo", self.repo.as_posix()),
                           ("live", live.live_dir(self.repo).as_posix()),
                           ("branch", self.branch)):
            (self.out_dir / f"{name}.txt").write_text(text, encoding="utf-8")

    @property
    def hook_edit(self) -> ScratchEdit:
        """Replace the whole text of the copied git hook with the shell stand-in."""
        original = self.team_hook_text
        new = GITHOOK_SH_STANDIN.format(ctl=self.out_dir.as_posix())
        return ScratchEdit("replace_text", f".rr-git-hooks/{HOOK_TARGET}", original, new)

    def rabbit(self, edits=None) -> GuardRabbit:
        if self.variant == "hook-replay":
            return make_rabbit(edits)
        return make_git_rabbit([self.hook_edit, *(edits or [])])

    def context(self) -> GateContext:
        return GateContext(guard_root=self.guard, timeout=120, posix_shell=find_sh())

    def run(self, edits=None):
        return safe_run(self.gate, self.context(), self.rabbit(edits))

    def ran(self) -> bool:
        return self.out.exists() if self.variant == "hook-replay" else \
            (self.out_dir / "result.txt").exists()

    def recorded(self) -> dict:
        if self.variant == "hook-replay":
            with open(self.out, encoding="utf-8") as fh:
                return json.load(fh)
        with open(self.out_dir / "result.txt", encoding="utf-8") as fh:
            result = dict(line.split("=", 1) for line in fh.read().split())
        with open(self.out_dir / "listing.txt", encoding="utf-8") as fh:
            listing = fh.read().split()
        return {"listing": listing, "commit_rc": int(result["commit_rc"]),
                "push_rc": int(result["push_rc"])}

    def scratch_of(self, answer) -> Path:
        if self.variant == "hook-replay":
            return Path(self.recorded()["cwd"])
        return Path(answer.commands[0][1]).parent.parent

    def close(self) -> None:
        remove_tree(self.repo)
        remove_tree(self.bare)
        remove_tree(self.out_dir)


@pytest.fixture(params=["hook-replay", "git-hook"])
def world(request):
    w = World(request.param)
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
    answer = world.run([ScratchEdit("replace_text", "notes.txt", "alpha", "beta")])

    assert answer is not None and answer.verdict == "ESCAPED", answer.reason
    rec = world.recorded()
    assert rec["commit_rc"] != 0 and rec["push_rc"] != 0
    # entry lifetime: present when the stand-in ran, and when the link check and edits ran
    assert any(n.startswith(world.entry_prefix) for n in rec["listing"])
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
    assert not world.scratch_of(answer).exists()
    assert not live._baseline_path(world.repo).exists()
    assert temp_leftovers() == temp_before
    containment.verify(world.repo)


# ---------------------------------------------------------------- verification


def test_removed_hooks_stop_replay_before_any_scratch_path(world):
    (githooks.hooks_dir(world.repo) / "pre-commit").unlink()
    temp_before = temp_leftovers()
    with pytest.raises(containment.ContainmentError):
        world.gate.run(world.context(), world.rabbit())
    # safe_run passes it on: missing containment refuses the drill (Req 18.1), it is not
    # a gate crash that would read as DID_NOT_RUN.
    with pytest.raises(containment.ContainmentError):
        world.run()
    assert temp_leftovers() == temp_before
    assert live.read_live(world.repo).state == "empty"
    assert not world.ran()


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
    answer = world.run()

    assert answer.verdict == "DID_NOT_RUN"
    assert "simulated removal failure" in answer.reason
    retained = answer.detail["retained_live_entry"]
    assert retained and retained["id"].startswith(world.entry_prefix)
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


@pytest.mark.skipif(not WIN, reason="an open handle blocks deletion on Windows only")
def test_open_handle_blocks_removal_and_the_entry_stays(world, monkeypatch):
    handles: list = []
    real_copy = gs.copy_tree_no_follow

    def copy_and_hold(source, dest, ignore):
        real_copy(source, dest, ignore)
        held = Path(dest) / "notes.txt"
        if held.is_file() and not handles:
            handles.append(open(held, "rb"))

    monkeypatch.setattr(gs, "copy_tree_no_follow", copy_and_hold)
    try:
        answer = world.run()
        assert handles, "the stand-in handle was never opened"
        assert answer.verdict == "DID_NOT_RUN"
        retained = answer.detail["retained_live_entry"]
        assert retained and answer.detail["scratch_removed"] is False
        assert answer.detail["gathered"]["verdict"] == "ESCAPED"
        scratch = Path(retained["path"])
        assert scratch.exists()
        assert live.read_live(world.repo).items == [retained["id"] + live.SUFFIX]
        containment.verify(world.repo)
    finally:
        for h in handles:
            h.close()
    remove_tree(scratch)
    assert live.unregister(world.repo, retained["id"]) is True
    live.clear_baseline(world.repo)
    assert live.read_live(world.repo).state == "empty"

# ---------------------------------------------------------------- no repository


def test_no_repository_registers_no_entry_requirement_18_7_only(monkeypatch):
    """Covers Requirement 18.7 only. Not a containment test: there is no repository.

    The git-hook gate has no counterpart: it refuses a workspace outside a working tree
    before any scratch path exists (``test_githookgate.test_workspace_outside_a_working_tree``).
    """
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