"""Tests for drive.py, preparation half. Fake Terminal_Record, stub install run."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from guarddrill.census import CENSUS_MAX_GUARD_FILE_BYTES, drive
from guarddrill.census.clone import CloneDirs
from guarddrill.census.gitenv import BoundedResult
from guarddrill.census.listfile import Entry

LIMIT = CENSUS_MAX_GUARD_FILE_BYTES


class FakeTR:
    def __init__(self, log=None):
        self.reasons: list[str] = []
        self.not_drilled: list[dict] = []
        self.facts: dict | None = None
        self.log = log if log is not None else []

    def add_reason(self, code):
        self.log.append(("reason", code))
        if code not in self.reasons:
            self.reasons.append(code)

    def add_not_drilled(self, entry):
        self.log.append(("not_drilled", entry["path"]))
        self.not_drilled.append(entry)

    def record_guard_file_facts(self, facts):
        self.log.append(("facts", None))
        self.facts = facts


def _res(code=0, timed_out=False):
    return BoundedResult(returncode=code, stdout="", stderr="", timed_out=timed_out, truncated=False)


@pytest.fixture()
def work():
    root = Path(tempfile.mkdtemp(prefix="gd-prep-"))
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _dirs(root: Path) -> CloneDirs:
    d = CloneDirs(
        clone=root / "C01",
        hooks=root / "C01-hooks",
        cwd=root / "C01-cwd",
        home=root / "C01-home",
        tmp=root / "C01-tmp",
    )
    for p in (d.clone, d.hooks, d.cwd, d.home, d.tmp):
        p.mkdir(parents=True)
    return d


def _entry(hooks_dir=None) -> Entry:
    return Entry(
        url="https://example.invalid/o/r",
        sha="a" * 40,
        licence="MIT",
        chosen="x",
        current_kiroween_2026=False,
        git_hooks_dir=hooks_dir,
    )


def _write(path: Path, data: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def test_oversize_reason_and_entry_precede_delete_and_file_is_not_opened(work, monkeypatch):
    d = _dirs(work)
    big = d.clone / ".kiro" / "hooks" / "big.json"
    _write(big, b"x" * (LIMIT + 1))
    _write(d.clone / ".kiro" / "agents" / "ok.json", b"{}")
    tr = FakeTR()
    seen = {}
    real_unlink = os.unlink

    def spy_unlink(p, *a, **k):
        seen["log_at_delete"] = list(tr.log)
        return real_unlink(p, *a, **k)

    def no_open(*a, **k):
        raise AssertionError("guard file opened")

    monkeypatch.setattr(drive.os, "unlink", spy_unlink)
    monkeypatch.setattr("builtins.open", no_open)
    monkeypatch.setattr(Path, "open", no_open)
    res = drive.prepare(d, _entry(), tr, {}, None, run=lambda *a: _res(), prove=lambda dd: None)
    monkeypatch.undo()
    assert res.ok and res.oversize_removed == 1
    assert ("reason", "guard file too large") in seen["log_at_delete"]
    assert ("not_drilled", ".kiro/hooks/big.json") in seen["log_at_delete"]
    assert not big.exists()
    assert (d.clone / ".kiro" / "agents" / "ok.json").exists()
    assert tr.reasons == ["guard file too large"]
    assert tr.log[0] == ("facts", None)
    assert tr.facts["folders"][".kiro/hooks"]["oversize"] == 1


def test_copy_happens_before_install_and_keeps_mode_and_filters(work):
    d = _dirs(work)
    gh = d.clone / "githooks"
    _write(gh / "pre-commit", b"#!/bin/sh\nexit 0\n")
    os.chmod(gh / "pre-commit", 0o755)
    _write(gh / "other-script", b"x")
    _write(gh / "pre-push", b"y" * (LIMIT + 1))
    target = gh / "pre-merge-commit"
    try:
        os.symlink(gh / "pre-commit", target)
    except (OSError, NotImplementedError):
        pass
    order = []

    def stub_run(argv, cwd, env, timeout):
        order.append(("install", sorted(p.name for p in d.hooks.iterdir()), argv))
        return _res()

    res = drive.prepare(d, _entry("githooks"), FakeTR(), {}, None, run=stub_run, prove=lambda dd: None)
    assert res.ok
    assert order[0][1] == ["pre-commit"]
    assert (d.hooks / "pre-commit").read_bytes() == b"#!/bin/sh\nexit 0\n"
    if os.name != "nt":
        assert os.stat(d.hooks / "pre-commit").st_mode & 0o111
    argv = order[0][2]
    assert argv[0] == drive.sys.executable
    assert argv[1:5] == ["-P", "-m", "guarddrill.census.drive", "install"]
    assert argv[-2:] == ["--project", str(d.clone)]
    assert not (gh / "pre-push").exists()  # oversize hook deleted, never copied


@pytest.mark.parametrize("result", [_res(1), _res(None, timed_out=True)])
def test_install_refusal_is_recorded(work, result):
    d = _dirs(work)
    tr = FakeTR()
    res = drive.prepare(d, _entry(), tr, {}, None, run=lambda *a: result, prove=lambda dd: None)
    assert not res.ok and tr.reasons == ["containment install refused"]


def test_install_raise_is_refusal(work):
    d = _dirs(work)
    tr = FakeTR()

    def boom(*a):
        raise OSError("no interpreter")

    res = drive.prepare(d, _entry(), tr, {}, None, run=boom, prove=lambda dd: None)
    assert not res.ok and tr.reasons == ["containment install refused"]


def test_remote_proof_runs_after_install_and_failure_is_remote_state(work):
    d = _dirs(work)
    calls = []
    tr = FakeTR()
    res = drive.prepare(
        d,
        _entry(),
        tr,
        {},
        None,
        run=lambda *a: calls.append("install") or _res(),
        prove=lambda dd: calls.append("prove") or "remote state",
    )
    assert calls == ["install", "prove"]
    assert not res.ok and tr.reasons == ["remote state"]


def test_main_dispatch_and_bad_arguments():
    assert drive.main([]) == 2
    assert drive.main(["nope"]) == 2
    assert drive.install_main([]) == 2


def test_install_main_returns_nonzero_for_missing_repo(work):
    assert drive.install_main(["--project", str(work / "absent")]) != 0


def test_install_main_installs_into_a_throwaway_repo(work):
    repo = work / "repo"
    repo.mkdir()
    subprocess.run(
        ["git", "init", "-q"], cwd=str(repo), check=True, encoding="utf-8", errors="replace"
    )
    assert drive.install_main(["--project", str(repo)]) == 0
    hooks = subprocess.run(
        ["git", "rev-parse", "--path-format=absolute", "--git-path", "hooks"],
        cwd=str(repo),
        capture_output=True,
        encoding="utf-8",
        errors="replace",
    ).stdout.strip()
    assert (Path(hooks) / "pre-commit").exists()


@settings(max_examples=10, deadline=None)
@given(sizes=st.lists(st.sampled_from([0, 10, LIMIT, LIMIT + 1]), min_size=0, max_size=4))
def test_only_files_over_the_limit_are_removed(sizes):
    root = Path(tempfile.mkdtemp(prefix="gd-prep-p-"))
    try:
        d = _dirs(root)
        for i, size in enumerate(sizes):
            _write(d.clone / ".kiro" / "hooks" / f"f{i}.json", b"x" * size)
        tr = FakeTR()
        res = drive.prepare(d, _entry(), tr, {}, None, run=lambda *a: _res(), prove=lambda dd: None)
        left = sorted(p.name for p in (d.clone / ".kiro" / "hooks").glob("*.json")) if sizes else []
        expected = sorted(f"f{i}.json" for i, s in enumerate(sizes) if s <= LIMIT)
        assert res.ok and left == expected
        assert len(tr.not_drilled) == sum(1 for s in sizes if s > LIMIT)
    finally:
        shutil.rmtree(root, ignore_errors=True)
