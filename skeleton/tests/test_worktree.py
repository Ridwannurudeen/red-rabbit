"""Tests for WorktreeManager using real temporary git repositories."""

from __future__ import annotations

import os
import stat
import subprocess
import tempfile
from pathlib import Path

import pytest

from _gitutil import remove_tree
from redrabbit.worktree import (
    PatchApplyError,
    WorktreeError,
    WorktreeManager,
    WorktreeRemoveError,
)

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
    path = mgr.create(r, sha)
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
    path = mgr.create(r, sha)
    mgr.apply(path, PATCH)
    try:
        assert (path / "a.txt").read_bytes() == b"two\n"
        assert (r / "a.txt").read_bytes() == b"one\n"
    finally:
        mgr.remove(path)


def test_remove_leaves_no_trace(repo):
    r, sha = repo
    mgr = WorktreeManager()
    path = mgr.create(r, sha)
    mgr.apply(path, PATCH)
    mgr.remove(path)
    assert not path.exists()
    assert path.name not in worktree_list(r)
    assert str(path.resolve()).replace("\\", "/") not in worktree_list(r).replace("\\", "/")


def test_remove_twice_does_not_raise(repo):
    r, sha = repo
    mgr = WorktreeManager()
    path = mgr.create(r, sha)
    mgr.remove(path)
    mgr.remove(path)
    assert not path.exists()


def test_context_manager_removes_worktrees(repo):
    r, sha = repo
    with WorktreeManager() as mgr:
        path = mgr.create(r, sha)
        assert path.exists()
    assert not path.exists()


def test_missing_commit_raises_with_stderr(repo, tmp_path, monkeypatch):
    r, _ = repo
    # A private temp folder, so a parallel run's worktrees never show up here.
    private = tmp_path / "temp"
    private.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(private))
    with pytest.raises(WorktreeError) as exc:
        WorktreeManager().create(r, "0" * 40)
    message = str(exc.value).lower()
    assert "invalid reference" in message or "not a valid" in message or "fatal" in message
    assert list(private.glob("redrabbit-wt-*")) == []


def test_failed_patch_raises_and_cleans_up(repo):
    r, sha = repo
    bad = "--- a/nope.txt\n+++ b/nope.txt\n@@ -1 +1 @@\n-x\n+y\n"
    before = set(Path(tempfile.gettempdir()).glob("redrabbit-wt-*"))
    mgr = WorktreeManager()
    path = mgr.create(r, sha)
    with pytest.raises(WorktreeError):
        mgr.apply(path, bad)
    mgr.remove(path)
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
    path = mgr.create(r, sha)
    mgr.apply(path, PATCH)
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
    path = mgr.create(r, sha)
    mgr.apply(path, patch)
    mgr.remove(path)
    assert len(applies) == 1
    call = applies[0]
    argv = call["argv"]
    assert argv[:2] == ["git", "--no-pager"] and argv[-1] == "apply"
    assert argv[2:4] == ["-c", "core.autocrlf=false"]  # first, so no hardening value can be undone by it
    assert call["input"] == patch.encode("utf-8")
    assert call["text"] is False
    assert Path(call["cwd"]) == path
    # No temporary patch file is involved any more.
    assert not list(Path(tempfile.gettempdir()).glob("redrabbit-patch-*"))


def test_failed_patch_raises_patch_apply_error(repo):
    r, sha = repo
    bad = "--- a/nope.txt\n+++ b/nope.txt\n@@ -1 +1 @@\n-x\n+y\n"
    mgr = WorktreeManager()
    path = mgr.create(r, sha)
    try:
        with pytest.raises(PatchApplyError, match="git apply failed"):
            mgr.apply(path, bad)
    finally:
        mgr.remove(path)

def test_crlf_patch_applies_with_autocrlf_false():
    r, sha = make_repo({"w.txt": b"one\r\ntwo\r\n"})
    try:
        git(r, "config", "core.autocrlf", "false")
        patch = "--- a/w.txt\n+++ b/w.txt\n@@ -1,2 +1,2 @@\n one\r\n-two\r\n+three\r\n"
        mgr = WorktreeManager()
        path = mgr.create(r, sha)
        mgr.apply(path, patch)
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
        path = mgr.create(r, sha)
        mgr.apply(path, patch)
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
        WorktreeManager().create(r, sha)
    assert started == []
    assert list(fake_tmp.iterdir()) == []


