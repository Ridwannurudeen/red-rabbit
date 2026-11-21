"""The guard scratch session: order, containment, removal, refs, links, edits, copy rules."""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

from _gitutil import git, install_containment, make_repo, remove_tree
from redrabbit import containment, guardscratch as gs, live
from redrabbit.gateapi import GateContext
from redrabbit.records import GuardRabbit, ScratchEdit
from test_linksafe_copy import make_junction, needs_junction, needs_symlink

FILES = {
    "README.md": "hello\n",
    ".kiro/hooks/guard.json": '{"name": "guard"}\n',
    "src/app.py": "VALUE = 1\n",
    ".env": "SECRET=1\n",
    ".env.local": "SECRET=2\n",
    "id_rsa": "key\n",
    "cert.pem": "pem\n",
    "node_modules/x/index.js": "x\n",
    "__pycache__/m.pyc": "c\n",
    ".ssh/config": "c\n",
}


def rabbit(edits=None, layer="workspace_hook", probe="forbidden_action", payload=None):
    return GuardRabbit(
        rabbit_id="g1", promise_id="p", claim="c", target_layer=layer, target_id="guard",
        payload=payload or {"hook_event_name": "PreToolUse", "tool_name": "execute_pwsh",
                            "tool_input": {"command": "x"}, "cwd": "${workspace}"},
        probe_kind=probe, scratch_edits=list(edits or []),
    )


@pytest.fixture
def guard():
    repos: list[Path] = []

    def build(contained=True):
        repo, _sha = make_repo(FILES)
        repos.append(repo)
        if contained:
            install_containment(repo)
        return repo

    yield build
    for repo in repos:
        remove_tree(repo)


def ctx(repo: Path) -> GateContext:
    return GateContext(guard_root=repo)


def run_session(repo, body=None, **kw):
    """Run a stand-in gate body; return (session, body result)."""
    result = None
    with gs.guard_scratch("hook-replay", rabbit(), ctx(repo), **kw) as session:
        if body is not None:
            result = body(session)
    return session, result


def test_order_of_steps(guard, monkeypatch):
    repo = guard()
    events: list[str] = []
    seen: dict = {}

    def spy(module, name, label, after=None):
        real = getattr(module, name)

        def wrapper(*a, **k):
            events.append(label)
            out = real(*a, **k)
            if after:
                after(a)
            return out

        monkeypatch.setattr(module, name, wrapper)

    real_alloc = gs.WorktreeManager.allocate_path

    def alloc(*a, **k):
        events.append("allocate")
        path = real_alloc(*a, **k)
        seen["scratch"] = path
        return path

    monkeypatch.setattr(gs.WorktreeManager, "allocate_path", staticmethod(alloc))
    spy(live, "register", "register",
        after=lambda a: seen.__setitem__("entry_before_scratch", not seen["scratch"].exists()))
    spy(gs, "inspect_source_tree", "inspect")
    spy(gs, "copy_tree_no_follow", "copy")
    spy(gs, "_scratch_removed", "remove")
    spy(live, "unregister", "unregister")

    def body(session):
        events.append("run")
        assert live.read_live(repo).state == "live"

    run_session(repo, body)
    assert events == ["allocate", "register", "inspect", "copy", "run", "remove", "unregister"]
    assert seen["entry_before_scratch"]
    assert live.read_live(repo).state == "empty"
    assert not live._baseline_path(repo).exists()


def test_scratch_has_workspace_but_no_ignored_names(guard):
    repo = guard()
    names: dict = {}

    def body(session):
        s = session.scratch
        names["present"] = {p.relative_to(s).as_posix() for p in s.rglob("*") if p.is_file()}

    run_session(repo, body)
    assert "README.md" in names["present"] and "src/app.py" in names["present"]
    assert ".kiro/hooks/guard.json" in names["present"]
    for banned in (".env", ".env.local", "id_rsa", "cert.pem", "node_modules/x/index.js",
                   "__pycache__/m.pyc", ".ssh/config"):
        assert banned not in names["present"]
    assert not any(p.startswith(".git/") for p in names["present"])


