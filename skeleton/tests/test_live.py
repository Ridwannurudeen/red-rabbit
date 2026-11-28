"""Tests for redrabbit.live: the list API and the ``live list|remove`` commands."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from _gitutil import git, make_repo, remove_tree
from redrabbit import _guard, kirohook, live
from redrabbit.live import LiveListError

SKELETON_DIR = Path(__file__).resolve().parent.parent


@pytest.fixture
def repo():
    path, _sha = make_repo({"a.txt": "one\n"})
    live.ensure_live_dir(path)
    yield path
    remove_tree(path)


def _cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "redrabbit", *args],
        cwd=str(SKELETON_DIR),
        capture_output=True,
        encoding="utf-8",
        errors="replace",
    )


# --- live_dir ---------------------------------------------------------------


def test_live_dir_same_from_main_and_linked_worktree(repo, tmp_path):
    linked = Path(os.path.realpath(tmp_path)) / "linked"
    git(repo, "worktree", "add", "--detach", str(linked))
    try:
        assert live.live_dir(repo) == live.live_dir(linked)
        assert live.live_dir(repo).is_absolute()
    finally:
        git(repo, "worktree", "remove", "--force", str(linked))


# --- register / unregister -------------------------------------------------


def test_register_writes_json_entry(repo):
    path = live.register(repo, "r1", repo / "wt")
    assert path.name == "r1.live"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["id"] == "r1"
    assert data["worktree"] == str(repo / "wt")
    assert data["pid"] == os.getpid()
    assert isinstance(data["time"], str) and data["time"]


@pytest.mark.parametrize("tamper", [
    "launcher-17", "launcher-wrapped-17", "guard", "hook", "missing-guard",
    "missing-hook", "missing-launcher", "missing-manifest", "bad-manifest",
    "launcher-proof-writer", "interpreter-redirect", "record-points-at-a-copy",
])
def test_register_refuses_tampered_portable_install(repo, tmp_path, monkeypatch, tamper):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "profile"))
    guard = repo / kirohook.PORTABLE_GUARD
    guard.parent.mkdir(parents=True)
    shutil.copyfile(_guard.__file__, guard)
    kirohook.write_portable(repo)
    launcher = live.live_dir(repo).parent / ("python.cmd" if sys.platform == "win32" else "python3")
    if tamper.startswith("launcher-"):
        status = -4294967279 if tamper == "launcher-wrapped-17" else 17
        text = f"@exit /b {status}\n" if sys.platform == "win32" else f"#!/bin/sh\nexit {status}\n"
        launcher.write_text(text, encoding="utf-8")
    elif tamper == "guard":
        guard.write_text("import sys\nsys.exit(17)\n", encoding="utf-8")
    elif tamper == "hook":
        (repo / kirohook.HOOK_FILE).write_text('{"hooks": []}', encoding="utf-8")
    elif tamper == "missing-guard":
        guard.unlink()
    elif tamper == "missing-hook":
        (repo / kirohook.HOOK_FILE).unlink()
    elif tamper == "missing-launcher":
        launcher.unlink()
    elif tamper == "launcher-proof-writer":
        # A stub that copies the nonce into the proof file would pass at call time.
        stub = tmp_path / "stub.py"
        stub.write_text("import sys\na = sys.argv\nopen(a[a.index('--proof') + 1], 'x').write("
                        "a[a.index('--nonce') + 1] + '\\n')\nsys.exit(17)\n", encoding="utf-8")
        launcher.write_text(launcher.read_text(encoding="utf-8").replace(" %*", f" {stub} %*")
                            .replace('"$@"', f'{stub} "$@"'), encoding="utf-8")
    elif tamper == "interpreter-redirect":
        other = tmp_path / ("other-python.exe" if sys.platform == "win32" else "other-python")
        shutil.copyfile(sys.executable, other)
        text = launcher.read_text(encoding="utf-8")
        launcher.write_text(text.replace(text.split(" ", 1)[0], "@" + str(other)) if sys.platform == "win32"
                            else f'#!/bin/sh\nexec {other} "$@"\n', encoding="utf-8")
    elif tamper == "record-points-at-a-copy":
        copy = repo / "copy_guard.py"
        shutil.copyfile(guard, copy)
        guard.write_text("import sys\nsys.exit(17)\n", encoding="utf-8")
        manifest = kirohook._integrity_record(repo)
        data = json.loads(manifest.read_text(encoding="utf-8"))
        data["guard"] = "copy_guard.py"
        manifest.write_text(json.dumps(data), encoding="utf-8")
    else:
        manifest = kirohook._integrity_record(repo)
        assert not manifest.is_relative_to(repo)
        if tamper == "missing-manifest":
            manifest.unlink()
        else:
            manifest.write_text("{broken", encoding="utf-8")
    with pytest.raises(LiveListError, match="integrity"):
        live.register(repo, "r1", repo / "wt")
    assert live.read_live(repo) == ("empty", [])


def test_register_refuses_a_listed_linked_worktree_of_an_untampered_portable_install(repo, tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "profile"))
    guard = repo / kirohook.PORTABLE_GUARD
    guard.parent.mkdir(parents=True)
    shutil.copyfile(_guard.__file__, guard)
    kirohook.write_portable(repo)
    linked = tmp_path / "linked"
    git(repo, "worktree", "add", "--detach", str(linked))
    try:
        assert str(linked.resolve().as_posix()) in git(repo, "worktree", "list", "--porcelain").stdout
        with pytest.raises(LiveListError, match="integrity"):
            live.register(linked, "r1", linked)
        assert live.read_live(repo) == ("empty", [])
        assert not list(linked.rglob("*.live"))
        assert live.register(repo, "r1", linked).is_file()
    finally:
        git(repo, "worktree", "remove", "--force", str(linked))


def _install_portable(repo: Path) -> None:
    guard = repo / kirohook.PORTABLE_GUARD
    guard.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(_guard.__file__, guard)
    kirohook.write_portable(repo)
    live.ensure_live_dir(repo)


def _dir_link(target: Path, link: Path) -> None:
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


@pytest.mark.parametrize("indirection", [
    "commondir", "commondir-to-a-plain-repo", "plain-repo-commondir-into-an-install", "gitfile",
    "dot-git-link", "live-folder-link", "alternates", "core-worktree", *kirohook.GIT_REDIRECT_ENV,
])
def test_register_refuses_git_indirection_of_a_portable_install(repo, tmp_path, monkeypatch, indirection):
    """Git must never pick a live folder other than the one the portable hook reads."""
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "profile"))
    other, _sha = make_repo({"b.txt": "b\n"})
    moved = tmp_path / "moved"
    link = None
    try:
        live.ensure_live_dir(other)
        if indirection != "commondir-to-a-plain-repo":
            _install_portable(other)
        if indirection != "plain-repo-commondir-into-an-install":
            _install_portable(repo)
        if indirection.startswith(("commondir", "plain-repo")):
            (repo / ".git" / "commondir").write_text(str((other / ".git").resolve()) + "\n", encoding="utf-8")
            assert live.live_dir(repo) == live.live_dir(other)
        elif indirection == "gitfile":
            (repo / ".git").rename(moved)
            (repo / ".git").write_text(f"gitdir: {moved}\n", encoding="utf-8")
        elif indirection == "dot-git-link":
            (repo / ".git").rename(moved)
            link = repo / ".git"
            _dir_link(moved, link)
        elif indirection == "live-folder-link":
            folder = repo / ".git" / "red-rabbit" / "live"
            folder.rename(moved)
            link = folder
            _dir_link(moved, link)
        elif indirection == "alternates":
            (repo / ".git" / "objects" / "info").mkdir(parents=True, exist_ok=True)
            (repo / ".git" / "objects" / "info" / "alternates").write_text(
                str(other / ".git" / "objects") + "\n", encoding="utf-8")
        elif indirection == "core-worktree":
            git(repo, "config", "core.worktree", str(other))
        else:
            monkeypatch.setenv(indirection, str(other / ".git"))
        with pytest.raises(LiveListError, match="integrity"):
            live.register(repo, "r1", repo)
        monkeypatch.delenv(indirection, raising=False)
        for folder in (repo, other, tmp_path):
            assert not list(folder.rglob("*.live")), folder
    finally:
        if link is not None:
            os.rmdir(link) if sys.platform == "win32" else link.unlink()
            moved.rename(link)
        elif indirection == "gitfile":
            (repo / ".git").unlink()
            moved.rename(repo / ".git")
        remove_tree(other)


def test_register_writes_where_the_portable_hook_reads(repo, tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "profile"))
    _install_portable(repo)
    path = live.register(repo, "r1", repo)
    assert path.parent == repo.resolve() / ".git" / "red-rabbit" / "live"
    assert live.read_live(repo) == ("live", ["r1.live"])


def test_register_twice_raises_and_keeps_first_file(repo):
    path = live.register(repo, "r1", "first")
    before = path.read_bytes()
    with pytest.raises(LiveListError):
        live.register(repo, "r1", "second")
    assert path.read_bytes() == before


def test_unregister_removes_only_named_file(repo):
    live.register(repo, "a", "x")
    live.register(repo, "b", "y")
    assert live.unregister(repo, "a") is True
    assert live.unregister(repo, "a") is False
    assert live.read_live(repo) == ("live", ["b.live"])


@pytest.mark.parametrize(
    "bad", ["a/b", "a\\b", "a*", "a?", "..", "a..b/c", ".hidden", "has space", "", "-x"]
)
def test_bad_ids_raise(repo, bad):
    with pytest.raises(LiveListError):
        live.register(repo, bad, "x")
    with pytest.raises(LiveListError):
        live.unregister(repo, bad)
    assert live.read_live(repo) == ("empty", [])


def test_bad_id_with_dots_inside_is_accepted(repo):
    live.register(repo, "a..b", "x")  # ".." inside a valid id is only a name
    assert live.unregister(repo, "a..b") is True


# --- read_live --------------------------------------------------------------


def test_read_live_empty(repo):
    assert live.read_live(repo) == ("empty", [])


def test_read_live_stray_file_and_subfolder_count_as_live(repo):
    folder = live.live_dir(repo)
    (folder / "stray.txt").write_text("x", encoding="utf-8")
    assert live.read_live(repo).state == "live"
    (folder / "stray.txt").unlink()
    (folder / "sub").mkdir()
    assert live.read_live(repo) == ("live", ["sub"])


def test_read_live_unreadable_when_folder_missing(repo):
    folder = live.live_dir(repo)
    folder.rmdir()
    assert live.read_live(repo).state == "unreadable"


def test_read_live_unreadable_when_folder_is_a_file(repo):
    folder = live.live_dir(repo)
    folder.rmdir()
    folder.write_text("not a folder", encoding="utf-8")
    assert live.read_live(repo).state == "unreadable"


@pytest.mark.skipif(
    sys.platform == "win32" or (hasattr(os, "geteuid") and os.geteuid() == 0),
    reason="mode-000 folders need POSIX permissions and a non-root user",
)
def test_read_live_unreadable_when_mode_000(repo):
    folder = live.live_dir(repo)
    folder.chmod(0)
    try:
        assert live.read_live(repo).state == "unreadable"
    finally:
        folder.chmod(0o755)


def test_read_live_unreadable_outside_a_repo(tmp_path):
    assert live.read_live(tmp_path / "nothing").state == "unreadable"


# --- baseline ---------------------------------------------------------------


def test_snapshot_baseline_lists_tips_beside_live_folder(repo):
    first = git(repo, "rev-parse", "HEAD").stdout.strip()
    git(repo, "tag", "t1")
    (repo / "a.txt").write_text("two\n", encoding="utf-8")
    git(repo, "commit", "-qam", "second")
    second = git(repo, "rev-parse", "HEAD").stdout.strip()
    (repo / "a.txt").write_text("three\n", encoding="utf-8")
    git(repo, "stash")
    stash = git(repo, "rev-parse", "refs/stash").stdout.strip()
    stash_index = git(repo, "rev-parse", "refs/stash^2").stdout.strip()
    linked = repo.parent / (repo.name + "-linked")
    git(repo, "worktree", "add", "--detach", str(linked), first)
    try:
        live.snapshot_baseline(repo)
    finally:
        git(repo, "worktree", "remove", "--force", str(linked))

    baseline = live.live_dir(repo).parent / "baseline.json"
    assert baseline.parent == live.live_dir(repo).parent
    assert baseline.parent != live.live_dir(repo)
    tips = json.loads(baseline.read_text(encoding="utf-8"))["tips"]
    for sha in (first, second, stash, stash_index):
        assert sha in tips
    assert live.read_live(repo) == ("empty", [])
    live.clear_baseline(repo)
    assert not baseline.exists()
    live.clear_baseline(repo)  # absent: no error


def test_snapshot_baseline_does_nothing_while_live(repo):
    live.register(repo, "r1", "x")
    live.snapshot_baseline(repo)
    assert not (live.live_dir(repo).parent / "baseline.json").exists()


# --- live_rabbit ------------------------------------------------------------


def test_live_rabbit_unregisters_on_clean_exit(repo):
    with live.live_rabbit(repo, "r1", "wt") as path:
        assert path.exists()
        assert live.read_live(repo) == ("live", ["r1.live"])
    assert live.read_live(repo) == ("empty", [])


def test_live_rabbit_keeps_entry_when_body_raises(repo):
    with pytest.raises(RuntimeError):
        with live.live_rabbit(repo, "r1", "wt"):
            raise RuntimeError("boom")
    assert live.read_live(repo) == ("live", ["r1.live"])


def test_entry_worktree(repo):
    live.register(repo, "r1", repo / "wt")
    assert live.entry_worktree(repo, "r1") == repo / "wt"
    assert live.entry_worktree(repo, "missing") is None
    (live.live_dir(repo) / "bad.live").write_text("{not json", encoding="utf-8")
    assert live.entry_worktree(repo, "bad") is None


# --- live list / live remove -----------------------------------------------


def test_cli_list_prints_entry_names(repo):
    live.register(repo, "r1", "x")
    live.register(repo, "r2", "y")
    proc = _cli("live", "list", str(repo))
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.split() == ["r1", "r2"]


def test_cli_remove_removes_one_entry(repo):
    live.register(repo, "r1", str(repo / "gone"))
    live.register(repo, "r2", str(repo / "gone2"))
    proc = _cli("live", "remove", str(repo), "r1")
    assert proc.returncode == 0, proc.stderr
    assert live.read_live(repo) == ("live", ["r2.live"])


@pytest.mark.parametrize("bad", ["*", "a/b", ".x", "a.live"])
def test_cli_remove_rejects_bad_ids(repo, bad):
    live.register(repo, "a", str(repo / "gone"))
    live.register(repo, "b", str(repo / "gone"))
    proc = _cli("live", "remove", str(repo), bad)
    assert proc.returncode != 0
    assert live.read_live(repo) == ("live", ["a.live", "b.live"])


def test_cli_remove_refuses_while_worktree_exists(repo):
    linked = repo.parent / (repo.name + "-wt")
    git(repo, "worktree", "add", "--detach", str(linked))
    try:
        live.register(repo, "r1", linked)
        proc = _cli("live", "remove", str(repo), "r1")
        assert proc.returncode != 0
        assert str(linked) in proc.stderr
        assert live.read_live(repo) == ("live", ["r1.live"])
    finally:
        git(repo, "worktree", "remove", "--force", str(linked))
    proc = _cli("live", "remove", str(repo), "r1")
    assert proc.returncode == 0, proc.stderr
    assert live.read_live(repo) == ("empty", [])


def test_cli_remove_refuses_unreadable_entry(repo):
    (live.live_dir(repo) / "bad.live").write_text("{not json", encoding="utf-8")
    proc = _cli("live", "remove", str(repo), "bad")
    assert proc.returncode != 0
    assert live.read_live(repo) == ("live", ["bad.live"])