@pytest.mark.parametrize("folder", ["OneDrive - Org", "OneDrive", "OneDriveTemp"])
def test_onedrive_prefixed_folder_is_rejected(repo, monkeypatch, tmp_path, folder):
    r, sha = repo
    fake_tmp = tmp_path / folder / "Temp"
    fake_tmp.mkdir(parents=True)
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(fake_tmp))
    with pytest.raises(WorktreeError, match="OneDrive"):
        WorktreeManager().create(r, sha)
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
        WorktreeManager().create(r, sha)
    assert started == []
    assert sorted(p.name for p in temp_root.iterdir()) == before
    assert worktree_list(r).count("worktree ") == 1


def test_worktree_is_created_inside_the_resolved_temp_root(repo, monkeypatch, tmp_path):
    r, sha = repo
    custom = tmp_path / "custom-temp"
    custom.mkdir()
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(custom))
    mgr = WorktreeManager()
    path = mgr.create(r, sha)
    try:
        assert path.resolve().parent == custom.resolve()
    finally:
        mgr.remove(path)


# ---------------------------------------------------------------------------
# Lifecycle API: allocate_path, create at a path, strict remove (task 6.1).
# ---------------------------------------------------------------------------


def _listed_paths(repo: Path) -> list[str]:
    return [
        line[len("worktree "):].replace("\\", "/")
        for line in worktree_list(repo).splitlines()
        if line.startswith("worktree ")
    ]


def test_allocate_path_is_absent_and_under_system_temp(repo):
    r, _ = repo
    path = WorktreeManager.allocate_path()
    assert not path.exists()
    resolved = path.resolve()
    assert Path(tempfile.gettempdir()).resolve() in resolved.parents
    assert r.resolve() not in resolved.parents
    assert "onedrive" not in [p.lower() for p in resolved.parts]


def test_allocate_path_gives_distinct_paths():
    assert WorktreeManager.allocate_path() != WorktreeManager.allocate_path()


def test_create_uses_the_allocated_path_and_git_reports_it(repo):
    from redrabbit import live

    r, sha = repo
    mgr = WorktreeManager()
    path = WorktreeManager.allocate_path()
    created = mgr.create(r, sha, path=path)
    try:
        assert created == path
        assert (path / "a.txt").read_bytes() == b"one\n"
        live.ensure_live_dir(r)
        live.register(r, "AC-5", path)
        recorded = live.entry_worktree(r, "AC-5")
        assert recorded is not None
        assert str(recorded).replace("\\", "/") in _listed_paths(r) or any(
            Path(p).resolve() == recorded.resolve() for p in _listed_paths(r)
        )
    finally:
        live.unregister(r, "AC-5")
        mgr.remove(path)


def test_create_applies_no_patch(repo):
    r, sha = repo
    mgr = WorktreeManager()
    path = mgr.create(r, sha)
    try:
        assert (path / "a.txt").read_bytes() == b"one\n"
    finally:
        mgr.remove(path)


def test_remove_success_leaves_no_path_and_no_listing(repo):
    r, sha = repo
    mgr = WorktreeManager()
    path = mgr.create(r, sha)
    mgr.apply(path, PATCH)
    mgr.remove(path)
    assert not path.exists()
    assert all(Path(p).resolve() != path.resolve() for p in _listed_paths(r))


def _hold_open(path: Path):
    """Make removal of ``path`` fail for real; return a callable that undoes it, or skip."""
    import os
    import stat
    import sys

    if sys.platform == "win32":
        handle = open(path / "a.txt", "rb")  # no FILE_SHARE_DELETE: git cannot delete it
        return handle.close
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        pytest.skip("running as root: a read-only directory does not stop root from deleting")
    parent = path.parent
    original = stat.S_IMODE(parent.stat().st_mode)
    parent.chmod(0o555)

    def restore() -> None:
        parent.chmod(original)

    return restore


