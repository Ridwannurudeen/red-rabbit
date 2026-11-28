"""``python -m redrabbit containment install|uninstall`` in a real temporary repository."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from redrabbit import containment, githooks, live

from _gitutil import git, make_repo, remove_tree

SKELETON = Path(__file__).resolve().parents[1]


def _run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "redrabbit", *args],
        cwd=str(SKELETON), capture_output=True, encoding="utf-8", errors="replace",
    )


@pytest.fixture
def repo():
    path, _ = make_repo({"a.txt": "a\n"})
    try:
        yield path
    finally:
        remove_tree(path)


def _hook_bytes(repo: Path) -> dict[str, bytes]:
    folder = githooks.hooks_dir(repo)
    return {n: (folder / n).read_bytes() for n in githooks.HOOK_NAMES}


def test_install_and_uninstall_commands(repo):
    folder = githooks.hooks_dir(repo)
    assert _run("containment", "install", str(repo)).returncode == 0
    assert all((folder / n).is_file() for n in githooks.HOOK_NAMES)
    assert live.live_dir(repo).is_dir()
    assert git(repo, "status", "--porcelain").stdout == ""
    containment.verify(repo)

    assert _run("containment", "uninstall", str(repo)).returncode == 0
    assert not any((folder / n).exists() for n in githooks.HOOK_NAMES)


def test_second_install_changes_no_bytes(repo):
    assert _run("containment", "install", str(repo)).returncode == 0
    first = _hook_bytes(repo)
    assert _run("containment", "install", str(repo)).returncode == 0
    assert _hook_bytes(repo) == first
    folder = githooks.hooks_dir(repo)
    assert not list(folder.glob("*.redrabbit-user"))
    assert git(repo, "status", "--porcelain").stdout == ""


def test_uninstall_restores_user_hooks(repo):
    folder = githooks.hooks_dir(repo)
    folder.mkdir(parents=True, exist_ok=True)
    original = {}
    for name in githooks.HOOK_NAMES:
        data = f"#!/bin/sh\n# user {name}\nexit 0\n".encode("utf-8")
        (folder / name).write_bytes(data)
        original[name] = data
    assert _run("containment", "install", str(repo)).returncode == 0
    assert _run("containment", "uninstall", str(repo)).returncode == 0
    for name, data in original.items():
        assert (folder / name).read_bytes() == data
        assert not (folder / f"{name}.redrabbit-user").exists()


def test_uninstall_removes_exclude_lines_added_by_agent_runs(repo):
    assert _run("containment", "install", str(repo)).returncode == 0
    proc = git(repo, "rev-parse", "--path-format=absolute", "--git-path", "info/exclude")
    exclude = Path(proc.stdout.strip())
    exclude.parent.mkdir(parents=True, exist_ok=True)
    before = exclude.read_text(encoding="utf-8") if exclude.exists() else ""
    added = "".join(f"{p}\n" for p in containment.EXCLUDE_PATTERNS)
    with open(exclude, "a", encoding="utf-8", newline="\n") as fh:
        fh.write(added)
    assert _run("containment", "uninstall", str(repo)).returncode == 0
    after = exclude.read_text(encoding="utf-8")
    for pattern in containment.EXCLUDE_PATTERNS:
        assert pattern not in after
    assert after.strip() == before.strip()
    assert git(repo, "status", "--porcelain").stdout == ""


def test_install_refuses_relative_hooks_path(repo):
    git(repo, "config", "core.hooksPath", ".husky")
    proc = _run("containment", "install", str(repo))
    assert proc.returncode != 0
    assert "relative" in proc.stderr


# ---------------------------------------------------------------- planted config runs nothing

import os
import shutil

from redrabbit import _guard, kirohook
from test_containment_headcount import _plant_remote_config
from test_kirohook_portable import _plant_git_config, _ran


@pytest.fixture
def portable_repo(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "profile"))
    folder, _ = make_repo({"README.md": "x\n", "a.txt": "a\n"})
    target = folder / kirohook.PORTABLE_GUARD
    target.parent.mkdir(parents=True)
    shutil.copyfile(Path(_guard.__file__).resolve(), target)
    yield folder
    remove_tree(folder)


def test_planted_config_runs_nothing_in_containment_or_githooks(portable_repo, tmp_path):
    """Every plant of ``_plant_git_config`` and ``_plant_remote_config`` stays idle.

    Their controls (``test_planted_git_config_is_live_for_plain_git``,
    ``test_planted_remote_config_is_live_for_plain_git``) show each one runs
    under plain git; fsmonitor has its own test in ``test_githooks``.
    """
    repo = portable_repo
    marks = tmp_path / "marks"
    _plant_git_config(repo, marks)
    bare, option = _plant_remote_config(repo, marks)
    try:
        assert containment.main(["install", str(repo)]) == 0
        containment.verify(repo)
        assert containment.main(["install", str(repo), "--portable-hook"]) == 0
        assert githooks.check(repo) == []
        assert githooks.hooks_dir(repo).resolve() == (marks / "hooks").resolve()
        assert set(containment.snapshot_remotes(repo, names=["origin", option])) == {"origin", option}
        assert containment.main(["uninstall", str(repo)]) == 0
        githooks.install(repo)
        githooks.uninstall(repo)
        assert _ran(marks) == []
    finally:
        remove_tree(bare)


_PROTECTED_READS = (["config", "--get", "core.hooksPath"],
                    ["rev-parse", "--path-format=absolute", "--git-path", "hooks"])


def test_containment_and_githooks_git_calls_are_hardened(portable_repo, monkeypatch):
    repo = portable_repo
    bare = make_repo({"b.txt": "b\n"})[0]
    git(repo, "remote", "add", "origin", str(bare))
    calls: list[tuple[list[str], dict]] = []
    real_run = subprocess.run

    def spy(argv, *args, **kwargs):
        if isinstance(argv, list) and argv[:1] == ["git"]:
            calls.append((list(argv), kwargs))
        return real_run(argv, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", spy)
    try:
        assert containment.main(["install", str(repo), "--portable-hook"]) == 0
        containment.verify(repo)
        assert set(containment.snapshot_remotes(repo)) == {"origin"}
        containment.uninstall(repo)
    finally:
        remove_tree(bare)
    commands = set()
    for argv, kwargs in calls:
        assert argv[:2] == ["git", "--no-pager"], argv
        i, values = 2, []
        while argv[i] == "-c":
            values.append(argv[i + 1])
            i += 2
        command, env = argv[i:], kwargs["env"]
        commands.add(command[0])
        assert not any("safe.directory" in word for word in argv), argv
        assert env.get("GIT_CONFIG_PARAMETERS") == os.environ.get("GIT_CONFIG_PARAMETERS")
        hooks = [value.split("=", 1)[1] for value in values if value.startswith("core.hooksPath=")]
        if command[0] == "ls-remote" and "--get-url" not in command:
            assert command[1] == "--" and Path(command[2]).is_absolute(), argv
            assert "protocol.ext.allow=never" in values and "protocol.allow=never" not in values
            assert set(_guard.GIT_OVERRIDES) - set(_guard._TRANSPORT_FROM_PROTECTED) <= set(values)
            assert not any(name in env for name in _guard.GIT_LOCATION_ENV)
            assert not Path(kwargs["cwd"]).resolve().is_relative_to(repo.resolve())
            assert env.get("GIT_CONFIG_GLOBAL") == os.environ.get("GIT_CONFIG_GLOBAL")
            assert env.get("GIT_CONFIG_NOSYSTEM") == os.environ.get("GIT_CONFIG_NOSYSTEM")
            continue
        assert set(_guard.GIT_OVERRIDES) <= set(values), argv
        if command in _PROTECTED_READS:
            assert hooks == [], argv
            assert env.get("GIT_CONFIG_GLOBAL") == os.environ.get("GIT_CONFIG_GLOBAL")
            continue
        assert len(hooks) == 1 and not Path(hooks[0]).resolve().is_relative_to(repo.resolve()), argv
        assert (env["GIT_CONFIG_NOSYSTEM"], env["GIT_CONFIG_GLOBAL"], env["GIT_ATTR_NOSYSTEM"]) == (
            "1", os.devnull, "1")
    assert {"config", "rev-parse", "remote", "ls-remote"} <= commands
    assert sum(argv[-len(read):] == read for read in _PROTECTED_READS for argv, _ in calls) >= 2



# ---------------------------------------------------------------- containment recover

import json
import tempfile
from datetime import datetime

from redrabbit.worktree import WorktreeManager


def _dead_pid() -> int:
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    return proc.pid


def _entry(repo: Path, rabbit_id: str, worktree: Path | str, pid: int, when: datetime | None = None) -> Path:
    path = live.register(repo, rabbit_id, worktree)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["pid"] = pid
    data["pgid"] = pid
    data["session"] = pid
    if when is not None:
        data["time"] = when.isoformat()
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


@pytest.fixture
def installed(repo):
    containment.install(repo)
    return repo


def _recover(repo: Path, capsys) -> tuple[int, str]:
    code = containment.main(["recover", str(repo)])
    out = capsys.readouterr()
    return code, out.out + out.err


# A runner that makes its worktree the way the drill does, then dies without cleaning up.
_DYING_RUN = """
import os, sys
from pathlib import Path
from redrabbit import drill
repo, base, ready, name = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3]), sys.argv[4]
with drill._live_worktree(repo, base, name, None, drill.DrillLedger()) as handle:
    ready.write_text(str(handle.path), encoding="utf-8")
    os._exit(0)
