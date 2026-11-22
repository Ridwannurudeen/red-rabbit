"""Tests for the planter strip module (test paths and repository hooks)."""

from __future__ import annotations

import os
import stat
import tempfile
from pathlib import Path

import pytest
from hypothesis import given, settings, strategies as st

from _gitutil import make_repo, remove_tree
from redrabbit.planter import strip as strip_mod
from redrabbit.planter.rules import is_test_path
from redrabbit.planter.strip import (
    StripError,
    StripReport,
    delete_repo_hooks,
    find_test_paths,
    strip_tree,
)
from redrabbit.worktree import WorktreeManager

SAMPLE_B_TESTS = [
    "tests/__init__.py",
    "tests/test_retry.py",
    "tests/test_props.py",
]
SAMPLE_B_WITNESSES = [
    ".kiro/red-rabbit/witnesses/test_w1.py",
    ".kiro/red-rabbit/witnesses/card_w1.json",
    ".kiro/red-rabbit/v2/witness_ac1.py",
]
SAMPLE_B_KEPT = [
    "retry/__init__.py",
    "retry/_core.py",
    ".kiro/specs/retry/requirements.md",
    ".kiro/agents/red-rabbit-reviewer.json",
    ".gitignore",
]


def _write_tree(root: Path, paths: list[str]) -> None:
    for p in paths:
        f = root / p
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("x = 1\n", encoding="utf-8")


def _present(root: Path) -> set[str]:
    out: set[str] = set()
    for dirpath, dirnames, filenames in os.walk(root):
        if Path(dirpath) == root and ".git" in dirnames:
            dirnames.remove(".git")
        for name in filenames:
            if Path(dirpath) == root and name == ".git":
                continue
            out.add(Path(dirpath, name).relative_to(root).as_posix())
    return out


@pytest.fixture
def plain(tmp_path):
    return tmp_path


def test_sample_b_layout_loses_tests_and_old_witnesses(plain):
    _write_tree(plain, SAMPLE_B_TESTS + SAMPLE_B_WITNESSES + SAMPLE_B_KEPT)
    report = strip_tree(plain)
    deleted = set(SAMPLE_B_TESTS + SAMPLE_B_WITNESSES)
    assert set(report.deleted_files) == deleted
    assert list(report.deleted_files) == sorted(report.deleted_files)
    assert report.deleted_hooks == ()
    assert report.deleted_count == len(report.deleted_files) + len(report.deleted_dirs)
    assert "tests/" in report.deleted_dirs
    assert _present(plain) == set(SAMPLE_B_KEPT)
    assert find_test_paths(plain) == []
    assert report.first(2) == (report.deleted_files + report.deleted_dirs)[:2]


def test_survivor_raises_strip_error(plain, monkeypatch):
    _write_tree(plain, ["src/a.py", "tests/test_a.py"])
    monkeypatch.setattr(strip_mod, "_remove_tree", lambda path: None)
    with pytest.raises(StripError, match="tests/"):
        strip_tree(plain)


def test_top_level_git_entry_is_skipped(plain):
    _write_tree(plain, [".git/tests/x.py", "src/a.py"])
    report = strip_tree(plain)
    assert report.deleted_files == ()
    assert (plain / ".git" / "tests" / "x.py").exists()


def test_read_only_files_are_deleted(plain):
    _write_tree(plain, ["src/a.py", "src/test_a.py", "tests/test_b.py"])
    for p in ("src/test_a.py", "tests/test_b.py"):
        os.chmod(plain / p, stat.S_IREAD)
    report = strip_tree(plain)
    assert set(report.deleted_files) == {"src/test_a.py", "tests/test_b.py"}
    assert _present(plain) == {"src/a.py"}


def test_links_are_not_followed(plain):
    outside = Path(tempfile.mkdtemp(prefix="rr-strip-outside-"))
    try:
        (outside / "keep.py").write_text("x = 1\n", encoding="utf-8")
        (plain / "src").mkdir()
        try:
            os.symlink(outside, plain / "src" / "link", target_is_directory=True)
            os.symlink(outside, plain / "tests", target_is_directory=True)
        except (OSError, NotImplementedError):
            pytest.skip("symbolic links are not available")
        report = strip_tree(plain)
        assert (outside / "keep.py").exists()
        assert "tests" in report.deleted_files
        assert not os.path.lexists(plain / "tests")
        assert os.path.islink(plain / "src" / "link")
    finally:
        remove_tree(outside)


def test_delete_repo_hooks_removes_marker_and_reports_it(plain):
    _write_tree(plain, [".kiro/hooks/marker.json", ".kiro/hooks/sub/x.json", "src/a.py"])
    deleted = delete_repo_hooks(plain)
    assert deleted == (".kiro/hooks/marker.json", ".kiro/hooks/sub/x.json")
    assert _present(plain) == {"src/a.py"}


def test_delete_repo_hooks_without_hooks_folder(plain):
    _write_tree(plain, ["src/a.py"])
    assert delete_repo_hooks(plain) == ()


def test_strip_report_defaults():
    r = StripReport(("a",), ("d/",), ())
    assert r.deleted_count == 2 and r.deleted_hooks == ()


# Feature: planter, Property 5: A witness writer's worktree holds no test path
# **Validates: Requirements 5.6, 5.7, 5.9**

_NAMES = [
    "tests", "src", "a", "b", "conftest.py", "test_x.py", "x_test.py", "mod.py",
    "red-rabbit", ".kiro", "fixtures", ".hypothesis", "data.txt", "hooks", "pkg",
]


@st.composite
def file_trees(draw):
    raw = draw(
        st.lists(
            st.lists(st.sampled_from(_NAMES), min_size=1, max_size=4),
            min_size=1,
            max_size=12,
        )
    )
    paths = {"/".join(parts) for parts in raw}
    # A path that is a folder of another path cannot also be a file.
    return sorted(p for p in paths if not any(o.startswith(p + "/") for o in paths))


def _check_strip(root: Path, paths: list[str]) -> None:
    report = strip_tree(root)
    assert find_test_paths(root) == []
    expected_gone = {p for p in paths if is_test_path(p)}
    assert set(report.deleted_files) == expected_gone
    assert _present(root) == set(paths) - expected_gone


@settings(max_examples=100, deadline=None)
@given(paths=file_trees())
def test_property_5_plain_folder(paths):
    root = Path(tempfile.mkdtemp(prefix="rr-strip-plain-"))
    try:
        _write_tree(root, paths)
        _check_strip(root, paths)
    finally:
        remove_tree(root)


@settings(max_examples=10, deadline=None)
@given(paths=file_trees())
def test_property_5_real_worktree(paths):
    repo, sha = make_repo({"README.md": "r\n", **{p: "x = 1\n" for p in paths}})
    manager = WorktreeManager()
    wt = None
    try:
        wt = manager.create(repo, sha)
        untracked = "zz-untracked/extra_test.py"
        _write_tree(wt, [untracked])
        all_paths = paths + ["README.md", untracked]
        _check_strip(wt, all_paths)
        scratch = wt / ".red-rabbit-scratch"
        scratch.mkdir()
        assert find_test_paths(wt) == []
    finally:
        if wt is not None:
            manager.remove(wt)
        remove_tree(repo)