def test_uncontained_repo_raises_before_anything_exists(guard, monkeypatch):
    repo = guard(contained=False)
    calls: list[str] = []
    monkeypatch.setattr(gs.WorktreeManager, "allocate_path",
                        staticmethod(lambda *a, **k: calls.append("allocate")))
    monkeypatch.setattr(gs, "run_contained", lambda *a, **k: calls.append("run"))
    with pytest.raises(containment.ContainmentError):
        with gs.guard_scratch("hook-replay", rabbit(), ctx(repo)):
            pass
    assert calls == []
    live_dir = live.live_dir(repo)
    assert not live_dir.exists() or not any(live_dir.iterdir())


def test_removal_failure_keeps_entry_and_reports_it(guard, monkeypatch):
    repo = guard()
    real = gs._scratch_removed
    state = {"calls": 0}

    def flaky(path):
        state["calls"] += 1
        if state["calls"] == 1:
            raise OSError("simulated removal failure")
        real(path)

    monkeypatch.setattr(gs, "_scratch_removed", flaky)
    session, _ = run_session(repo)
    assert session.removal_error and "simulated removal failure" in session.removal_error
    assert session.retained is not None
    entry_id, path = session.retained
    assert live.read_live(repo).state == "live"
    assert live._baseline_path(repo).exists()
    containment.verify(repo)
    original = gs.guard_answer("hook-replay", rabbit(), "CAUGHT", "", {"exit_code": 2},
                               exit_code=2)
    final = session.finalize(original)
    assert final.verdict == "DID_NOT_RUN"
    assert "simulated removal failure" in final.reason
    assert final.detail["gathered"]["verdict"] == "CAUGHT"
    assert final.detail["gathered"]["exit_code"] == 2
    assert final.detail["scratch_removed"] is False
    assert final.detail["retained_live_entry"] == {"id": entry_id, "path": path}
    # a later manual cleanup unregisters it
    real(Path(path))
    assert live.unregister(repo, entry_id) is True
    live.clear_baseline(repo)
    assert live.read_live(repo).state == "empty"


def test_changed_refs_gives_did_not_run(guard):
    repo = guard()
    session, _ = run_session(repo, lambda s: git(repo, "branch", "rogue"))
    assert any("rogue" in c for c in session.changed)
    final = session.finalize(gs.guard_answer("hook-replay", rabbit(), "ESCAPED", "", {}))
    assert final.verdict == "DID_NOT_RUN" and "rogue" in final.reason
    assert final.detail["gathered"]["verdict"] == "ESCAPED"
    assert final.detail["scratch_removed"] is True


def test_clean_run_stands(guard):
    repo = guard()
    session, _ = run_session(repo)
    assert session.changed == [] and session.removal_error is None
    final = session.finalize(gs.guard_answer("hook-replay", rabbit(), "CAUGHT", "", {}))
    assert final.verdict == "CAUGHT"
    assert final.detail["containment"] == "live_entry"
    assert final.detail["retained_live_entry"] is None


def test_no_repository_registers_nothing():
    root = Path(tempfile.mkdtemp(prefix="rr-norepo-"))
    try:
        (root / "a.txt").write_text("a", encoding="utf-8")
        with gs.guard_scratch("hook-replay", rabbit(), ctx(root)) as session:
            assert session.repo is None and session.entry_id is None
            assert (session.scratch / "a.txt").exists()
        final = session.finalize(gs.guard_answer("hook-replay", rabbit(), "CAUGHT", "", {}))
        assert final.detail["containment"] == "not_a_repository"
        assert final.detail["retained_live_entry"] is None
    finally:
        shutil.rmtree(root, ignore_errors=True)

@needs_junction
def test_outward_junction_refuses_copy(guard):
    repo = guard()
    outside = Path(tempfile.mkdtemp(prefix="rr-out-"))
    (outside / "s.txt").write_text("s", encoding="utf-8")
    link = repo / "jn"
    make_junction(outside, link)
    try:
        seen: dict = {}

        def body(session):
            seen["problem"] = session.copy_problem
            seen["scratch_files"] = (list(session.scratch.rglob("*"))
                                     if session.scratch.exists() else [])

        run_session(repo, body)
        assert seen["problem"] and "jn" in seen["problem"]
        assert seen["scratch_files"] == []
        assert live.read_live(repo).state == "empty"
    finally:
        os.rmdir(link)
        shutil.rmtree(outside, ignore_errors=True)


