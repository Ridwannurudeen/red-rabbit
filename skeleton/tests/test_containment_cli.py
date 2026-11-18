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
