"""Tests for WorktreeManager using real temporary git repositories."""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

import pytest

from _gitutil import remove_tree
from redrabbit.worktree import PatchApplyError, WorktreeError, WorktreeManager

_real_run = subprocess.run


def git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    return _real_run(
        ["git", *args],
        cwd=str(repo),
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        check=check,
    )


def make_repo(files: dict[str, bytes] | None = None) -> tuple[Path, str]:
    repo = Path(tempfile.mkdtemp(prefix="rr-test-repo-"))
    git(repo, "init", "-q")
    git(repo, "config", "user.email", "t@example.com")
    git(repo, "config", "user.name", "T")
    git(repo, "config", "core.autocrlf", "false")
    for name, data in (files or {"a.txt": b"one\n"}).items():
        (repo / name).write_bytes(data)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "init")
    sha = git(repo, "rev-parse", "HEAD").stdout.strip()
    return repo, sha


@pytest.fixture
def repo():
    r, sha = make_repo()
    yield r, sha
    remove_tree(r)


def worktree_list(repo: Path) -> str:
    return git(repo, "worktree", "list", "--porcelain").stdout


PATCH = "--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-one\n+two\n"


def test_create_returns_path_outside_repo_and_onedrive(repo):
    r, sha = repo
    mgr = WorktreeManager()
    path = mgr.create(r, sha, None)
    try:
        assert path.exists()
        assert r.resolve() not in path.resolve().parents
        assert path.resolve() != r.resolve()
        assert "onedrive" not in [p.lower() for p in path.resolve().parts]
    finally:
        mgr.remove(path)


def test_create_applies_patch(repo):
    r, sha = repo
    mgr = WorktreeManager()
    path = mgr.create(r, sha, PATCH)
    try:
        assert (path / "a.txt").read_bytes() == b"two\n"
        assert (r / "a.txt").read_bytes() == b"one\n"
    finally:
        mgr.remove(path)


def test_remove_leaves_no_trace(repo):
    r, sha = repo
    mgr = WorktreeManager()
    path = mgr.create(r, sha, PATCH)
    mgr.remove(path)
    assert not path.exists()
    assert path.name not in worktree_list(r)
    assert str(path.resolve()).replace("\\", "/") not in worktree_list(r).replace("\\", "/")


def test_remove_twice_does_not_raise(repo):
    r, sha = repo
    mgr = WorktreeManager()
    path = mgr.create(r, sha, None)
    mgr.remove(path)
    mgr.remove(path)
    assert not path.exists()


def test_context_manager_removes_worktrees(repo):
    r, sha = repo
    with WorktreeManager() as mgr:
        path = mgr.create(r, sha, None)
        assert path.exists()
    assert not path.exists()


def test_missing_commit_raises_with_stderr(repo):
    r, _ = repo
    before = set(Path(tempfile.gettempdir()).glob("redrabbit-wt-*"))
    with pytest.raises(WorktreeError) as exc:
        WorktreeManager().create(r, "0" * 40, None)
    message = str(exc.value).lower()
    assert "invalid reference" in message or "not a valid" in message or "fatal" in message
    after = set(Path(tempfile.gettempdir()).glob("redrabbit-wt-*"))
    assert after == before


def test_failed_patch_raises_and_cleans_up(repo):
    r, sha = repo
    bad = "--- a/nope.txt\n+++ b/nope.txt\n@@ -1 +1 @@\n-x\n+y\n"
    before = set(Path(tempfile.gettempdir()).glob("redrabbit-wt-*"))
    with pytest.raises(WorktreeError):
        WorktreeManager().create(r, sha, bad)
    assert set(Path(tempfile.gettempdir()).glob("redrabbit-wt-*")) == before
    assert worktree_list(r).count("worktree ") == 1


def test_subprocess_calls_use_shell_false_and_utf8(repo, monkeypatch):
    r, sha = repo
    calls: list[tuple[tuple, dict]] = []

    def spy(*args, **kwargs):
        calls.append((args, kwargs))
        return _real_run(*args, **kwargs)

    monkeypatch.setattr(subprocess, "run", spy)
    mgr = WorktreeManager()
    path = mgr.create(r, sha, PATCH)
    mgr.remove(path)
    assert calls
    for args, kw in calls:
        assert kw.get("shell") is False
        assert isinstance(args[0], list)
        if isinstance(kw.get("input"), bytes):
            # Patch bytes go through binary mode: no text decoding on this call.
            assert kw.get("text") is False
            assert "encoding" not in kw
        else:
            assert kw.get("encoding") == "utf-8"
            assert kw.get("errors") == "replace"


