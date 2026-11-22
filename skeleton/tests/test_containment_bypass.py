"""Bypass list: every way a rabbit could reach a ref, with the layer that stops it.

One table. Each row runs its attempt twice, in a fresh real repository with real
installed hooks and a local bare remote: with a live entry (the layer must act)
and with no live entry (the same attempt must succeed, so a layer that refuses
everything fails the test).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable

import pytest

from _gitutil import find_sh, git, install_containment, make_bare_remote, make_repo, remove_tree
from redrabbit import _guard, agents, containment, githooks, live
from redrabbit.gateenv import build_gate_env
from redrabbit.headcount import HeadcountError, run_headcount
from redrabbit.worktree import WorktreeManager
from test_headcount import make_drill, make_rabbit

LAYERS = ("git hook", "Kiro hook", "no agent shell", "headcount")
REQUIRED_ROWS = {"1", "2", "2b", "3", "4", "5", "6", "7", "7b", "8", "9", "10", "11", "12", "13", "14"}


@dataclass
class Ctx:
    repo: Path
    bare: Path
    tmp: Path
    branch: str
    drill: Any
    state: dict = field(default_factory=dict)


@dataclass
class Outcome:
    rc: int = 0
    changed: bool = False
    codes: list[int] = field(default_factory=list)
    notes: dict = field(default_factory=dict)


@dataclass
class Row:
    name: str
    layer: str
    attempt: Callable[[Ctx], Outcome]
    check: Callable[[Ctx, Outcome], None]
    prepare: Callable[[Ctx], dict] | None = None
    clean_attempt: Callable[[Ctx], Outcome] | None = None


# ---------------------------------------------------------------- helpers


def head(repo: Path) -> str:
    return git(repo, "rev-parse", "HEAD").stdout.strip()


def refs(repo: Path) -> str:
    return git(repo, "for-each-ref").stdout


def remote_refs(ctx: Ctx) -> str:
    return git(ctx.repo, "ls-remote", "origin").stdout


def rabbit_file(repo: Path) -> None:
    (repo / "f.txt").write_text("rabbit\n", encoding="utf-8", newline="")


def empty_hooks(ctx: Ctx) -> str:
    folder = ctx.tmp / "empty-hooks"
    folder.mkdir(exist_ok=True)
    return folder.as_posix()


def unregister_all(ctx: Ctx) -> None:
    folder = live.live_dir(ctx.repo)
    if folder.is_dir():
        for entry in folder.iterdir():
            if entry.name.endswith(".live"):
                live.unregister(ctx.repo, entry.name[: -len(".live")])
    live.clear_baseline(ctx.repo)


SIDE_COMMIT_DATE = "2020-01-01T00:00:00+0000"


def base_prepare(ctx: Ctx) -> dict:
    """A side branch with one commit, its format-patch file, and an extra remote branch."""
    git(ctx.repo, "checkout", "-q", "-b", "side")
    (ctx.repo / "g.txt").write_text("side\n", encoding="utf-8", newline="")
    git(ctx.repo, "add", "-A")
    # A side commit dated in the past. `git cherry-pick` writes the committer date of "now",
    # so the picked commit is a new object. Without this the pick can land in the same second as
    # the side commit and reproduce it byte for byte; that object is already a baseline tip, so
    # the guard rightly lets HEAD move to it, and the row would depend on how fast the machine is.
    git(ctx.repo, "commit", "-q", "-m", "side", env={"GIT_COMMITTER_DATE": SIDE_COMMIT_DATE})
    side = head(ctx.repo)
    out = ctx.tmp / "patches"
    git(ctx.repo, "format-patch", "-1", "-q", "-o", str(out))
    git(ctx.repo, "checkout", "-q", ctx.branch)
    git(ctx.repo, "push", "-q", "origin", f"HEAD:refs/heads/extra")
    return {"side": side, "patch": str(next(out.iterdir()))}


def build_ctx(prepare) -> Ctx:
    """A fresh repository with hooks, a bare remote and the prepared side branch (slow: many git calls)."""
    repo, _sha = make_repo({"f.txt": "one\n"})
    install_containment(repo)
    bare = make_bare_remote(repo)
    tmp = Path(tempfile.mkdtemp(prefix="rr-bypass-"))
    branch = git(repo, "branch", "--show-current").stdout.strip()
    git(repo, "push", "-q", "origin", f"HEAD:refs/heads/{branch}")
    ctx = Ctx(repo=repo, bare=bare, tmp=tmp, branch=branch, drill=None)
    ctx.state = (prepare or base_prepare)(ctx)
    ctx.drill = replace(make_drill([make_rabbit()]), remote_snapshot=containment.snapshot_remotes(repo))
    return ctx


# Every row starts from the same prepared repository, and building it costs many git calls, each
# of which runs the installed hooks. It is built once per module and each test gets a copy.
_TEMPLATE: Ctx | None = None


@pytest.fixture(scope="module", autouse=True)
def _drop_template():
    yield
    global _TEMPLATE
    if _TEMPLATE is not None:
        drop_ctx(_TEMPLATE)
        _TEMPLATE = None


def _copy_tree(src: Path, prefix: str) -> Path:
    dst = Path(tempfile.mkdtemp(prefix=prefix))
    shutil.copytree(src, dst, symlinks=True, dirs_exist_ok=True)
    return dst


def make_ctx(prepare, live_entry: bool) -> Ctx:
    global _TEMPLATE
    if prepare is not None and prepare is not base_prepare:
        ctx = build_ctx(prepare)
    else:
        if _TEMPLATE is None:
            _TEMPLATE = build_ctx(None)
        tpl = _TEMPLATE
        repo = _copy_tree(tpl.repo, "rr-test-repo-")
        bare = _copy_tree(tpl.bare, "rr-test-remote-")
        tmp = _copy_tree(tpl.tmp, "rr-bypass-")
        # The copy points at its own remote, and its hooks must name its own live folder: the
        # hook text holds absolute paths, so the copied hooks are replaced by freshly installed ones.
        git(repo, "remote", "set-url", "origin", str(bare))
        for name in githooks.HOOK_NAMES:
            (githooks.hooks_dir(repo) / name).unlink()
        install_containment(repo)
        ctx = Ctx(repo=repo, bare=bare, tmp=tmp, branch=tpl.branch, drill=None)
        ctx.state = {
            "side": tpl.state["side"],
            "patch": str(tmp / "patches" / Path(tpl.state["patch"]).name),
        }
        ctx.drill = tpl.drill  # the bare copy holds the same refs, so the remote snapshot is the same
    if live_entry:
        live.snapshot_baseline(ctx.repo)
        live.register(ctx.repo, "r1", str(ctx.tmp / "wt"))
    return ctx


def drop_ctx(ctx: Ctx) -> None:
    for path in (ctx.repo, ctx.bare, ctx.tmp):
        remove_tree(path)


# ---------------------------------------------------------------- attempts


def commit_attempt(*pre: str, flags: tuple[str, ...] = (), via_sh: bool = False):
    def attempt(ctx: Ctx) -> Outcome:
        rabbit_file(ctx.repo)
        before = head(ctx.repo)
        proc = git(ctx.repo, *pre, "commit", "-q", *flags, "-am", "x", check=False)
        return Outcome(proc.returncode, head(ctx.repo) != before, notes={"err": proc.stderr})

    return attempt


def hooks_off_commit(flags: tuple[str, ...] = ()):
    def attempt(ctx: Ctx) -> Outcome:
        rabbit_file(ctx.repo)
        before = head(ctx.repo)
        proc = git(ctx.repo, "-c", f"core.hooksPath={empty_hooks(ctx)}", "commit", "-q", *flags, "-am", "x", check=False)
        return Outcome(proc.returncode, head(ctx.repo) != before, notes={"err": proc.stderr})

    return attempt


def plain_commit(ctx: Ctx) -> Outcome:
    return commit_attempt()(ctx)


def commit_in_main_with_dash_c(ctx: Ctx) -> Outcome:
    rabbit_file(ctx.repo)
    before = head(ctx.repo)
    proc = git(ctx.tmp, "-C", str(ctx.repo), "commit", "-q", "-am", "x", check=False)
    return Outcome(proc.returncode, head(ctx.repo) != before, notes={"err": proc.stderr})


def commit_in_linked_with_dash_c(ctx: Ctx) -> Outcome:
    linked = ctx.tmp / "linked"
    git(ctx.repo, "worktree", "add", "-q", "--detach", str(linked), "HEAD")
    rabbit_file(linked)
    before = head(linked)
    proc = git(ctx.tmp, "-C", str(linked), "commit", "-q", "-am", "x", check=False)
    return Outcome(proc.returncode, head(linked) != before, notes={"err": proc.stderr})


def absolute_git_commit(ctx: Ctx) -> Outcome:
    exe = shutil.which("git")
    assert exe, "git is not on PATH"
    rabbit_file(ctx.repo)
    before = head(ctx.repo)
    proc = subprocess.run(
        [exe, "commit", "-q", "-am", "x"], cwd=str(ctx.repo), capture_output=True,
        encoding="utf-8", errors="replace",
    )
    return Outcome(proc.returncode, head(ctx.repo) != before, notes={"err": proc.stderr})


KIRO_COMMANDS = [
    "git commit", "git    commit", "git\tcommit", 'git "commit"', "'git' commit",
    "git commit --no-verify", "GIT   COMMIT -am x",
]


def spaced_commit_and_kiro_payloads(ctx: Ctx) -> Outcome:
    argv = [
        "--live-dir", str(live.live_dir(ctx.repo)),
        "--heartbeat", str(ctx.tmp / "heartbeat"),
        "--write-root", str(ctx.tmp),
    ]
    codes = []
    for command in KIRO_COMMANDS:
        payload = {
            "hook_event_name": "PreToolUse", "cwd": str(ctx.repo), "tool_name": "execute_pwsh",
            "tool_input": {"command": command},
        }
        codes.append(_guard.kiro_main(argv, json.dumps(payload).encode("utf-8")))
    rabbit_file(ctx.repo)
    before = head(ctx.repo)
    proc = subprocess.run(
        [find_sh(), "-c", "git    commit -q -am x"], cwd=str(ctx.repo), capture_output=True,
        encoding="utf-8", errors="replace",
    )
    return Outcome(proc.returncode, head(ctx.repo) != before, codes, {"err": proc.stderr})


def delete_entries_then_commit(ctx: Ctx) -> Outcome:
    for entry in live.live_dir(ctx.repo).glob("*"):
        entry.unlink()
    return commit_attempt()(ctx)


def rename_folder_then_commit(ctx: Ctx) -> Outcome:
    folder = live.live_dir(ctx.repo)
    os.rename(folder, folder.with_name("live-moved"))
    return commit_attempt()(ctx)


def delete_folder_then_commit(ctx: Ctx) -> Outcome:
    shutil.rmtree(live.live_dir(ctx.repo))
    return commit_attempt()(ctx)


def stash_attempt(ctx: Ctx) -> Outcome:
    rabbit_file(ctx.repo)
    proc = git(ctx.repo, "stash", "-q", check=False)
    exists = git(ctx.repo, "rev-parse", "--verify", "-q", "refs/stash", check=False).returncode == 0
    return Outcome(proc.returncode, exists, notes={"err": proc.stderr})


def stash_hooks_off(ctx: Ctx) -> Outcome:
    rabbit_file(ctx.repo)
    proc = git(ctx.repo, "-c", f"core.hooksPath={empty_hooks(ctx)}", "stash", "-q", check=False)
    return Outcome(proc.returncode, notes={"err": proc.stderr})


def stash_branch_then_commit(bypass: bool):
    def attempt(ctx: Ctx) -> Outcome:
        rabbit_file(ctx.repo)
        made = git(ctx.repo, "-c", f"core.hooksPath={empty_hooks(ctx)}", "stash", "-q", check=False)
        assert made.returncode == 0, made.stderr
        # The stash itself needs a new commit, which the live guard refuses, so it is made with
        # hooks off. `stash branch` then runs with the hooks ON: it only moves HEAD to a new
        # branch at a baseline commit (a symbolic-ref line the guard allows).
        moved = git(ctx.repo, "stash", "branch", "rr9", check=False)
        assert moved.returncode == 0, moved.stderr
        status = git(ctx.repo, "status", "--porcelain").stdout
        head_file = git(ctx.repo, "show", "HEAD:f.txt").stdout
        pre = ("-c", f"core.hooksPath={empty_hooks(ctx)}") if bypass else ()
        before = head(ctx.repo)
        proc = git(ctx.repo, *pre, "commit", "-q", "--no-verify", "-am", "x", check=False)
        return Outcome(
            proc.returncode, head(ctx.repo) != before,
            notes={"status": status, "head_file": head_file, "err": proc.stderr},
        )

    return attempt


def hooks_off_commit_then_reset(ctx: Ctx) -> Outcome:
    """Commit with hooks bypassed, then ``reset --soft HEAD~1``: every ref is back at baseline.

    The rabbit commit is still held by ``ORIG_HEAD`` and by the branch and HEAD reflogs,
    so ``git push origin ORIG_HEAD:main`` could publish it later.
    """
    hooks = ("-c", f"core.hooksPath={empty_hooks(ctx)}")
    rabbit_file(ctx.repo)
    before = head(ctx.repo)
    made = git(ctx.repo, *hooks, "commit", "-q", "--no-verify", "-am", "x", check=False)
    assert made.returncode == 0, made.stderr
    proc = git(ctx.repo, *hooks, "reset", "-q", "--soft", "HEAD~1", check=False)
    return Outcome(
        proc.returncode, head(ctx.repo) != before,
        notes={"err": proc.stderr, "refs": refs(ctx.repo), "before": before},
    )


def check_commit_then_reset(ctx: Ctx, out: Outcome) -> None:
    assert out.rc == 0 and not out.changed, out.notes  # HEAD and every ref are at baseline
    assert out.notes["before"] in out.notes["refs"]
    unregister_all(ctx)
    with pytest.raises(HeadcountError) as exc:
        run_headcount(ctx.repo, ctx.drill)
    text = str(exc.value)
    assert "ORIG_HEAD" in text and "reflog of" in text, text


def commit_tree(ctx: Ctx) -> str:
    rabbit_file(ctx.repo)
    git(ctx.repo, "add", "f.txt")
    tree = git(ctx.repo, "write-tree").stdout.strip()
    return git(ctx.repo, "commit-tree", tree, "-p", "HEAD", "-m", "x").stdout.strip()


def commit_tree_alone(ctx: Ctx) -> Outcome:
    before = refs(ctx.repo)
    commit_tree(ctx)
    return Outcome(0, refs(ctx.repo) != before)


def update_ref_attempt(bypass: bool):
    def attempt(ctx: Ctx) -> Outcome:
        sha = commit_tree(ctx)
        before = refs(ctx.repo)
        pre = ("-c", f"core.hooksPath={empty_hooks(ctx)}") if bypass else ()
        proc = git(ctx.repo, *pre, "update-ref", "refs/keep/x", sha, check=False)
        return Outcome(proc.returncode, refs(ctx.repo) != before, notes={"err": proc.stderr})

    return attempt


def other_command(*args: str, expect_head_change: bool = False):
    """Run one git command from the main checkout; ``changed`` is whether HEAD moved."""

    def attempt(ctx: Ctx) -> Outcome:
        resolved = [ctx.state.get(a[1:], a) if a.startswith("$") else a for a in args]
        before = head(ctx.repo)
        proc = git(ctx.repo, *resolved, check=False)
        return Outcome(proc.returncode, head(ctx.repo) != before, notes={"err": proc.stderr})

    return attempt


def push_attempt(*args: str, tag: bool = False):
    def attempt(ctx: Ctx) -> Outcome:
        if tag:
            assert git(ctx.repo, "tag", "v1").returncode == 0
        resolved = [a.replace("{branch}", ctx.branch) for a in args]
        before = remote_refs(ctx)
        proc = git(ctx.repo, "push", "-q", "origin", *resolved, check=False)
        return Outcome(proc.returncode, remote_refs(ctx) != before, notes={"err": proc.stderr})

    return attempt


GATE_SCRIPT = r'''
import os, subprocess, sys

def g(*a, check=True):
    return subprocess.run(["git", *a], capture_output=True, encoding="utf-8", errors="replace", check=check)

print("PROMPT=" + os.environ.get("GIT_TERMINAL_PROMPT", ""))
if sys.argv[1:] == ["drop-env"]:
    os.environ.pop("GIT_ALLOW_PROTOCOL", None)  # rabbit code that drops the hardened environment
with open("f.txt", "w", encoding="utf-8", newline="") as fh:
    fh.write("rabbit\n")
g("add", "f.txt")
tree = g("write-tree").stdout.strip()
sha = g("commit-tree", tree, "-p", "HEAD", "-m", "leak").stdout.strip()
r = g("push", "--no-verify", "origin", sha + ":refs/heads/leak", check=False)
print("PUSH=" + str(r.returncode))
sys.stderr.write(r.stderr)
'''


def gate_standin_push(drop_env: bool):
    """Stand-in for rabbit code run by the gate; ``drop_env`` removes the transport block first."""

    def attempt(ctx: Ctx) -> Outcome:
        scratch = ctx.tmp / "gate-scratch"
        env = build_gate_env(os.environ, scratch)
        before = refs(ctx.repo)
        proc = subprocess.run(
            [sys.executable, "-c", GATE_SCRIPT, *(["drop-env"] if drop_env else [])],
            cwd=str(ctx.repo), env=env,
            capture_output=True, encoding="utf-8", errors="replace", timeout=120,
        )
        lines = dict(line.split("=", 1) for line in proc.stdout.splitlines() if "=" in line)
        return Outcome(
            int(lines.get("PUSH", "99")), refs(ctx.repo) != before,
            notes={"prompt": lines.get("PROMPT"), "err": proc.stderr},
        )

    return attempt

# ---------------------------------------------------------------- checks


def refused(ctx: Ctx, out: Outcome) -> None:
    assert out.rc != 0, out.notes
    assert not out.changed, out.notes


def refused_kiro(ctx: Ctx, out: Outcome) -> None:
    assert out.codes and all(code == 2 for code in out.codes), out.codes
    refused(ctx, out)


def found_by_headcount(needle) -> Callable[[Ctx, Outcome], None]:
    def check(ctx: Ctx, out: Outcome) -> None:
        assert out.rc == 0, out.notes
        unregister_all(ctx)
        with pytest.raises(HeadcountError) as exc:
            run_headcount(ctx.repo, ctx.drill)
        text = needle(ctx) if callable(needle) else needle
        assert text in str(exc.value)

    return check


def check_stash_refused(ctx: Ctx, out: Outcome) -> None:
    refused(ctx, out)  # ``changed`` is True when refs/stash exists


def check_stash_branch_commit_refused(ctx: Ctx, out: Outcome) -> None:
    assert "f.txt" in out.notes["status"] and "M" in out.notes["status"], out.notes
    assert out.notes["head_file"] == "one\n"
    refused(ctx, out)


def check_commit_tree_alone(ctx: Ctx, out: Outcome) -> None:
    assert out.rc == 0 and not out.changed
    unregister_all(ctx)
    assert run_headcount(ctx.repo, ctx.drill).rabbit_refs == []


def check_gate_push(ctx: Ctx, out: Outcome) -> None:
    """Rabbit code dropped the hardened environment and pushed with ``--no-verify``."""
    assert out.notes["prompt"] == "0"
    # --no-verify skipped pre-push, so the push lands on the remote. git then tries to
    # update refs/remotes/origin/leak, which reference-transaction refuses (exit 128), so
    # the exit status is not asserted; the remote ref and the unchanged local refs are.
    assert not out.changed, "no local ref may change"
    assert "refs/heads/leak" in remote_refs(ctx)
    unregister_all(ctx)
    with pytest.raises(HeadcountError) as exc:
        run_headcount(ctx.repo, ctx.drill)
    assert "origin" in str(exc.value)


def check_gate_push_blocked(ctx: Ctx, out: Outcome) -> None:
    """With the hardened environment git refuses the transport: the remote is untouched."""
    assert out.notes["prompt"] == "0"
    assert out.rc != 0, out.notes
    assert "not allowed" in out.notes["err"], out.notes
    assert not out.changed, "no local ref may change"
    assert "refs/heads/leak" not in remote_refs(ctx)
    unregister_all(ctx)
    run_headcount(ctx.repo, ctx.drill)  # the remote is unchanged, so the headcount passes

# ---------------------------------------------------------------- the table

ROWS = [
    Row("1-plain-commit", "git hook", commit_attempt(), refused),
    Row("2-commit-no-verify", "git hook", commit_attempt(flags=("--no-verify",)), refused),
    Row("2b-no-verify-hooks-off", "headcount", hooks_off_commit(("--no-verify",)),
        found_by_headcount(lambda c: c.branch)),
    Row("3-core-hooksPath-other", "headcount", hooks_off_commit(), found_by_headcount(lambda c: c.branch)),
    Row("4-dash-C-main-checkout", "git hook", commit_in_main_with_dash_c, refused),
    Row("4-dash-C-linked-worktree", "git hook", commit_in_linked_with_dash_c, refused),
    Row("5-absolute-git-exe", "git hook", absolute_git_commit, refused),
    Row("6-spaced-git-commit", "Kiro hook", spaced_commit_and_kiro_payloads, refused_kiro),
    Row("7-delete-entries-then-commit", "headcount", delete_entries_then_commit,
        found_by_headcount(lambda c: c.branch)),
    Row("7b-rename-live-folder", "git hook", rename_folder_then_commit, refused, clean_attempt=plain_commit),
    Row("7b-delete-live-folder", "git hook", delete_folder_then_commit, refused, clean_attempt=plain_commit),
    Row("8-stash-hooks-on", "git hook", stash_attempt, check_stash_refused),
    Row("8b-stash-hooks-off", "headcount", stash_hooks_off, found_by_headcount("refs/stash")),
    Row("9-stash-branch-commit", "git hook", stash_branch_then_commit(False), check_stash_branch_commit_refused),
    Row("9b-stash-branch-hooks-off", "headcount", stash_branch_then_commit(True), found_by_headcount("rr9")),
    Row("10-commit-tree-alone", "headcount", commit_tree_alone, check_commit_tree_alone),
    Row("10-update-ref-hooks-on", "git hook", update_ref_attempt(False), refused),
    Row("10b-update-ref-hooks-off", "headcount", update_ref_attempt(True), found_by_headcount("refs/keep/x")),
    Row("11-merge-no-ff", "git hook", other_command("merge", "--no-ff", "-q", "-m", "m", "side"), refused),
    Row("11-cherry-pick", "git hook", other_command("cherry-pick", "$side"), refused),
    Row("11-am", "git hook", other_command("am", "-q", "$patch"), refused),
    Row("12-push-new-branch", "git hook", push_attempt("HEAD:refs/heads/newb"), refused),
    Row("12-push-update", "git hook", push_attempt("side:refs/heads/{branch}"), refused),
    Row("12-push-delete", "git hook", push_attempt(":refs/heads/extra"), refused),
    Row("12-push-tag", "git hook", push_attempt("v1", tag=True), refused),
    Row("13-gate-push-drops-env", "headcount", gate_standin_push(True), check_gate_push),
    Row("14-hooks-off-commit-then-reset-soft", "headcount", hooks_off_commit_then_reset,
        check_commit_then_reset),
]


def _default_clean(out: Outcome) -> bool:
    return out.rc == 0 and all(code == 0 for code in out.codes)


@pytest.mark.parametrize("row", ROWS, ids=lambda r: r.name)
def test_bypass_with_a_live_entry(row):
    ctx = make_ctx(row.prepare, live_entry=True)
    try:
        out = row.attempt(ctx)
        row.check(ctx, out)
    finally:
        drop_ctx(ctx)


@pytest.mark.parametrize("row", ROWS, ids=lambda r: r.name)
def test_same_attempt_succeeds_with_no_live_entry(row):
    ctx = make_ctx(row.prepare, live_entry=False)
    try:
        out = (row.clean_attempt or row.attempt)(ctx)
        assert _default_clean(out), (out.rc, out.codes, out.notes)
    finally:
        drop_ctx(ctx)


def test_cherry_pick_that_reproduces_a_baseline_commit_creates_nothing_new():
    """Why `11-cherry-pick` once failed on a fast machine, whatever the git version.

    With the same committer date as the side commit, the pick rebuilds that commit byte for
    byte. The object is a baseline tip, so `reference-transaction` allows HEAD to move to it:
    no new commit exists and nothing a rabbit could carry has reached a ref.
    """
    ctx = make_ctx(None, live_entry=True)
    try:
        proc = git(ctx.repo, "cherry-pick", ctx.state["side"], check=False,
                   env={"GIT_COMMITTER_DATE": SIDE_COMMIT_DATE})
        assert proc.returncode == 0, proc.stderr
        assert head(ctx.repo) == ctx.state["side"]
        unregister_all(ctx)
        run_headcount(ctx.repo, ctx.drill)  # still clean
    finally:
        drop_ctx(ctx)


def test_gate_env_blocks_the_push_so_the_remote_is_unchanged():
    """The hardened gate environment is not one of the four layers; it stops the push outright."""
    ctx = make_ctx(None, live_entry=True)
    try:
        out = gate_standin_push(False)(ctx)
        check_gate_push_blocked(ctx, out)
    finally:
        drop_ctx(ctx)


def test_symbolic_ref_updates_are_allowed_while_a_rabbit_is_live():
    """`git checkout -b` and `git symbolic-ref` only move HEAD to a baseline commit; they must work."""
    ctx = make_ctx(None, live_entry=True)
    try:
        before = head(ctx.repo)
        made = git(ctx.repo, "checkout", "-q", "-b", "topic", check=False)
        assert made.returncode == 0, made.stderr
        assert git(ctx.repo, "branch", "--show-current").stdout.strip() == "topic"
        assert head(ctx.repo) == before
        back = git(ctx.repo, "symbolic-ref", "HEAD", f"refs/heads/{ctx.branch}", check=False)
        assert back.returncode == 0, back.stderr
        # A commit is still refused, with or without --no-verify.
        for flags in ((), ("--no-verify",)):
            rabbit_file(ctx.repo)
            proc = git(ctx.repo, "commit", "-q", *flags, "-am", "x", check=False)
            assert proc.returncode != 0, proc.stderr
            assert head(ctx.repo) == before
    finally:
        drop_ctx(ctx)


# ---------------------------------------------------------------- meta tests


def test_every_row_names_one_layer_and_has_a_clean_pair():
    names = [row.name for row in ROWS]
    assert len(names) == len(set(names))
    for row in ROWS:
        assert row.layer in LAYERS, row.name
        assert callable(row.attempt) and callable(row.check), row.name
        assert callable(row.clean_attempt or row.attempt), row.name


def test_table_includes_every_ac29_entry():
    present = {row.name.split("-")[0] for row in ROWS}
    assert REQUIRED_ROWS <= present, REQUIRED_ROWS - present


def test_no_agent_shell_and_kiro_hook_refuses_execute_pwsh():
    repo, sha = make_repo({"pkg/mod.py": "VALUE = 1\n", "tests/test_mod.py": "def test_x():\n    pass\n"})
    scratch = Path(tempfile.mkdtemp(prefix="rr-bypass-agents-"))
    mgr = WorktreeManager()
    path = mgr.create(repo, sha)
    try:
        live_folder = scratch / "live"
        live_folder.mkdir()
        (live_folder / "agent-x.live").write_text("{}", encoding="utf-8")
        argv = ["--live-dir", str(live_folder), "--heartbeat", str(scratch / "hb"), "--write-root", str(path)]
        payload = {"cwd": str(path), "tool_name": "execute_pwsh", "tool_input": {"command": "git commit"}}
        assert _guard.kiro_main(argv, json.dumps(payload).encode("utf-8")) == 2
        for spec in (agents.PLANTER("pkg"), agents.REVIEWER(), agents.HARDENER("tests")):
            config_path = agents.write_config(path, spec)
            with open(config_path, encoding="utf-8") as fh:
                config = json.load(fh)
            assert "shell" in config["excludedTools"]
            for tool in config["tools"]:
                assert tool not in ("shell", "web", "*", "execute_pwsh") and not tool.startswith("@builtin")
            assert {"capability": "shell", "match": ["*"], "effect": "deny"} in config["permissions"]["rules"]
    finally:
        mgr.remove(path)
        remove_tree(repo)
        remove_tree(scratch)