"""Path regressions: every path the checks resolve is the one git opens, or git never starts; includes git follows are bounded."""

from __future__ import annotations

import os
import subprocess

import pytest

from _report_g3 import OPS_PATH, ops_text
from _report_support import make_repo, run_git, temp_folder
from redrabbit import _guard
from redrabbit.report import gitblob
from test_report_g3_include_fixes import (FLOODS, NETWORK_INCLUDE, SLACK, TIMEOUT, _append_config, _capture,
                                          _default, _no_git, _spot, _spot_published, _timed, _trusted_read)

PLACELESS = {"drive-relative": "{drive}evil", "root-relative slash": "/evil", "root-relative backslash": "\\evil"}
windows_only = pytest.mark.skipif(os.name != "nt", reason="drive-relative and driveless paths are Windows forms")
ROUTES = {"capture": _capture, "default": _default}


@pytest.fixture
def tmp():
    with temp_folder("rr-g3-path-") as path:
        yield path


def _form(repo, form):
    return PLACELESS[form].format(drive=os.path.splitdrive(str(repo.path))[0])


def _escaped(value):
    """``value`` written as a config value: git reads a backslash as an escape."""
    return value.replace("\\", "\\\\")


def _refused_before_git(monkeypatch, route, repo):
    _no_git(monkeypatch)
    done = ROUTES[route](repo, 5)
    assert isinstance(done, _guard.GitRefused), done
    assert done.returncode == 128 and done.stdout == ""
    return done.stderr


def _placeless_refused(monkeypatch, route, repo):
    """The capture path refuses a gitfile or a missing git dir file for its own reasons before it reads them."""
    stderr = _refused_before_git(monkeypatch, route, repo)
    assert route == "capture" or "depends on the current drive or folder" in stderr, stderr


@windows_only
@pytest.mark.parametrize("form", sorted(PLACELESS))
@pytest.mark.parametrize("route", sorted(ROUTES))
def test_a_worktree_that_depends_on_the_current_drive_or_folder_is_refused(tmp, monkeypatch, route, form):
    repo = make_repo(tmp, {OPS_PATH: ops_text()})
    _append_config(repo, f"[core]\n\tworktree = {_escaped(_form(repo, form))}\n")
    if route == "capture":
        _trusted_read(monkeypatch, repo.path, repo.base_commit, repo.path / ".git")
        return
    assert "depends on the current drive or folder" in _refused_before_git(monkeypatch, route, repo)


def test_a_relative_worktree_is_walked_where_git_puts_it(tmp, monkeypatch):
    """Git resolves a relative ``core.worktree`` of the repository config against the git dir, as the checks do."""
    repo = make_repo(tmp, {OPS_PATH: ops_text()})
    (repo.path / ".git/lnk").mkdir()
    _append_config(repo, "[core]\n\tworktree = lnk\n")
    top = run_git(repo.path, "rev-parse", "--show-toplevel").stdout.strip()
    assert os.path.normcase(os.path.abspath(top)) == os.path.normcase(str(repo.path / ".git/lnk"))
    walked = []
    real = _guard.reaches_network

    def spy(path):
        walked.append(os.path.normcase(os.path.abspath(path)))
        return real(path)

    monkeypatch.setattr(_guard, "reaches_network", spy)
    assert _guard.repo_network_problem(str(repo.path)) is None
    assert os.path.normcase(str(repo.path / ".git/lnk")) in walked, walked


def _gitfile(repo, value):
    git_dir = repo.path.parent / "moved.git"
    (repo.path / ".git").rename(git_dir)
    (repo.path / ".git").write_text(f"gitdir: {value}\n", encoding="ascii", newline="\n")


@windows_only
@pytest.mark.parametrize("form", sorted(PLACELESS))
@pytest.mark.parametrize("place", ["gitfile", "commondir", "worktrees gitdir"])
@pytest.mark.parametrize("route", sorted(ROUTES))
def test_a_git_dir_path_that_depends_on_the_current_drive_or_folder_is_refused(tmp, monkeypatch, route, place, form):
    repo = make_repo(tmp, {OPS_PATH: ops_text()})
    value = _form(repo, form)
    if place == "gitfile":
        _gitfile(repo, value)
    elif place == "commondir":
        (repo.path / ".git/commondir").write_text(value + "\n", encoding="ascii", newline="\n")
    else:
        (repo.path / ".git/worktrees/x").mkdir(parents=True)
        (repo.path / ".git/worktrees/x/gitdir").write_text(value + "\n", encoding="ascii", newline="\n")
    if (route, place) == ("capture", "worktrees gitdir"):
        _trusted_read(monkeypatch, repo.path, repo.base_commit, repo.path / ".git")
        return
    _placeless_refused(monkeypatch, route, repo)