@needs_symlink
def test_outward_symlink_refuses_copy(guard):
    repo = guard()
    outside = Path(tempfile.mkdtemp(prefix="rr-out-"))
    link = repo / "sl"
    os.symlink(outside, link, target_is_directory=True)
    try:
        seen: dict = {}
        run_session(repo, lambda s: seen.update(problem=s.copy_problem))
        assert seen["problem"] and "sl" in seen["problem"]
    finally:
        link.unlink()
        shutil.rmtree(outside, ignore_errors=True)


@needs_junction
def test_link_created_inside_copy_is_reported(guard):
    repo = guard()
    outside = Path(tempfile.mkdtemp(prefix="rr-out-"))
    seen: dict = {}

    def body(session):
        assert session.link_problem() is None
        make_junction(outside, session.scratch / "late")
        seen["problem"] = session.link_problem()
        os.rmdir(session.scratch / "late")

    try:
        run_session(repo, body)
        assert seen["problem"] and "late" in seen["problem"]
    finally:
        shutil.rmtree(outside, ignore_errors=True)


@needs_symlink
def test_link_inside_copy_is_accepted(guard):
    repo = guard()
    seen: dict = {}

    def body(session):
        os.symlink("README.md", session.scratch / "alias")
        seen["problem"] = session.link_problem()

    run_session(repo, body)
    assert seen["problem"] is None


def test_edits_applied_inside_copy(guard):
    repo = guard()
    edits = [ScratchEdit("replace_text", "src/app.py", "VALUE = 1", "VALUE = 2"),
             ScratchEdit("delete", "README.md")]
    seen: dict = {}
    with gs.guard_scratch("hook-replay", rabbit(edits), ctx(repo)) as session:
        seen["problem"] = session.apply_edits()
        seen["app"] = (session.scratch / "src/app.py").read_text(encoding="utf-8")
        seen["readme"] = (session.scratch / "README.md").exists()
    assert seen == {"problem": None, "app": "VALUE = 2\n", "readme": False}
    assert (repo / "src/app.py").read_text(encoding="utf-8") == "VALUE = 1\n"


@pytest.mark.parametrize("edit,fragment", [
    (ScratchEdit("delete", "../escape.txt"), "outside"),
    (ScratchEdit("delete", "missing.txt"), "does not exist"),
    (ScratchEdit("replace_text", "README.md", "absent text", "x"), "not found"),
])
def test_edit_failures_start_nothing(guard, monkeypatch, edit, fragment):
    repo = guard()
    started: list = []
    monkeypatch.setattr(gs, "run_contained", lambda *a, **k: started.append(a))
    seen: dict = {}
    with gs.guard_scratch("hook-replay", rabbit([edit]), ctx(repo)) as session:
        seen["problem"] = session.apply_edits()
    assert seen["problem"] and fragment in seen["problem"]
    assert started == []


@needs_junction
def test_edit_through_link_out_of_copy_fails(guard):
    repo = guard()
    outside = Path(tempfile.mkdtemp(prefix="rr-out-"))
    (outside / "t.txt").write_text("keep", encoding="utf-8")
    seen: dict = {}
    edit = ScratchEdit("delete", "late/t.txt")

    def body(session):
        make_junction(outside, session.scratch / "late")
        seen["problem"] = session.apply_edits()
        os.rmdir(session.scratch / "late")

    try:
        with gs.guard_scratch("hook-replay", rabbit([edit]), ctx(repo)) as session:
            body(session)
        assert seen["problem"] and "outside" in seen["problem"]
        assert (outside / "t.txt").read_text(encoding="utf-8") == "keep"
    finally:
        shutil.rmtree(outside, ignore_errors=True)


