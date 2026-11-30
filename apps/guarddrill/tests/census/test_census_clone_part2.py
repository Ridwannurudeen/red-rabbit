"""Tests for clone.py part 2: quota, size cap, measure, zero-remote proof."""

from __future__ import annotations

import tempfile
from collections import namedtuple
from pathlib import Path

import pytest

from guarddrill.census import clone as cl
from guarddrill.census.gitenv import BoundedResult, Deadline, git_env, run_bounded

Usage = namedtuple("Usage", "total used free")


def _usage(free):
    return lambda _p: Usage(10**9, 10**9 - free, free)


def _dirs(root: Path) -> cl.CloneDirs:
    return cl.CloneDirs(
        clone=root / "C01-clone",
        hooks=root / "C01-hooks",
        cwd=root / "C01-cwd",
        home=root / "C01-home",
        tmp=root / "C01-tmp",
    )


@pytest.fixture
def root():
    with tempfile.TemporaryDirectory() as d:
        yield Path(d)


def _git(dirs, args):
    env = git_env(dirs.home, dirs.tmp)
    return run_bounded(["git", *args], dirs.clone, env, 60)


@pytest.fixture
def repo(root):
    dirs = _dirs(root)
    for p in (dirs.clone, dirs.home, dirs.tmp):
        p.mkdir(parents=True)
    assert _git(dirs, ["init"]).returncode == 0
    return dirs


# --- quota ---------------------------------------------------------------


def test_floor_constant():
    assert cl.QUOTA_FREE_FLOOR_BYTES == 1048576


def test_check_quota_room_and_no_room(root):
    assert cl.check_quota(root, usage_fn=_usage(cl.QUOTA_FREE_FLOOR_BYTES))
    assert not cl.check_quota(root, usage_fn=_usage(cl.QUOTA_FREE_FLOOR_BYTES - 1))


def test_check_quota_unmeasurable_is_false(root):
    def boom(_p):
        raise OSError("gone")

    assert cl.check_quota(root, usage_fn=boom) is False


def test_failure_reason_quota_first(root):
    low = _usage(10)
    ok = _usage(10**8)
    assert cl.failure_reason(root, "clone failed", low) == "quota exceeded"
    assert cl.failure_reason(root, "clone failed", ok) == "clone failed"


# --- measure and size cap -----------------------------------------------


def test_measure_sums_files_and_nests(root):
    (root / "a").mkdir()
    (root / "a" / "f1").write_bytes(b"x" * 100)
    (root / "f2").write_bytes(b"y" * 50)
    total = cl.measure(root, Deadline(30))
    assert total >= 150


def test_measure_does_not_follow_links(root):
    big = root / "big"
    big.mkdir()
    (big / "f").write_bytes(b"z" * 5000)
    scan = root / "scan"
    scan.mkdir()
    try:
        (scan / "lnk").symlink_to(big, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    assert cl.measure(scan, Deadline(30)) < 5000


def test_measure_deadline_maps_to_wall_clock(root):
    (root / "f").write_bytes(b"x")
    assert cl.enforce_size_cap(root, Deadline(0)) == "wall clock"


def test_size_cap_deletes_and_reports(root):
    clone = root / "c"
    clone.mkdir()
    (clone / "f").write_bytes(b"x" * 2000)
    assert cl.enforce_size_cap(clone, Deadline(30), cap=1000) == "size cap"
    assert not clone.exists()


def test_under_cap_keeps_clone(root):
    clone = root / "c"
    clone.mkdir()
    (clone / "f").write_bytes(b"x" * 10)
    assert cl.enforce_size_cap(clone, Deadline(30), cap=10**6) is None
    assert clone.exists()


# --- zero remotes, real git ---------------------------------------------


def test_fresh_repo_proves_zero_remotes(repo):
    assert cl.prove_zero_remotes(repo) is None


def test_remote_is_removed_then_proved(repo):
    assert _git(repo, ["remote", "add", "origin", "https://example.invalid/o/r"]).returncode == 0
    assert _git(repo, ["remote"]).stdout.strip() == "origin"
    assert cl.prove_zero_remotes(repo) is None
    assert _git(repo, ["remote"]).stdout.strip() == ""
    assert _git(repo, ["config", "--local", "--get-regexp", "^remote\\."]).stdout.strip() == ""


def test_several_remotes_all_removed(repo):
    for n in ("a", "b"):
        _git(repo, ["remote", "add", n, "https://example.invalid/o/" + n])
    assert cl.prove_zero_remotes(repo) is None
    assert _git(repo, ["remote"]).stdout.strip() == ""


def test_unremovable_remote_state(repo):
    class Stuck:
        def __call__(self, argv, cwd, env, timeout, **kw):
            if argv[:3] == ["git", "remote", "remove"]:
                return BoundedResult(0, "", "", False, False)
            if argv == ["git", "remote"]:
                return BoundedResult(0, "origin\n", "", False, False)
            return BoundedResult(1, "", "", False, False)

    assert cl.prove_zero_remotes(repo, run=Stuck()) == "remote state"


def test_config_only_remote_key_is_remote_state(repo):
    class ConfigLeft:
        def __call__(self, argv, cwd, env, timeout, **kw):
            if argv[:2] == ["git", "config"]:
                return BoundedResult(0, "remote.x.url https://e\n", "", False, False)
            return BoundedResult(0, "", "", False, False)

    assert cl.prove_zero_remotes(repo, run=ConfigLeft()) == "remote state"


def test_probe_failure_is_not_assumed_empty(repo):
    def failing(argv, cwd, env, timeout, **kw):
        return BoundedResult(128, "", "", False, False)

    assert cl.prove_zero_remotes(repo, run=failing) == "remote state"


def test_probe_timeout_is_remote_state(repo):
    def hang(argv, cwd, env, timeout, **kw):
        return BoundedResult(None, "", "", True, False)

    assert cl.prove_zero_remotes(repo, run=hang) == "remote state"