"""


def _dead_run_worktree(repo: Path, base: str, name: str) -> Path:
    ready = Path(tempfile.mkdtemp(prefix="rr-ready-")) / "path"
    try:
        subprocess.run([sys.executable, "-c", _DYING_RUN, str(repo), base, str(ready), name], check=True)
        return Path(ready.read_text(encoding="utf-8"))
    finally:
        remove_tree(ready.parent)


def test_recover_with_an_empty_list_does_nothing(installed, capsys):
    code, text = _recover(installed, capsys)
    assert code == 0 and "nothing to recover" in text


def test_recover_leaves_an_entry_whose_process_runs(installed, capsys):
    path = live.register(installed, "running-r1", "nowhere")  # this process: alive
    code, text = _recover(installed, capsys)
    assert code == 1 and "may still be running" in text
    assert path.is_file()


def test_recover_removes_a_stale_entry_whose_worktree_is_gone(installed, capsys):
    live.snapshot_baseline(installed)
    worktree = Path(tempfile.gettempdir()) / "redrabbit-wt-gone0000"
    _entry(installed, "gone-r1", worktree, _dead_pid())
    code, text = _recover(installed, capsys)
    assert code == 0 and "recovered gone-r1" in text
    assert live.read_live(installed).state == "empty"
    assert not live.baseline_path(installed).exists()


def test_recover_removes_only_a_worktree_red_rabbit_allocated(installed, capsys):
    head = git(installed, "rev-parse", "HEAD").stdout.strip()
    manager = WorktreeManager()
    ours = _dead_run_worktree(installed, head, "ours-r1")  # allocate_path: redrabbit-wt-* in the temp folder
    user_parent = Path(tempfile.mkdtemp(prefix="rr-user-"))
    user = user_parent / "redrabbit-wt-mine"
    git(installed, "worktree", "add", "--detach", str(user), head)
    scratch = Path(tempfile.mkdtemp(prefix="redrabbit-wt-"))  # in temp, named like ours, but no worktree
    try:
        dead = _dead_pid()
        _entry(installed, "user-r1", user, dead)
        _entry(installed, "scratch-r1", scratch, dead)
        (live.live_dir(installed) / "stray.txt").write_text("x", encoding="utf-8")
        code, text = _recover(installed, capsys)
        assert code == 1
        assert "recovered ours-r1: removed the worktree" in text
        assert not ours.exists()
        assert "user-r1" in text and "did not allocate" in text and user.is_dir()
        assert "scratch-r1" in text and "not a worktree" in text and scratch.is_dir()
        assert "stray.txt: not a live entry" in text
        assert live.read_live(installed).items == ["scratch-r1.live", "stray.txt", "user-r1.live"]
    finally:
        if ours.exists():
            manager.remove(ours, installed)
        git(installed, "worktree", "remove", "--force", str(user), check=False)
        remove_tree(user_parent)
        remove_tree(scratch)


def test_recover_leaves_an_unreadable_entry(installed, capsys):
    path = live.register(installed, "bad-r1", "nowhere")
    path.write_text("{", encoding="utf-8")
    code, text = _recover(installed, capsys)
    assert code == 1 and "entry unreadable" in text and path.is_file()


def test_recover_on_a_reused_pid(installed, capsys):
    """A live pid with a different exact creation identity is stale on both platforms."""
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        path = _entry(installed, "reused-r1", "nowhere", child.pid)
        data = json.loads(path.read_text(encoding="utf-8"))
        data["process_start"] = live.process_start(child.pid) + 1
        path.write_text(json.dumps(data), encoding="utf-8")
        code, text = _recover(installed, capsys)
    finally:
        child.kill()
        child.wait()
    assert code == 0 and "recovered reused-r1" in text
