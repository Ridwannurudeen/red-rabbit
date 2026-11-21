"""Hypothesis suites C-1 to C-6 for the containment spec (added group by group)."""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings, strategies as st

from _gitutil import git, make_repo, remove_tree
from test_kirohook import Env, run_wrapper
from redrabbit import _guard, githooks, live
from redrabbit.live import LiveListError

_valid_ids = st.from_regex(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", fullmatch=True)
_bad_ids = st.one_of(
    st.from_regex(r"[A-Za-z0-9]{1,5}[/\\*?][A-Za-z0-9]{0,5}", fullmatch=True),
    st.from_regex(r"\.[A-Za-z0-9._-]{0,10}", fullmatch=True),
    st.from_regex(r"[A-Za-z0-9]{1,5} [A-Za-z0-9]{0,5}", fullmatch=True),
    st.just(".."),
    st.just(""),
)


@pytest.fixture(scope="module")
def c6_repo():
    path, _sha = make_repo({"a.txt": "x\n"})
    live.ensure_live_dir(path)
    yield path
    remove_tree(path)


# C-6: the live list API is exclusive and name-exact. The only git call is the
# one that finds the common dir; the list itself is plain files.
@settings(
    max_examples=10,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
@given(a=_valid_ids, b=_valid_ids, bad=_bad_ids)
def test_c6_live_list_exclusive_and_name_exact(c6_repo, a, b, bad):
    folder = live.live_dir(c6_repo)
    # Start clean: only files created by this example, removed by exact name.
    for entry in list(folder.iterdir()):
        entry.unlink()
    entry_a = folder / f"{a}.live"
    if a.lower() == b.lower():
        b = None  # same file on a case-insensitive file system

    live.register(c6_repo, a, "wt-a")
    first = entry_a.read_bytes()
    with pytest.raises(LiveListError):
        live.register(c6_repo, a, "wt-other")
    assert entry_a.read_bytes() == first

    if b is not None:
        live.register(c6_repo, b, "wt-b")
        assert live.unregister(c6_repo, a) is True
        assert not entry_a.exists()
        assert (folder / f"{b}.live").exists()
        assert live.unregister(c6_repo, b) is True
    else:
        assert live.unregister(c6_repo, a) is True

    with pytest.raises(LiveListError):
        live.register(c6_repo, bad, "x")
    with pytest.raises(LiveListError):
        live.unregister(c6_repo, bad)
    assert live.cmd_remove(c6_repo, bad) != 0  # refused before any git call
    assert live.read_live(c6_repo) == ("empty", [])


@pytest.fixture(scope="module")
def c1_repo():
    path, _sha = make_repo({"a.txt": "x\n"})
    githooks.install(path)
    live.snapshot_baseline(path)
    yield path
    remove_tree(path)


_extra_files = st.dictionaries(
    st.sampled_from(["e1.txt", "e2.txt", "sub/e3.txt", "sub/deep/e4.txt"]),
    st.text(alphabet="abc \n", max_size=20),
    max_size=4,
)


# C-1: a live rabbit refuses every commit, whatever else is staged. The rabbit's
# change is a tracked-file edit (a.txt); the extras are generated.
@settings(
    max_examples=10,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
@given(extras=_extra_files, stage_rabbit=st.booleans(), flags=st.sampled_from([[], ["--amend"]]))
def test_c1_live_rabbit_refuses_every_commit(c1_repo, extras, stage_rabbit, flags):
    head = git(c1_repo, "rev-parse", "HEAD").stdout.strip()
    live.register(c1_repo, "r1", "wt")
    try:
        if stage_rabbit:
            (c1_repo / "a.txt").write_text("rabbit change\n", encoding="utf-8")
        for name, text in extras.items():
            target = c1_repo / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
        git(c1_repo, "add", "-A")
        proc = git(c1_repo, "commit", "--allow-empty", "-q", "-m", "x", *flags, check=False)
        assert proc.returncode != 0, proc.stdout + proc.stderr
        assert "r1.live" in proc.stderr
        assert git(c1_repo, "rev-parse", "HEAD").stdout.strip() == head
    finally:
        live.unregister(c1_repo, "r1")
        git(c1_repo, "reset", "-q", "--hard", "HEAD")
        git(c1_repo, "clean", "-fdq")

# ---------------------------------------------------------------- C-2

_C2_SHELL = "cmd" if sys.platform == "win32" else "sh"
_C2_TOOLS = ["read_file", "fs_write", "str_replace", "execute_pwsh", "web_search", "@mcp/x", "", "Read_File"]
_C2_SEGMENTS = st.lists(st.sampled_from(["a", "b", "sub", ".."]), min_size=1, max_size=5)


@pytest.fixture(scope="module")
def c2_env():
    base = Path(tempfile.mkdtemp(prefix="rr-c2-"))
    folder = base / "with space"
    folder.mkdir()
    yield Env(folder)
    remove_tree(base)


def _c2_live(env, state):
    """Set the live folder for ``state``; return the live path to hand the guard."""
    env.clear()
    if state == "live":
        env.make_live("agent-x.live")
    if state == "missing":
        return env.folder / "no-such-live"
    if state == "file":
        target = env.folder / "live-is-a-file"
        target.write_text("x", encoding="utf-8")
        return target
    return env.live


def _c2_inside(segments):
    depth = 0
    for seg in segments:
        if seg == "..":
            if depth == 0:
                return False
            depth -= 1
        else:
            depth += 1
    return True


def _c2_expected(state, tool, segments):
    if state in ("missing", "file"):
        return 2
    if state == "empty":
        return 0
    if tool not in _guard.ALLOWED_TOOLS:
        return 2
    if tool in _guard.WRITE_TOOLS:
        return 0 if _c2_inside(segments) else 2
    return 0


# C-2 (guard level): any bytes give 0 or 2 and the decision table holds.
@settings(max_examples=200, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(data=st.binary(max_size=300), state=st.sampled_from(["empty", "live", "missing", "file"]))
def test_c2_arbitrary_bytes_give_only_0_or_2(c2_env, data, state):
    live_path = _c2_live(c2_env, state)
    assert _guard.kiro_main(c2_env.argv(live=live_path), data) in (0, 2)
    # Valid JSON of arbitrary shape too.
    assert _guard.kiro_main(c2_env.argv(live=live_path), json.dumps(list(data)).encode()) == 2


@settings(max_examples=200, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(
    state=st.sampled_from(["empty", "live", "missing", "file"]),
    tool=st.sampled_from(_C2_TOOLS),
    segments=_C2_SEGMENTS,
    relative=st.booleans(),
    command=st.text(max_size=30),
)
def test_c2_decision_table(c2_env, state, tool, segments, relative, command):
    live_path = _c2_live(c2_env, state)
    rel = os.path.join(*segments)
    target = rel if relative else str(c2_env.root / rel)
    payload = {
        "hook_event_name": "PreToolUse",
        "cwd": str(c2_env.root),
        "tool_name": tool,
        "tool_input": {"path": target, "command": command},
    }
    got = _guard.kiro_main(c2_env.argv(live=live_path), json.dumps(payload).encode("utf-8"))
    assert got == _c2_expected(state, tool, segments), (state, tool, segments, relative)


# C-2 (real wrapper): the same, through the command string, a few examples at a time.
@settings(max_examples=10, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(
    data=st.binary(max_size=200),
    state=st.sampled_from(["empty", "live", "missing", "file"]),
    tool=st.sampled_from(_C2_TOOLS),
    segments=_C2_SEGMENTS,
)
def test_c2_real_wrapper_exits_only_0_or_2(c2_env, data, state, tool, segments):
    live_path = _c2_live(c2_env, state)
    command = c2_env.command(live_dir=live_path)
    assert run_wrapper(command, data, _C2_SHELL) in (0, 2)
    payload = {
        "cwd": str(c2_env.root),
        "tool_name": tool,
        "tool_input": {"path": str(c2_env.root / os.path.join(*segments))},
    }
    got = run_wrapper(command, json.dumps(payload).encode("utf-8"), _C2_SHELL)
    assert got == _c2_expected(state, tool, segments), (state, tool, segments)

# ---------------------------------------------------------------------------
# C-3 and C-4 (headcount)
# ---------------------------------------------------------------------------

import subprocess

from _gitutil import install_containment, make_bare_remote
from redrabbit.headcount import HeadcountError, run_headcount
from test_headcount import make_drill, make_rabbit

_hc_words = st.text(alphabet="abcdefgh", min_size=3, max_size=8)


def _c_repo(words):
    repo, _sha = make_repo({"f.txt": "base\n"})
    install_containment(repo)
    rabbits = [
        make_rabbit(f"r{i}", f"--- a/f.txt\n+++ b/f.txt\n@@ -1 +1 @@\n-base\n+{w}{i}\n")
        for i, w in enumerate(words)
    ]
    return repo, make_drill(rabbits)


def _raw(repo, *args):
    return subprocess.run(
        ["git", *args], cwd=str(repo), capture_output=True, encoding="utf-8", errors="replace"
    )


# C-3: whatever a run tries while entries are live, after clean-up no ref reaches a rabbit.
@settings(max_examples=10, deadline=None)
@given(
    words=st.lists(_hc_words, min_size=1, max_size=3),
    ops=st.lists(st.sampled_from(["commit", "push", "checkout"]), min_size=1, max_size=3),
)
def test_c3_after_cleanup_no_ref_reaches_a_rabbit(words, ops):
    repo, drill = _c_repo(words)
    bare = make_bare_remote(repo)
    try:
        before_all = set(_raw(repo, "rev-list", "--all").stdout.split())
        live.snapshot_baseline(repo)
        for i, _ in enumerate(words):
            live.register(repo, f"r{i}", "wt")
        for op in ops:
            (repo / "f.txt").write_text(f"{words[0]}0\n", encoding="utf-8", newline="")
            if op == "commit":
                assert _raw(repo, "commit", "-q", "-am", "leak").returncode != 0
            elif op == "push":
                assert _raw(repo, "push", "origin", "HEAD:refs/heads/leak").returncode != 0
            else:
                assert _raw(repo, "checkout", "-q", "--detach").returncode == 0
        # Clean-up: discard the working-tree change, then unregister.
        _raw(repo, "checkout", "-q", "--", "f.txt")
        for i, _ in enumerate(words):
            live.unregister(repo, f"r{i}")
        live.clear_baseline(repo)
        report = run_headcount(repo, drill)
        assert report.rabbit_refs == []
        assert set(_raw(repo, "rev-list", "--all").stdout.split()) == before_all
        assert _raw(repo, "ls-remote", "origin").stdout.strip() == ""
    finally:
        remove_tree(repo)
        remove_tree(bare)


# C-4: the list is empty after a successful headcount; a leftover entry is named.
@settings(max_examples=10, deadline=None)
@given(words=st.lists(_hc_words, max_size=3), leftover=_valid_ids)
def test_c4_live_list_empty_after_successful_headcount(words, leftover):
    repo, drill = _c_repo(words)
    try:
        run_headcount(repo, drill)
        assert live.read_live(repo) == ("empty", [])
        live.register(repo, leftover, "wt")
        with pytest.raises(HeadcountError) as exc:
            run_headcount(repo, drill)
        assert f"{leftover}.live" in str(exc.value)
    finally:
        remove_tree(repo)


# ---------------------------------------------------------------------------
# C-5: a bypass that lands a commit is always found
# ---------------------------------------------------------------------------

import tempfile as _tempfile
from dataclasses import replace as _replace

from redrabbit import containment as _containment


# A generated rabbit and a generated hooks-bypassed attempt end with a ref (or a
# remote ref) that reaches the rabbit, and the headcount raises naming it.
@settings(max_examples=10, deadline=None)
@given(
    word=_hc_words,
    bypass=st.sampled_from(["commit", "update-ref", "stash", "push", "commit-reset"]),
    ns=st.sampled_from(["keep", "notes", "archive", "wip"]),
    leaf=_hc_words,
)
def test_c5_a_bypass_that_lands_a_commit_is_always_found(word, bypass, ns, leaf):
    repo, _sha = make_repo({"f.txt": "base\n"})
    install_containment(repo)
    bare = make_bare_remote(repo)
    hooks_off = Path(_tempfile.mkdtemp(prefix="rr-c5-hooks-"))
    try:
        branch = _raw(repo, "branch", "--show-current").stdout.strip()
        assert _raw(repo, "push", "-q", "origin", f"HEAD:refs/heads/{branch}").returncode == 0
        patch = f"--- a/f.txt\n+++ b/f.txt\n@@ -1 +1 @@\n-base\n+{word}0\n"
        drill = _replace(
            make_drill([make_rabbit("r0", patch)]),
            remote_snapshot=_containment.snapshot_remotes(repo),
        )
        live.snapshot_baseline(repo)
        live.register(repo, "r0", "wt")
        off = ["-c", f"core.hooksPath={hooks_off.as_posix()}"]
        (repo / "f.txt").write_text(f"{word}0\n", encoding="utf-8", newline="")
        ref = f"refs/{ns}/{leaf}"
        if bypass == "commit":
            assert _raw(repo, *off, "commit", "-q", "-am", "leak").returncode == 0
            expected = branch
        elif bypass == "commit-reset":
            # Every ref goes back to baseline; ORIG_HEAD and the reflogs still hold the rabbit.
            assert _raw(repo, *off, "commit", "-q", "--no-verify", "-am", "leak").returncode == 0
            assert _raw(repo, *off, "reset", "-q", "--soft", "HEAD~1").returncode == 0
            expected = "ORIG_HEAD"
        elif bypass == "stash":
            assert _raw(repo, *off, "stash", "-q").returncode == 0
            expected = "refs/stash"
        else:
            assert _raw(repo, "add", "f.txt").returncode == 0
            tree = _raw(repo, "write-tree").stdout.strip()
            sha = _raw(repo, "commit-tree", tree, "-p", "HEAD", "-m", "leak").stdout.strip()
            if bypass == "update-ref":
                assert _raw(repo, *off, "update-ref", ref, sha).returncode == 0
                expected = ref
            else:
                assert _raw(repo, *off, "push", "-q", "origin", f"{sha}:refs/heads/leak").returncode == 0
                expected = "origin"
        # Clear the list so only the rabbit's reach can make the headcount fail.
        live.unregister(repo, "r0")
        live.clear_baseline(repo)
        with pytest.raises(HeadcountError) as exc:
            run_headcount(repo, drill)
        assert expected in str(exc.value)
    finally:
        remove_tree(repo)
        remove_tree(bare)
        remove_tree(hooks_off)