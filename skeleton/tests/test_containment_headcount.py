"""Containment verify tests (and, in later tasks, headcount and remote tests)."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from redrabbit import containment, githooks, live
from redrabbit.containment import ContainmentError

from _gitutil import make_bare_remote, make_repo, remove_tree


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


# ---------------------------------------------------------------------------
# Remote snapshots (task 7.2)
# ---------------------------------------------------------------------------


def _git_in(repo, *args):
    return subprocess.run(
        ["git", *args], cwd=str(repo), check=True, capture_output=True,
        encoding="utf-8", errors="replace",
    )


@pytest.fixture
def two_remotes(repo):
    bares = [make_bare_remote(repo, "origin"), make_bare_remote(repo, "backup")]
    branch = _git_in(repo, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    for name in ("origin", "backup"):
        _git_in(repo, "push", "-q", name, branch)
    try:
        yield repo, bares, branch
    finally:
        for bare in bares:
            remove_tree(bare)


def test_snapshot_matches_itself_and_has_shape(two_remotes):
    repo, _, branch = two_remotes
    first = containment.snapshot_remotes(repo)
    second = containment.snapshot_remotes(repo)
    assert first == second
    assert containment.diff_remotes(first, second) == []
    assert set(first) == {"origin", "backup"}
    sha = _git_in(repo, "rev-parse", "HEAD").stdout.strip()
    for refs in first.values():
        assert refs[f"refs/heads/{branch}"] == sha
        assert all(isinstance(k, str) and isinstance(v, str) for k, v in refs.items())


def test_names_limits_the_query(two_remotes):
    repo, _, _ = two_remotes
    assert set(containment.snapshot_remotes(repo, names=["origin"])) == {"origin"}
    assert containment.snapshot_remotes(repo, names=[]) == {}


def test_diff_names_remote_after_push(two_remotes):
    repo, _, _ = two_remotes
    before = containment.snapshot_remotes(repo)
    _git_in(repo, "push", "-q", "backup", "HEAD:refs/heads/extra")
    after = containment.snapshot_remotes(repo)
    assert containment.diff_remotes(before, after) == ["backup"]


def test_unreachable_remote_raises_naming_it(two_remotes):
    repo, bares, _ = two_remotes
    remove_tree(bares[1])
    with pytest.raises(ContainmentError, match="backup"):
        containment.snapshot_remotes(repo)


def test_no_remote_gives_empty_snapshot(repo):
    assert containment.snapshot_remotes(repo) == {}


def test_known_gap_push_by_url_to_unconfigured_remote_is_not_seen(two_remotes):
    repo, _, _ = two_remotes
    stranger = Path(tempfile.mkdtemp(prefix="rr-test-stranger-"))
    try:
        _git_in(stranger, "init", "-q", "--bare", str(stranger))
        before = containment.snapshot_remotes(repo)
        _git_in(repo, "push", "-q", str(stranger), "HEAD:refs/heads/leak")
        after = containment.snapshot_remotes(repo)
        assert before == after
        assert containment.diff_remotes(before, after) == []
    finally:
        remove_tree(stranger)