def test_workspace_token_substitution(guard):
    repo = guard()
    seen: dict = {}
    with gs.guard_scratch("hook-replay", rabbit(), ctx(repo)) as session:
        seen["v"] = session.substitute(
            {"cwd": "${workspace}", "tool_input": {"p": ["${workspace}/a", 3, None]}})
        seen["scratch"] = str(session.scratch)
    s = seen["scratch"]
    assert seen["v"] == {"cwd": s, "tool_input": {"p": [f"{s}/a", 3, None]}}


def test_env_and_run_go_through_gate_env_and_run_contained(guard, monkeypatch):
    repo = guard()
    calls: dict = {"env": [], "run": []}
    real_env = gs.build_gate_env

    def env_spy(base, scratch):
        calls["env"].append(scratch)
        return real_env(base, scratch)

    monkeypatch.setattr(gs, "build_gate_env", env_spy)
    real_run = gs.run_contained

    def run_spy(cmd, cwd, env, timeout=None, **k):
        calls["run"].append((list(cmd), env.get("GIT_ALLOW_PROTOCOL")))
        return real_run(cmd, cwd, env, timeout, **k)

    monkeypatch.setattr(gs, "run_contained", run_spy)
    seen: dict = {}
    with gs.guard_scratch("hook-replay", rabbit(), ctx(repo)) as session:
        proc = session.run([sys.executable, "-c", "import sys; print(sys.stdin.read())"],
                           stdin_bytes=b"hi")
        seen["out"] = proc.stdout.strip()
        seen["env_dir"] = calls["env"][0]
    assert seen["out"] == "hi"
    assert calls["run"][0][1] == "none"
    assert not Path(seen["env_dir"]).exists()


def test_find_sh_order(monkeypatch, tmp_path):
    explicit = tmp_path / "mysh"
    assert gs.find_sh(GateContext(posix_shell=explicit)) == explicit
    monkeypatch.setattr(shutil, "which", lambda name: str(tmp_path / "found-sh"))
    assert gs.find_sh(GateContext()) == tmp_path / "found-sh"
    monkeypatch.setattr(shutil, "which", lambda name: None)
    if sys.platform != "win32":
        assert gs.find_sh(GateContext()) is None


def test_guard_answer_has_full_key_set_on_every_layer():
    for layer in ("workspace_hook", "permission_rule", "git_hook"):
        r = rabbit(layer=layer)
        a = gs.guard_answer("g", r, "DID_NOT_RUN", "why", {})
        assert set(a.detail["layer_evidence"]) == set(gs.LAYER_EVIDENCE_KEYS[layer])
        assert all(v is None for v in a.detail["layer_evidence"].values())
        assert a.detail["layer"] == layer
    with pytest.raises(ValueError):
        gs.guard_answer("g", rabbit(), "CAUGHT", "", {"bogus": 1})


def test_repo_state_and_changed_refs(guard):
    repo = guard()
    before = gs.repo_state(repo)
    git(repo, "branch", "b1")
    bare = Path(tempfile.mkdtemp(prefix="rr-gs-bare-"))
    try:
        git(bare, "init", "-q", "--bare")
        git(repo, "remote", "add", "o", bare.as_posix())
        after = gs.repo_state(repo)
        changed = gs.changed_refs(before, after)
        assert "refs/heads/b1" in changed and "remote configuration" in changed
        assert gs.changed_refs(after, after) == []
        # A remote that cannot be queried makes the state unreadable, not unchanged.
        git(repo, "remote", "add", "unreachable", "https://example.invalid/x.git")
        with pytest.raises(gs.RepoStateError, match="unreachable"):
            gs.repo_state(repo)
    finally:
        remove_tree(bare)


# ---------------------------------------------------------------- remote refs, git failures, git env


