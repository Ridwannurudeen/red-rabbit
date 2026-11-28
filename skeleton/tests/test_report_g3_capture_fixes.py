"""Regressions for the opt-in isolated, bounded Git object capture path."""

from __future__ import annotations

import os
import subprocess
import sys
import time

import pytest

from _report_support import make_repo, run_git, temp_folder
from redrabbit import _guard
from redrabbit.report import gitblob


@pytest.fixture
def tmp():
    with temp_folder("rr-g3-capture-") as path:
        yield path


@pytest.mark.parametrize("binary", [False, True])
def test_bounded_capture_counts_raw_bytes_before_decoding(tmp, binary):
    raw = b"a\r\n\xffb"
    repo = make_repo(tmp, {"file.py": raw})
    oid = run_git(repo.path, "rev-parse", f"{repo.base_commit}:file.py").stdout.strip()
    done = _guard.run_git(["cat-file", "blob", oid], str(repo.path), binary=binary,
                          timeout=2, max_output_bytes=len(raw))
    assert done.returncode == 0
    assert done.stdout == (raw if binary else raw.decode("utf-8", "replace"))


@pytest.mark.parametrize("cap", [0, 1, 128])
def test_bounded_capture_refuses_one_byte_above_the_cap(tmp, cap):
    repo = make_repo(tmp, {"file.py": b"x" * (cap + 1)})
    oid = run_git(repo.path, "rev-parse", f"{repo.base_commit}:file.py").stdout.strip()
    done = _guard.run_git(["cat-file", "blob", oid], str(repo.path), timeout=2, max_output_bytes=cap)
    assert done.returncode == 128
    assert done.stdout == ""
    assert "capture" in done.stderr


def test_bounded_report_reads_scrub_git_overrides_without_mutating_the_environment(tmp, monkeypatch):
    first = make_repo(tmp / "first", {"file.py": "intended\n"})
    other = make_repo(tmp / "other", {"file.py": "redirected\n"})
    poisoned = dict(os.environ)
    poisoned.update(
        GIT_DIR=str(other.path / ".git"), GIT_COMMON_DIR=str(other.path / ".git"),
        GIT_WORK_TREE=str(other.path), GIT_OBJECT_DIRECTORY=str(other.path / ".git/objects"),
        GIT_ALTERNATE_OBJECT_DIRECTORIES=str(other.path / ".git/objects"),
        GIT_CONFIG_PARAMETERS="'core.worktree=" + other.path.as_posix() + "'",
        GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="core.worktree", GIT_CONFIG_VALUE_0=str(other.path),
        GIT_EXEC_PATH=str(tmp / "missing-programs"), GIT_TRACE=str(tmp / "trace-ran"),
        GIT_NO_LAZY_FETCH="0", GIT_ALLOW_PROTOCOL="file", GIT_LITERAL_PATHSPECS="1",
        GIT_CEILING_DIRECTORIES=str(first.path), GIT_REPLACE_REF_BASE="refs/poison/",
    )
    monkeypatch.setattr(os, "environ", poisoned)
    before = dict(poisoned)
    calls = []
    actual = subprocess.Popen

    def observed(args, **kwargs):
        calls.append(kwargs["env"])
        return actual(args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", observed)
    assert gitblob.read_blob(first.path, first.base_commit, "file.py") == "intended\n"
    assert dict(os.environ) == before
    assert calls
    for env in calls:
        assert env["GIT_DIR"] == str(first.path / ".git")
        assert env["GIT_COMMON_DIR"] == str(first.path / ".git")
        assert env["GIT_WORK_TREE"] == str(first.path)
        for key in ("GIT_OBJECT_DIRECTORY",
                    "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT",
                    "GIT_CONFIG_KEY_0", "GIT_CONFIG_VALUE_0", "GIT_EXEC_PATH", "GIT_TRACE",
                    "GIT_LITERAL_PATHSPECS", "GIT_REPLACE_REF_BASE"):
            assert key not in env
        assert env["GIT_NO_LAZY_FETCH"] == "1"
        assert env["GIT_ALLOW_PROTOCOL"] in ("", "none")
        assert env["GIT_CEILING_DIRECTORIES"] == str(first.path.parent)
    assert not (tmp / "trace-ran").exists()


@pytest.mark.parametrize("mode", ["overflow", "timeout", "stderr"])
def test_bounded_capture_reaps_overflow_and_timeout_and_discards_stderr(tmp, monkeypatch, mode):
    repo = make_repo(tmp, {"file.py": "x"})
    oid = run_git(repo.path, "rev-parse", f"{repo.base_commit}:file.py").stdout.strip()
    programs = {
        "overflow": "import os,time; os.write(1,b'x'*10000); time.sleep(10)",
        "timeout": "import time; time.sleep(10)",
        "stderr": "import os; os.write(2,b'x'*2000000); os.write(1,b'ok')",
    }
    children = []
    actual = subprocess.Popen

    def standin(args, **kwargs):
        assert kwargs["stdout"] == subprocess.PIPE
        assert kwargs["stderr"] == subprocess.DEVNULL
        child = actual([sys.executable, "-B", "-c", programs[mode]], **kwargs)
        children.append(child)
        return child

    monkeypatch.setattr(subprocess, "Popen", standin)
    started = time.monotonic()
    if mode == "timeout":
        with pytest.raises(subprocess.TimeoutExpired):
            _guard.run_git(["cat-file", "blob", oid], str(repo.path), timeout=0.2, max_output_bytes=8)
    else:
        done = _guard.run_git(["cat-file", "blob", oid], str(repo.path), timeout=2, max_output_bytes=8)
        assert done.returncode == (128 if mode == "overflow" else 0)
        assert done.stdout == ("" if mode == "overflow" else "ok")
        assert done.stderr == "" if mode == "stderr" else "capture" in done.stderr
    assert time.monotonic() - started < 5
    assert len(children) == 1 and children[0].poll() is not None


@pytest.mark.parametrize("args,options", [
    (["status", "--porcelain"], {}),
    (["cat-file", "blob", "HEAD:file.py"], {}),
    (["cat-file", "blob", "a" * 40, "--filters"], {}),
    (["rev-parse", "--show-toplevel"], {"protected": True}),
    (["rev-parse", "--show-toplevel"], {"config": ("core.worktree=elsewhere",)}),
    (["rev-parse", "--show-toplevel"], {"input": "unneeded"}),
])
def test_bounded_capture_rejects_commands_or_options_outside_object_reads(tmp, args, options):
    repo = make_repo(tmp, {"file.py": "x"})
    with pytest.raises(ValueError):
        _guard.run_git(args, str(repo.path), max_output_bytes=128, **options)
