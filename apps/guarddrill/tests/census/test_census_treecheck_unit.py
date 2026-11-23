"""Unit tests for guarddrill.census.treecheck (no real git)."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from guarddrill.census import (
    CENSUS_MAX_COMPONENT_BYTES,
    CENSUS_MAX_PATH_BYTES,
    CENSUS_MAX_TREE_BYTES,
    CENSUS_MAX_TREE_DEPTH,
    CENSUS_MAX_TREE_ENTRIES,
)
from guarddrill.census import treecheck as tc
from guarddrill.census.gitenv import BoundedResult, Deadline


def blob(path: bytes, size: int = 1, mode: str = "100644") -> tc.TreeEntry:
    return tc.TreeEntry(mode, "blob", size, path)


def test_parse_ls_tree():
    sha = "a" * 40
    raw = (
        f"100644 blob {sha}      12\tsrc/a b.py".encode() + b"\0"
        + f"100755 blob {sha}       3\trun.sh".encode() + b"\0"
        + f"160000 commit {sha}       -\tsub".encode() + b"\0"
    )
    got = tc.parse_ls_tree(raw)
    assert got == [
        tc.TreeEntry("100644", "blob", 12, b"src/a b.py"),
        tc.TreeEntry("100755", "blob", 3, b"run.sh"),
        tc.TreeEntry("160000", "commit", -1, b"sub"),
    ]
    assert tc.parse_ls_tree(b"") == []
    with pytest.raises(ValueError):
        tc.parse_ls_tree(b"garbage\0")


def test_validate_accepts_plain_tree():
    assert tc.validate([blob(b"a.py"), blob(b"d/e/f.txt", mode="100755")]) is None
    assert tc.validate([]) is None


@pytest.mark.parametrize(
    "path",
    [
        b"a\\b", b"a:b", b"a\x01b", b"a\x7fb", b"a//b", b"", b".", b"..", b"a/../b",
        b".git", b"x/.GIT", b".Git/config", b"a.", b"a ", b"CON", b"nul.txt",
        b"dir/Com1.tar.gz", b"lpt9", b"\xff\xfe",
    ],
)
def test_validate_rejects_bad_names(path):
    assert tc.validate([blob(path)]) is not None


@pytest.mark.parametrize("mode", ["120000", "160000", "100664", "000000"])
def test_validate_rejects_modes(mode):
    assert tc.validate([blob(b"a", mode=mode)]) is not None


def test_validate_accepts_dir_mode():
    assert tc.validate([tc.TreeEntry("040000", "tree", -1, b"d")]) is None


def test_validate_bounds():
    assert tc.validate([blob(b"a")] * (CENSUS_MAX_TREE_ENTRIES + 1)) is not None
    assert tc.validate([blob(b"a")] * CENSUS_MAX_TREE_ENTRIES) is None
    deep = b"/".join([b"d"] * CENSUS_MAX_TREE_DEPTH)
    assert tc.validate([blob(deep)]) is None
    assert tc.validate([blob(deep + b"/d")]) is not None
    assert tc.validate([blob(b"a" * CENSUS_MAX_COMPONENT_BYTES)]) is None
    assert tc.validate([blob(b"a" * (CENSUS_MAX_COMPONENT_BYTES + 1))]) is not None
    long_path = b"/".join([b"a" * 100] * 11)
    assert len(long_path) > CENSUS_MAX_PATH_BYTES
    assert tc.validate([blob(long_path)]) is not None
    half = CENSUS_MAX_TREE_BYTES // 2
    assert tc.validate([blob(b"a", half), blob(b"b", half)]) is None
    assert tc.validate([blob(b"a", half), blob(b"b", half + 1)]) is not None


def test_check_object_store(tmp_path):
    obj = tmp_path / ".git" / "objects"
    (obj / "info").mkdir(parents=True)
    (obj / "ab").mkdir()
    (obj / "ab" / "cd").write_bytes(b"x")
    assert tc.check_object_store(tmp_path, Deadline(5)) is None

    link = obj / "ab" / "link"
    try:
        os.link(obj / "ab" / "cd", link)
    except OSError:
        pytest.skip("hard links unavailable")
    assert tc.check_object_store(tmp_path, Deadline(5)) is not None
    link.unlink()

    for name in ("alternates", "http-alternates"):
        f = obj / "info" / name
        f.write_bytes(b"/x")
        assert tc.check_object_store(tmp_path, Deadline(5)) is not None
        f.unlink()

    assert tc.check_object_store(tmp_path, Deadline(-1)) is not None


def _dirs(tmp_path):
    return SimpleNamespace(clone=tmp_path, home=tmp_path, tmp=tmp_path)


def _runner(stdout, returncode=0, timed_out=False):
    def run(argv, cwd, env, timeout, **kw):
        assert argv[:2] == ["git", "ls-tree"] and "-z" in argv and "-l" in argv
        return BoundedResult(returncode, stdout, "", timed_out, False)

    return run


def test_validate_tree(tmp_path):
    entry = SimpleNamespace(sha="b" * 40)
    good = f"100644 blob {'a' * 40}       1\tok.txt\0"
    bad = f"120000 blob {'a' * 40}       1\tlink\0"
    assert tc.validate_tree(entry, _dirs(tmp_path), _runner(good), Deadline(5))
    assert not tc.validate_tree(entry, _dirs(tmp_path), _runner(bad), Deadline(5))
    assert not tc.validate_tree(entry, _dirs(tmp_path), _runner(good, 1), Deadline(5))
    assert not tc.validate_tree(entry, _dirs(tmp_path), _runner(good, None, True), Deadline(5))
    assert not tc.validate_tree(entry, _dirs(tmp_path), _runner("not a listing"), Deadline(5))
    # replacement character from a non-UTF-8 name is rejected
    repl = f"100644 blob {'a' * 40}       1\tb\ufffdd\0"
    assert not tc.validate_tree(entry, _dirs(tmp_path), _runner(repl), Deadline(5))