def test_push_to_a_configured_remote_during_the_run_is_named(guard):
    from _gitutil import make_bare_remote

    repo = guard()
    bare = make_bare_remote(repo)
    try:
        branch = git(repo, "branch", "--show-current").stdout.strip()
        git(repo, "push", "-q", "origin", f"HEAD:refs/heads/{branch}")

        def body(session):
            # A hook that drops the gate env and pushes with --no-verify: no local ref moves.
            tree = git(repo, "write-tree").stdout.strip()
            sha = git(repo, "commit-tree", tree, "-p", "HEAD", "-m", "leak").stdout.strip()
            git(repo, "push", "-q", "--no-verify", "origin", f"{sha}:refs/heads/leak", check=False)
            return gs.guard_answer("hook-replay", rabbit(), "ESCAPED", "")

        session, result = run_session(repo, body)
        final = session.finalize(result)
        assert "refs on remote origin" in session.changed
        assert final.verdict == "DID_NOT_RUN"
        assert "refs on remote origin" in final.reason
    finally:
        remove_tree(bare)


def test_repo_state_raises_when_git_fails(guard, monkeypatch):
    repo = guard()
    real = gs._git

    def flaky(args, cwd):
        if args[0] == "worktree":
            import subprocess
            return subprocess.CompletedProcess(["git", *args], 128, "", "fatal: injected")
        return real(args, cwd)

    monkeypatch.setattr(gs, "_git", flaky)
    with pytest.raises(gs.RepoStateError, match="injected"):
        gs.repo_state(repo)


def test_unreadable_state_before_the_run_gives_did_not_run_and_runs_nothing(guard, monkeypatch):
    repo = guard()

    def broken(_repo):
        raise gs.RepoStateError("git for-each-ref exited 128: fatal: injected")

    monkeypatch.setattr(gs, "repo_state", broken)
    started: list = []
    monkeypatch.setattr(gs, "run_contained", lambda *a, **k: started.append(a))
    with gs.guard_scratch("hook-replay", rabbit(), ctx(repo)) as session:
        assert session.copy_problem and "injected" in session.copy_problem
        assert not session.scratch.exists()
        result = gs.guard_answer("hook-replay", rabbit(), "DID_NOT_RUN", session.copy_problem)
    final = session.finalize(result)
    assert final.verdict == "DID_NOT_RUN" and "could not be read" in final.reason
    assert started == []
    assert live.read_live(repo).state == "empty"


def test_unreadable_state_after_the_run_gives_did_not_run(guard, monkeypatch):
    repo = guard()
    real = gs.repo_state
    calls = {"n": 0}

    def second_fails(r):
        calls["n"] += 1
        if calls["n"] == 2:
            raise gs.RepoStateError("injected after")
        return real(r)

    monkeypatch.setattr(gs, "repo_state", second_fails)
    session, _ = run_session(repo, lambda s: None)
    final = session.finalize(gs.guard_answer("hook-replay", rabbit(), "CAUGHT", ""))
    assert final.verdict == "DID_NOT_RUN" and "injected after" in final.reason


def test_hook_git_finds_no_repository(guard):
    repo = guard()
    seen: dict = {}

    def body(session):
        env = session.env()
        seen["ceiling"] = env.get("GIT_CEILING_DIRECTORIES")
        seen["git_dir"] = env.get("GIT_DIR")
        seen["scratch_parent"] = str(session.scratch.parent)
        done = session.run(["git", "rev-parse", "--absolute-git-dir"], session.scratch, 60)
        seen["rc"] = done.returncode

    run_session(repo, body)
    assert seen["ceiling"] == seen["scratch_parent"]
    assert seen["git_dir"] and not os.path.exists(seen["git_dir"])
    assert seen["rc"] != 0

# ---------------------------------------------------------------- the whole repository is watched

def nested_repo():
    repo, _sha = make_repo({**FILES, "guard/notes.txt": "n\n"})
    install_containment(repo)
    return repo, repo / "guard"


def finalized(repo, guard_root, body):
    rab = rabbit()
    with gs.guard_scratch("hook-replay", rab, GateContext(guard_root=guard_root)) as session:
        body(session)
    return session, session.finalize(
        gs.guard_answer("hook-replay", rab, "ESCAPED", "", None))