def test_patch_bytes_are_piped_to_git_apply_unchanged(repo, monkeypatch):
    r, sha = repo
    patch = "--- a/a.txt\r\n+++ b/a.txt\r\n@@ -1 +1 @@\r\n-one\r\n+t\u00e9\u00f1\r\n"
    applies: list[dict] = []

    def spy(*args, **kwargs):
        if "apply" in args[0]:
            applies.append({"argv": args[0], **kwargs})
            return subprocess.CompletedProcess(args[0], 0, b"", b"")
        return _real_run(*args, **kwargs)

    monkeypatch.setattr(subprocess, "run", spy)
    mgr = WorktreeManager()
    path = mgr.create(r, sha, patch)
    mgr.remove(path)
    assert len(applies) == 1
    call = applies[0]
    assert call["argv"] == ["git", "-c", "core.autocrlf=false", "apply"]
    assert call["input"] == patch.encode("utf-8")
    assert call["text"] is False
    assert Path(call["cwd"]) == path
    # No temporary patch file is involved any more.
    assert not list(Path(tempfile.gettempdir()).glob("redrabbit-patch-*"))


def test_failed_patch_raises_patch_apply_error(repo):
    r, sha = repo
    bad = "--- a/nope.txt\n+++ b/nope.txt\n@@ -1 +1 @@\n-x\n+y\n"
    with pytest.raises(PatchApplyError, match="git apply failed"):
        WorktreeManager().create(r, sha, bad)

def test_crlf_patch_applies_with_autocrlf_false():
    r, sha = make_repo({"w.txt": b"one\r\ntwo\r\n"})
    try:
        git(r, "config", "core.autocrlf", "false")
        patch = "--- a/w.txt\n+++ b/w.txt\n@@ -1,2 +1,2 @@\n one\r\n-two\r\n+three\r\n"
        mgr = WorktreeManager()
        path = mgr.create(r, sha, patch)
        try:
            assert (path / "w.txt").read_bytes() == b"one\r\nthree\r\n"
        finally:
            mgr.remove(path)
    finally:
        remove_tree(r)


def test_diff_file_read_with_newline_empty_keeps_crlf(tmp_path):
    r, sha = make_repo({"w.txt": b"one\r\ntwo\r\n"})
    try:
        diff_file = tmp_path / "x.diff"
        diff_file.write_bytes(
            b"--- a/w.txt\n+++ b/w.txt\n@@ -1,2 +1,2 @@\n one\r\n-two\r\n+three\r\n"
        )
        with open(diff_file, encoding="utf-8", newline="") as fh:
            patch = fh.read()
        assert "\r\n" in patch
        mgr = WorktreeManager()
        path = mgr.create(r, sha, patch)
        try:
            assert (path / "w.txt").read_bytes() == b"one\r\nthree\r\n"
        finally:
            mgr.remove(path)
    finally:
        remove_tree(r)


def test_onedrive_temp_dir_is_rejected(repo, monkeypatch, tmp_path):
    r, sha = repo
    fake_tmp = tmp_path / "OneDrive" / "Temp"
    fake_tmp.mkdir(parents=True)
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(fake_tmp))
    started: list[object] = []

    def spy(*args, **kwargs):
        started.append(args)
        return _real_run(*args, **kwargs)

    monkeypatch.setattr(subprocess, "run", spy)
    with pytest.raises(WorktreeError, match="OneDrive"):
        WorktreeManager().create(r, sha, None)
    assert started == []
    assert list(fake_tmp.iterdir()) == []


@pytest.mark.parametrize("folder", ["OneDrive - Org", "OneDrive", "OneDriveTemp"])
def test_onedrive_prefixed_folder_is_rejected(repo, monkeypatch, tmp_path, folder):
    r, sha = repo
    fake_tmp = tmp_path / folder / "Temp"
    fake_tmp.mkdir(parents=True)
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(fake_tmp))
    with pytest.raises(WorktreeError, match="OneDrive"):
        WorktreeManager().create(r, sha, None)
    assert list(fake_tmp.iterdir()) == []


@pytest.mark.parametrize("where", ["repo_itself", "inside_repo"])
def test_temp_root_in_the_repository_is_rejected(repo, monkeypatch, where):
    r, sha = repo
    temp_root = r if where == "repo_itself" else r / "tmp"
    temp_root.mkdir(exist_ok=True)
    before = sorted(p.name for p in temp_root.iterdir())
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(temp_root))
    started: list[object] = []

    def spy(*args, **kwargs):
        started.append(args)
        return _real_run(*args, **kwargs)

    monkeypatch.setattr(subprocess, "run", spy)
    with pytest.raises(WorktreeError, match="repository"):
        WorktreeManager().create(r, sha, None)
    assert started == []
    assert sorted(p.name for p in temp_root.iterdir()) == before
    assert worktree_list(r).count("worktree ") == 1


def test_worktree_is_created_inside_the_resolved_temp_root(repo, monkeypatch, tmp_path):
    r, sha = repo
    custom = tmp_path / "custom-temp"
    custom.mkdir()
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(custom))
    mgr = WorktreeManager()
    path = mgr.create(r, sha, None)
    try:
        assert path.resolve().parent == custom.resolve()
    finally:
        mgr.remove(path)