def test_remove_failure_raises_and_keeps_the_live_entry(repo):
    from redrabbit import live

    r, sha = repo
    mgr = WorktreeManager()
    # A private parent folder, so the Linux variant never touches the shared temp dir.
    parent = Path(tempfile.mkdtemp(prefix="rr-test-wtparent-"))
    path = mgr.create(r, sha, path=parent / "wt")
    live.ensure_live_dir(r)
    live.register(r, "AC-45", path)
    release = _hold_open(path)
    try:
        try:
            with pytest.raises(WorktreeRemoveError):
                mgr.remove(path)
            # The caller unregisters only after remove() returns, so the entry stays.
            assert live.read_live(r).state == "live"
            assert live.entry_worktree(r, "AC-45") is not None
        finally:
            release()
        mgr.remove(path)
        assert not path.exists()
        assert live.unregister(r, "AC-45") is True
        assert live.read_live(r).state == "empty"
    finally:
        live.unregister(r, "AC-45")
        if path.exists():
            mgr.remove(path)
        remove_tree(parent)


def test_remove_unknown_repository_reports_cleanup_error(tmp_path, monkeypatch):
    from redrabbit import worktree

    path = tmp_path / "worktree"
    path.mkdir()
    denied = PermissionError("removal denied")

    def refuse(*args, **kwargs):
        raise denied

    mgr = WorktreeManager()
    mgr._active.add(path)
    with monkeypatch.context() as patch:
        patch.setattr(worktree.shutil, "rmtree", refuse)
        with pytest.raises(WorktreeRemoveError, match="removal denied") as exc:
            mgr.remove(path)
    assert exc.value.__cause__ is denied
    assert path.exists()
    assert path in mgr._active


def test_failed_create_preserves_git_error_when_cleanup_also_fails(tmp_path, monkeypatch):
    from redrabbit import worktree

    repo = tmp_path / "repo"
    repo.mkdir()
    path = tmp_path / "worktree"
    denied = PermissionError("cleanup denied")

    def fail_add(args, cwd):
        path.mkdir()
        return subprocess.CompletedProcess(args, 128, "", "original git add failure")

    def refuse(*args, **kwargs):
        raise denied

    monkeypatch.setattr(worktree, "_git", fail_add)
    monkeypatch.setattr(worktree.shutil, "rmtree", refuse)
    with pytest.raises(WorktreeRemoveError, match="cleanup denied") as exc:
        WorktreeManager().create(repo, "missing", path)
    assert isinstance(exc.value.__cause__, WorktreeError)
    assert "original git add failure" in str(exc.value.__cause__)
    assert exc.value.__context__ is denied


@pytest.mark.skipif(os.name != "nt", reason="requires Windows read-only attributes")
def test_remove_readonly_file_changes_only_the_failed_entry(tmp_path, monkeypatch):
    from redrabbit import worktree

    path = tmp_path / "worktree"
    nested = path / "nested"
    nested.mkdir(parents=True)
    readonly = nested / "readonly.txt"
    readonly.write_text("remove", encoding="utf-8")
    (nested / "normal.txt").write_text("remove", encoding="utf-8")
    readonly.chmod(stat.S_IREAD)
    mode = readonly.lstat().st_mode
    real_chmod = os.chmod
    calls = []

    def chmod(entry, new_mode):
        calls.append((Path(entry), new_mode))
        real_chmod(entry, new_mode)

    monkeypatch.setattr(worktree.os, "chmod", chmod)
    WorktreeManager().remove(path)
    assert not path.exists()
    assert calls == [(readonly, mode | stat.S_IWRITE)]


@pytest.mark.skipif(os.name != "nt", reason="requires Windows junctions")
@pytest.mark.parametrize("failed_entry", ["link", "link/readonly.txt", "outside", "root"])
def test_remove_retry_never_chmods_external_or_reparse_entries(tmp_path, monkeypatch, failed_entry):
    import _winapi
    from redrabbit import worktree

    external = tmp_path / "external"
    external.mkdir()
    payload = external / "readonly.txt"
    payload.write_text("keep", encoding="utf-8")
    payload.chmod(stat.S_IREAD)
    before = payload.lstat().st_mode
    path = tmp_path / "worktree"
    path.mkdir()
    link = path / "link"
    _winapi.CreateJunction(str(external), str(link))
    target = {"link": link, "link/readonly.txt": link / payload.name,
              "outside": payload, "root": path}[failed_entry]
    denied = PermissionError("removal denied")

    def rmtree(folder, *, onexc=None):
        if onexc is None:
            raise denied
        onexc(os.rmdir if target.is_dir() else os.unlink, str(target), denied)

    def chmod(*args, **kwargs):
        pytest.fail("removal must not chmod external or reparse entries")

    try:
        with monkeypatch.context() as patch:
            patch.setattr(worktree.shutil, "rmtree", rmtree)
            patch.setattr(worktree.os, "chmod", chmod)
            with pytest.raises(WorktreeRemoveError) as exc:
                WorktreeManager().remove(path)
        assert exc.value.__cause__ is denied
        assert payload.lstat().st_mode == before
        assert payload.read_text(encoding="utf-8") == "keep"
        assert link.is_junction()
    finally:
        os.rmdir(link)
        payload.chmod(stat.S_IREAD | stat.S_IWRITE)