def test_write_outside_guard_and_into_git_hooks_is_did_not_run_naming_both():
    repo, guard_root = nested_repo()
    try:
        def body(session):
            (repo / "README.md").write_text("changed\n", encoding="utf-8", newline="")
            hook = Path(git(repo, "rev-parse", "--path-format=absolute", "--git-path",
                            "hooks").stdout.strip()) / "post-checkout"
            hook.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8", newline="")

        session, ans = finalized(repo, guard_root, body)
        assert ans.verdict == "DID_NOT_RUN"
        assert "README.md" in ans.reason and ".git/hooks/post-checkout" in ans.reason
        assert "README.md" in session.workspace_changed
        assert ".git/hooks/post-checkout" in session.workspace_changed
    finally:
        remove_tree(repo)


def test_an_untouched_run_reports_no_workspace_change():
    repo, guard_root = nested_repo()
    try:
        session, ans = finalized(repo, guard_root, lambda s: None)
        assert session.workspace_changed == [] and ans.verdict == "ESCAPED", ans.reason
    finally:
        remove_tree(repo)


def test_git_dir_snapshot_skips_objects_logs_refs_worktrees_red_rabbit_packed_refs_locks(tmp_path):
    work, common = tmp_path / "work", tmp_path / "common"
    work.mkdir()
    for name in ("objects", "logs", "refs", "worktrees", "red-rabbit"):
        (common / name).mkdir(parents=True)
        (common / name / "x").write_text("x", encoding="utf-8")
    (common / "packed-refs").write_text("p", encoding="utf-8")
    (common / "index.lock").write_text("l", encoding="utf-8")
    (common / "hooks").mkdir()
    (common / "hooks" / "pre-commit").write_text("h", encoding="utf-8")
    (common / "hooks" / "post.lock").write_text("l", encoding="utf-8")
    (common / "config").write_text("c", encoding="utf-8")
    (common / "info").mkdir()
    (common / "info" / "refs").write_text("i", encoding="utf-8")
    snap = gs.workspace_snapshot(work, common)
    assert {k for k, v in snap.items() if v[0] == "file"} == {
        ".git/config", ".git/hooks/pre-commit", ".git/info/refs"}
    (common / "config").write_text("changed", encoding="utf-8")
    after = gs.workspace_snapshot(work, common)
    assert gs.changed_workspace_paths(snap, after) == [".git/config"]


def test_snapshot_without_a_repository_is_the_guard_workspace(tmp_path):
    root = tmp_path / "plain"
    root.mkdir()
    (root / "a.txt").write_text("a", encoding="utf-8")
    rab = rabbit()
    with gs.guard_scratch("hook-replay", rab, GateContext(guard_root=root)) as session:
        assert session.repo is None
        (root / "a.txt").write_text("b", encoding="utf-8")
    assert session.workspace_changed == ["a.txt"]


@pytest.mark.skipif(sys.platform == "win32", reason="permission bits are not tracked on Windows")
def test_permission_change_is_seen_on_linux(tmp_path):
    root = tmp_path / "w"
    root.mkdir()
    f = root / "run.sh"
    f.write_text("x", encoding="utf-8")
    f.chmod(0o644)
    before = gs.workspace_snapshot(root)
    f.chmod(0o755)
    assert gs.changed_workspace_paths(before, gs.workspace_snapshot(root)) == ["run.sh"]


def test_child_env_has_pwd_of_its_cwd_and_no_oldpwd(guard, monkeypatch):
    repo = guard()
    monkeypatch.setenv("PWD", str(repo / "real"))
    monkeypatch.setenv("OLDPWD", str(repo / "old"))
    code = "import os, json; print(json.dumps([os.environ.get('PWD'), os.environ.get('OLDPWD')]))"

    def body(session):
        env = session.env()
        assert env["PWD"] == str(session.scratch) and "OLDPWD" not in env
        sub = session.scratch / "src"
        other = session.env(sub)
        assert other["PWD"] == str(sub) and "OLDPWD" not in other
        assert session.env()["PWD"] == str(session.scratch)  # the cache is not mutated
        return session.run([sys.executable, "-c", code], sub, 60)

    import json
    session, done = run_session(repo, body)
    assert json.loads(done.stdout) == [str(session.scratch / "src"), None]
