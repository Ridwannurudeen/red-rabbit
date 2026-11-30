"""Tests for clone.py part 3: real_cloner, the test cloner and the delete helper."""

from __future__ import annotations

import os
import stat
import subprocess
import tempfile
from pathlib import Path

import pytest

from guarddrill.census import clone as cl
from guarddrill.census.gitenv import BoundedResult, run_bounded
from guarddrill.census.listfile import Entry

URL = "https://example.invalid/o/r"


class _Usage:
    def __init__(self, free):
        self.free = free


def _git(args, cwd):
    env = dict(os.environ)
    env.update(
        GIT_AUTHOR_NAME="t",
        GIT_AUTHOR_EMAIL="t@example.invalid",
        GIT_COMMITTER_NAME="t",
        GIT_COMMITTER_EMAIL="t@example.invalid",
    )
    done = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        env=env,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        check=True,
    )
    return done.stdout.strip()


def _make_source(root: Path, names: dict[str, bytes]) -> tuple[Path, str]:
    """Repository whose tree holds ``names``, built with plumbing only."""
    src = root / "src"
    src.mkdir()
    _git(["init", "-q"], src)
    for name, data in names.items():
        blob = subprocess.run(
            ["git", "hash-object", "-w", "--stdin"],
            cwd=str(src),
            input=data.decode("utf-8"),
            capture_output=True,
            encoding="utf-8",
            check=True,
        ).stdout.strip()
        mode = "120000" if name.startswith("link") else "100644"
        _git(["update-index", "--add", "--cacheinfo", f"{mode},{blob},{name}"], src)
    tree = _git(["write-tree"], src)
    sha = _git(["commit-tree", tree, "-m", "x"], src)
    _git(["update-ref", "refs/heads/main", sha], src)
    return src, sha


def _entry(sha):
    return Entry(url=URL, sha=sha, licence="MIT", chosen="2025-01-01")


def _dirs(work: Path) -> cl.CloneDirs:
    return cl.CloneDirs(
        clone=work / "C01-clone",
        hooks=work / "C01-hooks",
        cwd=work / "C01-cwd",
        home=work / "C01-home",
        tmp=work / "C01-tmp",
    )


class Recording:
    """Wraps run_bounded and records the git subcommand of every call."""

    def __init__(self):
        self.steps = []

    def __call__(self, argv, cwd, env, timeout, **kw):
        args = [a for a in argv[1:]]
        while args[:1] == ["-c"]:
            args = args[2:]
        self.steps.append(args[0])
        return run_bounded(argv, cwd, env, timeout, **kw)


@pytest.fixture
def root():
    with tempfile.TemporaryDirectory() as d:
        yield Path(d)


def test_success_runs_steps_in_order(root):
    src, sha = _make_source(root, {"a.txt": b"hello\n"})
    work = root / "work"
    work.mkdir()
    rec = Recording()
    cloner = cl.make_test_cloner({URL: src}, run=rec)
    dirs = _dirs(work)
    result = cloner(_entry(sha), work, dirs)
    assert result == cl.CloneResult(ok=True, reasons=())
    assert (dirs.clone / "a.txt").read_text(encoding="utf-8") == "hello\n"
    idx = [rec.steps.index(s) for s in ("init", "fetch", "rev-parse", "ls-tree", "checkout", "remote")]
    assert idx == sorted(idx)
    assert not (dirs.clone / ".git" / "objects" / "info" / "alternates").exists()


def test_non_https_refused_without_process(root):
    work = root / "work"
    work.mkdir()
    rec = Recording()
    for url in ("http://example.invalid/o/r", "file:///x", "ssh://h/o/r", "/tmp/x", ""):
        e = Entry(url=url, sha="a" * 40, licence="MIT", chosen="2025-01-01")
        res = cl.real_cloner(e, work, _dirs(work), run=rec)
        assert res == cl.CloneResult(False, ("clone failed",))
    assert rec.steps == []
    assert list(work.iterdir()) == []


def test_full_mount_is_quota_exceeded_first(root):
    work = root / "work"
    work.mkdir()
    rec = Recording()
    res = cl.real_cloner(_entry("a" * 40), work, _dirs(work), run=rec, usage_fn=lambda p: _Usage(0))
    assert res.reasons == ("quota exceeded",)
    assert rec.steps == []