@pytest.mark.skipif(os.name != "nt", reason="requires Windows read-only attributes")
def test_remove_readonly_hardlink_preserves_external_target(tmp_path, monkeypatch):
    from redrabbit import worktree

    outside = tmp_path / "outside.txt"
    outside.write_text("keep", encoding="utf-8")
    path = tmp_path / "worktree"
    path.mkdir()
    shared = path / "shared.txt"
    os.link(outside, shared)
    outside.chmod(stat.S_IREAD)
    mode = outside.lstat().st_mode

    def chmod(*args, **kwargs):
        pytest.fail("removal must not chmod an external hardlink")

    try:
        with monkeypatch.context() as patch:
            patch.setattr(worktree.os, "chmod", chmod)
            with pytest.raises(WorktreeRemoveError) as exc:
                WorktreeManager().remove(path)
        assert isinstance(exc.value.__cause__, PermissionError)
        assert outside.lstat().st_mode == mode
        assert outside.read_text(encoding="utf-8") == "keep"
    finally:
        outside.chmod(stat.S_IREAD | stat.S_IWRITE)
        shared.unlink()


@pytest.mark.skipif(os.name == "nt", reason="requires POSIX directory permissions")
@pytest.mark.parametrize("mode", [0, 0o500])
def test_remove_restricted_subtree_fails_cleanly_without_chmod(tmp_path, mode):
    if os.geteuid() == 0:
        pytest.skip("running as root: directory permissions do not prevent deletion")
    path = tmp_path / "worktree"
    restricted = path / "restricted"
    restricted.mkdir(parents=True)
    payload = restricted / "payload.txt"
    payload.write_text("keep", encoding="utf-8")
    payload_mode = stat.S_IMODE(payload.stat().st_mode)
    restricted.chmod(mode)
    mgr = WorktreeManager()
    mgr._active.add(path)
    try:
        with pytest.raises(WorktreeRemoveError):
            mgr.remove(path)
        assert path in mgr._active
        assert stat.S_IMODE(restricted.stat().st_mode) == mode
        restricted.chmod(0o700)
        assert payload.read_text(encoding="utf-8") == "keep"
        assert stat.S_IMODE(payload.stat().st_mode) == payload_mode
    finally:
        restricted.chmod(0o700)
        remove_tree(path)


@pytest.mark.skipif(os.name == "nt", reason="requires POSIX symlink permissions")
@pytest.mark.parametrize("top_level", [False, True])
def test_remove_symlink_preserves_external_permissions(tmp_path, top_level):
    external = tmp_path / "external"
    external.mkdir()
    payload = external / "payload.txt"
    payload.write_text("keep", encoding="utf-8")
    payload.chmod(0o400)
    external.chmod(0o500)
    path = tmp_path / "worktree"
    if top_level:
        path.symlink_to(external, target_is_directory=True)
    else:
        path.mkdir()
        (path / "directory-link").symlink_to(external, target_is_directory=True)
        (path / "file-link").symlink_to(payload)
    try:
        if top_level:
            with pytest.raises(WorktreeRemoveError):
                WorktreeManager().remove(path)
            assert path.is_symlink()
        else:
            WorktreeManager().remove(path)
            assert not path.exists()
        assert stat.S_IMODE(external.stat().st_mode) == 0o500
        assert stat.S_IMODE(payload.stat().st_mode) == 0o400
        assert payload.read_text(encoding="utf-8") == "keep"
    finally:
        external.chmod(0o700)
        payload.chmod(0o600)
        if path.is_symlink():
            path.unlink()
        elif path.exists():
            remove_tree(path)
