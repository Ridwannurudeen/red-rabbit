"""Tests for clone.py part 1: init_and_configure, fetch, verify_sha."""

from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path

import pytest

from guarddrill.census import clone as cl
from guarddrill.census.gitenv import BoundedResult, git_env, run_bounded
from guarddrill.census.listfile import Entry

SHA = "a" * 40


def _entry(url="https://example.invalid/o/r", sha=SHA):
    return Entry(url=url, sha=sha, licence="MIT", chosen="2025-01-01")


def _dirs(root: Path) -> cl.CloneDirs:
    return cl.CloneDirs(
        clone=root / "C01-clone",
        hooks=root / "C01-hooks",
        cwd=root / "C01-cwd",
        home=root / "C01-home",
        tmp=root / "C01-tmp",
    )


class Recorder:
    def __init__(self, results=None):
        self.calls = []
        self.results = list(results or [])

    def __call__(self, argv, cwd, env, timeout, **kw):
        self.calls.append((list(argv), Path(cwd), dict(env), timeout))
        if self.results:
            return self.results.pop(0)
        return BoundedResult(0, "", "", False, False)


def _ok(out=""):
    return BoundedResult(0, out, "", False, False)


@pytest.fixture
def root():
    with tempfile.TemporaryDirectory() as d:
        yield Path(d)


def _git(args, cwd, root):
    env = git_env(root / "C01-home", root / "C01-tmp")
    return run_bounded(["git", *args], cwd, env, 60)


def test_recorder_sequence_and_config(root):
    dirs = _dirs(root)
    rec = Recorder()
    cl.init_and_configure(_entry(), dirs, run=rec)
    argvs = [c[0] for c in rec.calls]
    assert argvs[0][:2] == ["git", "init"]
    assert argvs[0][2].startswith("--template=")
    assert cl.template_dir(dirs).is_dir()
    assert list(cl.template_dir(dirs).iterdir()) == []
    keys = {a[3]: a[4] for a in argvs[1:]}
    assert all(a[:3] == ["git", "config", "--local"] for a in argvs[1:])
    assert keys["core.hooksPath"] == str(dirs.hooks.resolve())
    assert keys["core.fsmonitor"] == "false"
    assert keys["core.symlinks"] == "false"
    assert keys["core.attributesFile"] == os.devnull
    assert keys["core.excludesFile"] == os.devnull
    assert keys["filter.lfs.clean"] == ""
    assert keys["filter.lfs.smudge"] == ""
    assert keys["filter.lfs.process"] == ""
    assert keys["filter.lfs.required"] == "false"
    assert keys["protocol.file.allow"] == "never"
    assert keys["protocol.allow"] == "never"
    assert keys["protocol.https.allow"] == "always"
    assert keys["fetch.recurseSubmodules"] == "false"
    assert keys["submodule.recurse"] == "false"
    assert all(c[3] == cl.CENSUS_GIT_OP_TIMEOUT_SECONDS for c in rec.calls)
    assert all("GIT_CONFIG_GLOBAL" in c[2] for c in rec.calls)
    attrs = (dirs.clone / ".git" / "info" / "attributes").read_bytes()
    assert attrs == b"* -filter -diff -merge\n"


def test_init_failure_reasons(root):
    with pytest.raises(cl.CloneStepError) as e:
        cl.init_and_configure(
            _entry(), _dirs(root), run=Recorder([BoundedResult(1, "x", "secret", False, False)])
        )
    assert e.value.reason == "clone failed"
    assert "secret" not in str(e.value)
    with pytest.raises(cl.CloneStepError) as e:
        cl.init_and_configure(
            _entry(), _dirs(root), run=Recorder([BoundedResult(None, "", "", True, False)])
        )
    assert e.value.reason == "clone timed out"


def test_fetch_argv_and_reasons(root):
    dirs = _dirs(root)
    rec = Recorder()
    assert cl.fetch(_entry(), dirs, run=rec) is None
    argv, cwd, _env, timeout = rec.calls[0]
    assert argv == [
        "git", "fetch", "--depth", "1", "--no-tags", "--no-recurse-submodules",
        "https://example.invalid/o/r", SHA,
    ]
    assert timeout == cl.CENSUS_CLONE_TIMEOUT_SECONDS
    assert cl.fetch(_entry(), dirs, run=Recorder([BoundedResult(128, "", "fatal", False, False)])) == "clone failed"
    assert cl.fetch(_entry(), dirs, run=Recorder([BoundedResult(None, "", "", True, False)])) == "clone timed out"


def test_verify_sha_recorder(root):
    dirs = _dirs(root)
    assert cl.verify_sha(_entry(), dirs, run=Recorder([_ok(SHA + "\n")]))
    assert not cl.verify_sha(_entry(), dirs, run=Recorder([_ok("b" * 40 + "\n")]))
    assert not cl.verify_sha(_entry(), dirs, run=Recorder([BoundedResult(1, "", "", False, False)]))
    rec = Recorder([_ok(SHA)])
    cl.verify_sha(_entry(), dirs, run=rec)
    assert rec.calls[0][0] == ["git", "rev-parse", "FETCH_HEAD"]


def test_real_git_init_fetch_verify(root):
    # Source repository under temp, fetched by path; protocols relaxed by the test only.
    src = root / "src"
    src.mkdir()
    env = git_env(root / "sh", root / "st")
    (root / "sh").mkdir()
    (root / "st").mkdir()
    for args in (
        ["init"],
        ["config", "user.email", "t@example.invalid"],
        ["config", "user.name", "t"],
        ["config", "commit.gpgsign", "false"],
    ):
        assert run_bounded(["git", *args], src, env, 60).returncode == 0
    (src / "f.txt").write_text("hi\n", encoding="utf-8")
    assert run_bounded(["git", "add", "f.txt"], src, env, 60).returncode == 0
    assert run_bounded(["git", "commit", "-m", "m"], src, env, 60).returncode == 0
    sha = run_bounded(["git", "rev-parse", "HEAD"], src, env, 60).stdout.strip()
    assert len(sha) == 40

    dirs = _dirs(root)
    entry = _entry(url=str(src), sha=sha)
    cl.init_and_configure(entry, dirs)
    cfg = _git(["config", "--local", "--list"], dirs.clone, root).stdout
    assert "protocol.allow=never" in cfg and "core.symlinks=false" in cfg
    assert dirs.hooks.is_dir() and list(dirs.hooks.iterdir()) == []

    # Locked-down config refuses a file URL: fetch fails with no Git text.
    assert cl.fetch(entry, dirs) == "clone failed"

    # The test relaxes the protocol restriction itself.
    for k in ("protocol.allow", "protocol.file.allow"):
        assert _git(["config", "--local", k, "always"], dirs.clone, root).returncode == 0
    assert cl.fetch(entry, dirs) is None
    assert cl.verify_sha(entry, dirs)
    assert not cl.verify_sha(_entry(url=str(src), sha="c" * 40), dirs)
