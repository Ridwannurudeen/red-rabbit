"""Containment verify tests (and, in later tasks, headcount and remote tests)."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from redrabbit import containment, githooks, live
from redrabbit.containment import ContainmentError

from _gitutil import make_repo, remove_tree


@pytest.fixture
def repo():
    path, _ = make_repo({"a.txt": "a\n"})
    try:
        yield path
    finally:
        remove_tree(path)


def test_verify_raises_on_bare_repository_with_nothing_installed():
    bare = Path(tempfile.mkdtemp(prefix="rr-test-bare-"))
    try:
        subprocess.run(
            ["git", "init", "-q", "--bare", str(bare)],
            check=True, capture_output=True, encoding="utf-8", errors="replace",
        )
        with pytest.raises(ContainmentError):
            containment.verify(bare)
    finally:
        remove_tree(bare)


def test_verify_raises_when_nothing_installed(repo):
    with pytest.raises(ContainmentError) as info:
        containment.verify(repo)
    assert "containment install" in str(info.value)


def test_verify_passes_after_install(repo):
    containment.install(repo)
    containment.verify(repo)


def test_verify_raises_on_deleted_hook(repo):
    containment.install(repo)
    (githooks.hooks_dir(repo) / "pre-commit").unlink()
    with pytest.raises(ContainmentError, match="pre-commit"):
        containment.verify(repo)


def test_verify_raises_on_edited_hook(repo):
    containment.install(repo)
    hook = githooks.hooks_dir(repo) / "pre-push"
    with open(hook, "a", encoding="utf-8", newline="\n") as fh:
        fh.write("# edited\n")
    with pytest.raises(ContainmentError, match="pre-push"):
        containment.verify(repo)


def test_verify_raises_on_deleted_live_folder(repo):
    containment.install(repo)
    shutil.rmtree(live.live_dir(repo))
    with pytest.raises(ContainmentError, match="live folder"):
        containment.verify(repo)


def test_verify_raises_on_relative_hooks_path(repo):
    containment.install(repo)
    subprocess.run(
        ["git", "config", "core.hooksPath", ".husky"],
        cwd=str(repo), check=True, capture_output=True, encoding="utf-8", errors="replace",
    )
    with pytest.raises(ContainmentError, match="relative"):
        containment.verify(repo)


def test_verify_passes_again_after_uninstall_then_install(repo):
    containment.install(repo)
    containment.verify(repo)
    containment.uninstall(repo)
    with pytest.raises(ContainmentError):
        containment.verify(repo)
    containment.install(repo)
    containment.verify(repo)