@windows_only
@pytest.mark.parametrize("form", sorted(PLACELESS))
def test_a_git_dir_variable_that_depends_on_the_current_drive_or_folder_is_refused(tmp, monkeypatch, form):
    repo = make_repo(tmp, {OPS_PATH: ops_text()})
    monkeypatch.setenv("GIT_DIR", _form(repo, form))
    assert "depends on the current drive or folder" in _refused_before_git(monkeypatch, "default", repo)


def _remotes():
    found = ["../elsewhere.git", "elsewhere.git", "./x"]
    if os.name == "nt":
        found += ["C:elsewhere.git", "/elsewhere.git", "\\elsewhere.git", "file:///elsewhere.git"]
    return found


@pytest.mark.parametrize("url", _remotes())
def test_a_remote_path_git_would_resolve_in_its_own_empty_folder_is_refused(monkeypatch, url):
    """A transport call runs git in a fresh empty folder, so a relative remote names a file there, not here."""
    _no_git(monkeypatch)
    done = _guard.run_git(["ls-remote", "--", url], transport=True, timeout=5)
    assert isinstance(done, _guard.GitRefused), done
    assert "not an absolute path" in done.stderr or "depends on the current drive or folder" in done.stderr


def _include_tree(repo, width, depth):
    """``depth`` files, each including the next ``width`` times: git opens ``width + width**2 + ...`` files."""
    for level in range(depth):
        body = "".join(f"[include]\n\tpath = f{level + 1}.cfg\n" for _ in range(width)) if level + 1 < depth else ""
        (repo.path / f".git/f{level}.cfg").write_text(body + "[user]\n\tname = x\n", encoding="ascii", newline="\n")
    _append_config(repo, "[include]\n\tpath = f0.cfg\n")


@pytest.mark.parametrize("route", sorted(ROUTES))
def test_includes_git_would_follow_past_the_limit_are_refused(tmp, monkeypatch, route):
    repo = make_repo(tmp, {OPS_PATH: ops_text()})
    _include_tree(repo, 6, 4)
    if route == "capture":
        _trusted_read(monkeypatch, repo.path, repo.base_commit, repo.path / ".git", TIMEOUT)
        return
    outcome, elapsed = _timed(lambda: _refused_before_git(monkeypatch, route, repo))
    assert f"more than {_guard.MAX_GIT_INCLUDES} includes" in outcome
    assert elapsed <= TIMEOUT + SLACK


@pytest.mark.parametrize("route", sorted(ROUTES))
def test_one_include_line_repeated_past_the_limit_is_refused(tmp, monkeypatch, route):
    repo = make_repo(tmp, {OPS_PATH: ops_text()})
    (repo.path / ".git/one.cfg").write_text("[user]\n\tname = x\n", encoding="ascii", newline="\n")
    _append_config(repo, "[include]\n" + "\tpath = one.cfg\n" * (_guard.MAX_GIT_INCLUDES + 1))
    if route == "capture":
        _trusted_read(monkeypatch, repo.path, repo.base_commit, repo.path / ".git")
        return
    assert f"more than {_guard.MAX_GIT_INCLUDES} includes" in _refused_before_git(monkeypatch, route, repo)


def test_includes_up_to_the_limit_stay_readable(tmp):
    repo = make_repo(tmp, {OPS_PATH: ops_text()})
    _include_tree(repo, 3, 4)
    assert gitblob.read_blob(repo.path, repo.base_commit, OPS_PATH) == ops_text()
    assert _default(repo, 30).stdout == "commit\n"


def test_the_junction_include_flood_cannot_hold_spot_near_the_default_blob_timeout(tmp, monkeypatch, capsys):
    """Git's own lookups of thousands of includes, not the checks, made ``--spot`` take most of its timeout."""
    repo = FLOODS["junction alias flood"](tmp, network=False)
    code, elapsed, out = _spot(tmp, repo, monkeypatch)
    assert elapsed <= TIMEOUT + SLACK, f"{elapsed:.2f}s"
    _spot_published(code, out, capsys)


def test_a_network_include_is_still_named(tmp, monkeypatch):
    repo = make_repo(tmp, {OPS_PATH: ops_text()})
    (repo.path / ".git/net.cfg").write_text(NETWORK_INCLUDE, encoding="ascii", newline="\n")
    _append_config(repo, "[include]\n\tpath = net.cfg\n")
    _trusted_read(monkeypatch, repo.path, repo.base_commit, repo.path / ".git")
    assert "network or device path" in _refused_before_git(monkeypatch, "default", repo)