def test_failed_fetch_on_full_mount_reports_quota(root):
    work = root / "work"
    work.mkdir()
    calls = iter([_Usage(10**9), _Usage(0)])
    res = cl.real_cloner(
        _entry("a" * 40),
        work,
        _dirs(work),
        run=lambda *a, **k: BoundedResult(0, "", "", False, False),
        fetch_fn=lambda e, d, r: "clone failed",
        usage_fn=lambda p: next(calls),
    )
    assert res.reasons == ("quota exceeded",)


def test_fetch_failure_is_clone_failed(root):
    src, sha = _make_source(root, {"a.txt": b"x\n"})
    work = root / "work"
    work.mkdir()
    cloner = cl.make_test_cloner({"https://example.invalid/other": src})
    res = cloner(_entry(sha), work, _dirs(work))
    assert res.reasons == ("clone failed",)


def test_sha_mismatch(root):
    src, sha = _make_source(root, {"a.txt": b"x\n"})
    work = root / "work"
    work.mkdir()
    cloner = cl.make_test_cloner({URL: src})
    dirs = _dirs(work)

    def lying_run(argv, cwd, env, timeout, **kw):
        if argv[1:3] == ["rev-parse", "FETCH_HEAD"]:
            return BoundedResult(0, "b" * 40 + "\n", "", False, False)
        return run_bounded(argv, cwd, env, timeout, **kw)

    cloner = cl.make_test_cloner({URL: src}, run=lying_run)
    res = cloner(_entry(sha), work, dirs)
    assert res.reasons == ("sha mismatch",)
    assert not (dirs.clone / "a.txt").exists()


def test_tree_rejection_leaves_no_checkout(root):
    src, sha = _make_source(root, {"link": b"target\n", "ok.txt": b"y\n"})
    work = root / "work"
    work.mkdir()
    rec = Recording()
    dirs = _dirs(work)
    res = cl.make_test_cloner({URL: src}, run=rec)(_entry(sha), work, dirs)
    assert res.reasons == ("tree rejected",)
    assert "checkout" not in rec.steps
    assert not (dirs.clone / "ok.txt").exists()
    assert not (dirs.clone / "link").exists()


def test_alternates_rejection_starts_no_checkout(root):
    src, sha = _make_source(root, {"a.txt": b"x\n"})
    work = root / "work"
    work.mkdir()
    rec = Recording()
    dirs = _dirs(work)

    # Plant alternates when the tree listing starts (after fetch, before checkout).
    def planting_run(argv, cwd, env, timeout, **kw):
        if argv[1:2] == ["ls-tree"]:
            info = dirs.clone / ".git" / "objects" / "info"
            info.mkdir(parents=True, exist_ok=True)
            (info / "alternates").write_text("/elsewhere\n", encoding="utf-8")
        return rec(argv, cwd, env, timeout, **kw)

    res = cl.make_test_cloner({URL: src}, run=planting_run)(_entry(sha), work, dirs)
    assert res.reasons == ("tree rejected",)
    assert "checkout" not in rec.steps
    assert not (dirs.clone / "a.txt").exists()


def test_size_cap_deletes_clone(root, monkeypatch):
    src, sha = _make_source(root, {"a.txt": b"x" * 5000})
    work = root / "work"
    work.mkdir()
    real = cl.enforce_size_cap
    monkeypatch.setattr(
        cl, "enforce_size_cap", lambda path, **kw: real(path, cap=100)
    )
    dirs = _dirs(work)
    res = cl.make_test_cloner({URL: src})(_entry(sha), work, dirs)
    assert res.reasons == ("size cap",)
    assert not dirs.clone.exists()


def test_shared_names_exposed():
    for name in (
        "init_and_configure", "check_quota", "verify_sha", "validate_tree",
        "check_object_store", "measure", "prove_zero_remotes", "real_cloner",
        "delete_label_folders",
    ):
        assert callable(getattr(cl, name))


def test_delete_label_folders_removes_label_folders_only(root):
    work = root / "work"
    work.mkdir()
    for name in ("C01-clone", "C01-hooks", "C01-home", "C01-tmp", "C01", "C02-clone", "C010-clone"):
        (work / name).mkdir()
    ro = work / "C01-clone" / ".git" / "objects"
    ro.mkdir(parents=True)
    f = ro / "pack.idx"
    f.write_text("x", encoding="utf-8")
    os.chmod(f, stat.S_IREAD)
    cl.delete_label_folders(work, "C01")
    assert sorted(p.name for p in work.iterdir()) == ["C010-clone", "C02-clone"]
    cl.delete_label_folders(work, "C01")  # idempotent
    cl.delete_label_folders(work / "missing", "C01")
