"""Regression tests for bounded, repository-scoped object reads."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from _report_g3 import OPS_PATH, ops_text
from _report_support import git_env, make_repo, run_git, temp_folder
from redrabbit import _guard
from redrabbit.report import gitblob


@pytest.fixture
def tmp():
    with temp_folder("rr-g3-git-") as path:
        yield path


@pytest.mark.parametrize("revision", ["HEAD", "main", "a" * 7, "a" * 40 + ".." + "b" * 40])
def test_gitblob_rejects_non_object_revisions(tmp, revision):
    repo = make_repo(tmp, {OPS_PATH: ops_text()})
    assert gitblob.read_blob(repo.path, revision, OPS_PATH) is None


@pytest.mark.parametrize("path", ["src/x\ny", "src/x\ry", "src/x\ty", "src/x\x7fy", "src/x:stream", "src/C:/x", "xa:/x"])
def test_gitblob_rejects_controls_and_colons(path):
    assert not gitblob.plain_relative_path(path)


def test_gitblob_rejects_trees_and_non_root_worktrees(tmp):
    repo = make_repo(tmp, {OPS_PATH: ops_text()})
    assert gitblob.read_blob(repo.path, repo.base_commit, "src") is None
    child = repo.path / "empty"
    child.mkdir()
    assert gitblob.read_blob(child, repo.base_commit, OPS_PATH) is None
    assert gitblob.read_blob(repo.path / ".git", repo.base_commit, OPS_PATH) is None


def test_gitblob_rejects_committed_symlink_mode(tmp):
    repo = make_repo(tmp, {OPS_PATH: ops_text()})
    oid = run_git(repo.path, "rev-parse", f"{repo.base_commit}:{OPS_PATH}").stdout.strip()
    run_git(repo.path, "update-index", "--add", "--cacheinfo", f"120000,{oid},link.py")
    run_git(repo.path, "commit", "-q", "-m", "link fixture")
    commit = run_git(repo.path, "rev-parse", "HEAD").stdout.strip()
    assert gitblob.read_blob(repo.path, commit, "link.py") is None


@pytest.mark.parametrize("variable", ["GIT_DIR", "GIT_OBJECT_DIRECTORY"])
def test_gitblob_environment_cannot_redirect_repository(tmp, variable):
    first = make_repo(tmp / "first", {OPS_PATH: "intended\n"})
    other = make_repo(tmp / "other", {OPS_PATH: "redirected\n"})
    env = git_env()
    env[variable] = str(other.path / ".git" / "objects" if variable == "GIT_OBJECT_DIRECTORY" else other.path / ".git")
    code = (
        "import json,sys; from redrabbit.report.gitblob import read_blob; "
        "print(json.dumps(read_blob(sys.argv[1],sys.argv[2],sys.argv[3])))"
    )
    done = subprocess.run(
        [sys.executable, "-B", "-c", code, str(first.path), other.base_commit, OPS_PATH],
        env=env, capture_output=True, text=True, check=True,
    )
    assert json.loads(done.stdout) is None


def test_gitblob_uses_guard_for_every_git_call(tmp, monkeypatch):
    repo = make_repo(tmp, {OPS_PATH: ops_text()})
    calls = []
    actual = _guard.run_git

    def guarded(args, *positional, **kwargs):
        calls.append((args, positional, kwargs))
        return actual(args, *positional, **kwargs)

    monkeypatch.setattr(_guard, "run_git", guarded)
    assert gitblob.read_blob(repo.path, repo.base_commit, OPS_PATH) == ops_text()
    assert calls
    assert not any(args[0] == "show" for args, _, _ in calls)
    for args, positional, kwargs in calls:
        assert positional == (str(repo.path.resolve()),)
        assert kwargs["timeout"] == gitblob.TIMEOUT_SECONDS
        expected_cap = gitblob.MAX_CHARS if args[:2] == ["cat-file", "blob"] else gitblob.MAX_METADATA_BYTES
        assert kwargs["max_output_bytes"] == expected_cap


def test_gitblob_checks_real_blob_size_before_content(tmp, monkeypatch):
    repo = make_repo(tmp, {OPS_PATH: b"x" * 4096})
    monkeypatch.setattr(gitblob, "MAX_CHARS", 128)
    commands = []
    actual = subprocess.Popen

    def observed(args, *positional, **kwargs):
        commands.append(args)
        return actual(args, *positional, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", observed)
    assert gitblob.read_blob(repo.path, repo.base_commit, OPS_PATH) is None
    assert any("cat-file" in args and "-s" in args for args in commands)
    assert not any("show" in args or "blob" in args or "-p" in args for args in commands)


def test_gitblob_missing_promisor_object_cannot_launch_uploadpack(tmp):
    repo = make_repo(tmp, {OPS_PATH: ops_text()})
    marker = tmp / "uploadpack-ran"
    script = tmp / "uploadpack.sh"
    script.write_text(f"#!/bin/sh\nprintf PWN > '{marker.as_posix()}'\nexit 1\n", encoding="utf-8")
    config = repo.path / ".git" / "config"
    with config.open("a", encoding="utf-8") as handle:
        handle.write(
            '\n[core]\nrepositoryformatversion = 1\n[extensions]\npartialClone = origin\n'
            '[remote "origin"]\npromisor = true\n'
            f'url = "{repo.path.as_posix()}"\nuploadpack = "sh {script.as_posix()}"\n'
        )
    assert gitblob.read_blob(repo.path, "1" * 40, OPS_PATH) is None
    assert not marker.exists()


def test_gitblob_checks_actual_blob_type_before_size_or_content(tmp, monkeypatch):
    repo = tmp / "typed"
    (repo / ".git").mkdir(parents=True)
    commit, blob = "a" * 40, "b" * 40
    calls = []

    def guarded(args, cwd=None, **kwargs):
        calls.append(args)
        if args == ["rev-parse", "--show-toplevel"]:
            stdout = str(repo)
        elif args == ["cat-file", "-t", commit]:
            stdout = "commit\n"
        elif args[0] == "ls-tree":
            stdout = f"100644 blob {blob}\tfile.py\0"
        elif args == ["cat-file", "-t", blob]:
            stdout = "tag\n"
        elif args == ["cat-file", "-s", blob]:
            stdout = "1\n"
        else:
            stdout = "peeled tag content"
        return subprocess.CompletedProcess(args, 0, stdout, "")

    monkeypatch.setattr(_guard, "run_git", guarded)
    assert gitblob.read_blob(repo, commit, "file.py") is None
    assert ["cat-file", "-t", blob] in calls
    assert ["cat-file", "-s", blob] not in calls
    assert ["cat-file", "blob", blob] not in calls


def test_gitblob_checks_git_marker_network_target_before_probing_it(tmp, monkeypatch):
    repo = tmp / "marker"
    repo.mkdir()
    inspected = []

    def reaches_network(path):
        inspected.append(Path(path))
        return Path(path) == repo / ".git"

    def exists(path):
        if path == repo / ".git":
            pytest.fail("followed the git marker before checking its network target")
        return False

    monkeypatch.setattr(_guard, "reaches_network", reaches_network)
    monkeypatch.setattr(Path, "exists", exists)
    assert gitblob.read_blob(repo, "a" * 40, "a.py") is None
    assert inspected == [repo, repo / ".git"]


@pytest.mark.parametrize("text,size", [("x" * 10, 10), ("x" * 11, 11), ("\u00e9" * 6, 12)])
def test_gitblob_read_protocol_caps_bytes_and_validates_the_commit_once(tmp, monkeypatch, text, size):
    repo = tmp / "protocol"
    (repo / ".git").mkdir(parents=True)
    commit, oid = "a" * 40, "b" * 40
    calls = []

    def guarded(args, cwd=None, **kwargs):
        calls.append(args)
        assert cwd == str(repo) and kwargs["timeout"] == gitblob.TIMEOUT_SECONDS
        if args == ["rev-parse", "--show-toplevel"]:
            stdout = str(repo)
        elif args == ["cat-file", "-t", commit]:
            stdout = "commit\n"
        elif args[0] == "ls-tree":
            assert args[3] == commit
            name = args[-1].removeprefix(":(literal)")
            stdout = f"100644 blob {oid}\t{name}\0"
        elif args == ["cat-file", "-t", oid]:
            stdout = "blob\n"
        elif args == ["cat-file", "-s", oid]:
            stdout = str(size) + "\n"
        else:
            assert args == ["cat-file", "blob", oid]
            assert calls[-2] == ["cat-file", "-s", oid]
            stdout = text
        return subprocess.CompletedProcess(args, 0, stdout, "")

    monkeypatch.setattr(_guard, "run_git", guarded)
    monkeypatch.setattr(gitblob, "MAX_CHARS", 10)
    reader = gitblob.BlobReader(repo, commit)
    assert reader("first.py") == (text if size <= 10 else None)
    assert reader("second.py") == (text if size <= 10 else None)
    assert calls.count(["cat-file", "-t", commit]) == 1
    assert calls.count(["cat-file", "blob", oid]) == (2 if size <= 10 else 0)
