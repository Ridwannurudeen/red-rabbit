"""Hang regressions: a hostile repository layout cannot hold a bounded object read past its timeout."""

from __future__ import annotations

import os
import subprocess
import time

import pytest

from _report_g3 import OPS_PATH, ops_text, spot_drill_dict, write_rabbit_folder
from _report_support import drill_record_bytes, make_repo, temp_folder
from redrabbit import _guard
from redrabbit.report import cli, gitblob
from test_report_g3_include_fixes import _spot_published, _trusted_read, _trusted_reads

TIMEOUT = 1.0
SLACK = 1.0


@pytest.fixture
def tmp():
    with temp_folder("rr-g3-hang-") as path:
        yield path


def _directory_link(path, target):
    if os.name == "nt":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(path), str(target)],
                       check=True, capture_output=True, text=True)
    else:
        path.symlink_to(target, target_is_directory=True)


def _append_config(repo, text):
    with (repo.path / ".git/config").open("a", encoding="ascii", newline="\n") as handle:
        handle.write(text)


def _modules_flood(tmp, monkeypatch):
    repo = make_repo(tmp / "modules", {OPS_PATH: ops_text()})
    body = "[s]\n" + "\tk = v\n" * 3300
    for index in range(200):
        folder = repo.path / ".git/modules" / f"m{index}"
        folder.mkdir(parents=True)
        (folder / "config").write_text(body, encoding="ascii", newline="\n")
    return repo


def _slow_modules(tmp, monkeypatch):
    """Small submodule configs, each read made to cost a tenth of a second of the check clock."""
    repo = make_repo(tmp / "slow-modules", {OPS_PATH: ops_text()})
    for index in range(100):
        folder = repo.path / ".git/modules" / f"m{index}"
        folder.mkdir(parents=True)
        (folder / "config").write_text("[core]\n\tbare = false\n", encoding="ascii", newline="\n")
    skew = [0.0]
    real_monotonic, real_text = time.monotonic, _guard._local_text

    def slow(path, *args, **kwargs):
        if os.path.basename(path) == "config" and "modules" in path:
            skew[0] += 0.1
        return real_text(path, *args, **kwargs)

    monkeypatch.setattr(time, "monotonic", lambda: real_monotonic() + skew[0])
    monkeypatch.setattr(_guard, "_local_text", slow)
    return repo


def _included_worktree_flood(tmp, monkeypatch):
    repo = make_repo(tmp / "included", {OPS_PATH: ops_text()})
    deep = "a/" * 40
    for index in range(25):
        body = "[core]\n" + "".join(f"\tworktree = {deep}f{index}_{line}\n" for line in range(1500))
        (repo.path / ".git" / f"p{index}.cfg").write_text(body, encoding="ascii", newline="\n")
    _append_config(repo, "[include]\n" + "".join(f"\tpath = p{index}.cfg\n" for index in range(25)))
    return repo


def _included_value_flood(tmp, monkeypatch):
    repo = make_repo(tmp / "values", {OPS_PATH: ops_text()})
    body = "[s]\n" + "\ta = b\n" * 14_000
    for index in range(40):
        (repo.path / ".git" / f"v{index}.cfg").write_text(body, encoding="ascii", newline="\n")
    _append_config(repo, "[include]\n" + "".join(f"\tpath = v{index}.cfg\n" for index in range(40)))
    return repo


def _large_config(tmp, monkeypatch):
    repo = make_repo(tmp / "large", {OPS_PATH: ops_text()})
    _append_config(repo, "[dummy]\n" + "\tk = v\n" * 165_000)
    return repo


def _junction_config(tmp, monkeypatch):
    repo = make_repo(tmp / "junctions", {OPS_PATH: ops_text()})
    chain = repo.path / "j"
    chain.mkdir()
    previous = chain / "leaf"
    previous.mkdir()
    for index in range(38):
        link = chain / f"h{index}"
        _directory_link(link, previous)
        previous = link
    _append_config(repo, "[core]\n" + "".join(f"\tworktree = ../j/h37/f{line}\n" for line in range(1200)))
    return repo


def _worktree_flood(tmp, monkeypatch):
    repo = make_repo(tmp / "worktrees", {OPS_PATH: ops_text()})
    deep = "a/" * 40
    _append_config(repo, "[core]\n" + "".join(f"\tworktree = {deep}f{line}\n" for line in range(1500)))
    return repo


LAYOUTS = {
    "modules flood": _modules_flood,
    "slow modules": _slow_modules,
    "included worktree flood": _included_worktree_flood,
    "included value flood": _included_value_flood,
    "large config": _large_config,
    "junction config": _junction_config,
    "worktree flood": _worktree_flood,
}


def _timed(call):
    started = time.perf_counter()
    try:
        outcome = call()
    except subprocess.TimeoutExpired as exc:
        outcome = exc
    return outcome, time.perf_counter() - started


def _cat_file(repo, timeout):
    return _guard.run_git(["cat-file", "-t", repo.base_commit], str(repo.path), timeout=timeout,
                          max_output_bytes=gitblob.MAX_METADATA_BYTES)


def _spot(tmp, repo):
    site = make_repo(tmp / "site")
    record = spot_drill_dict(repo.base_commit)
    drill = site.path / "drill.json"
    drill.write_bytes(drill_record_bytes(record))
    rabbits = write_rabbit_folder(site.path / "rabbits", record)
    out = site.path / "docs"
    started = time.perf_counter()
    code = cli.main(["--out", str(out), "--drill", str(drill), "--spot", str(drill),
                     "--rabbits", str(rabbits), "--repo", str(repo.path)])
    return code, time.perf_counter() - started, out


@pytest.mark.parametrize("layout", sorted(LAYOUTS))
def test_a_hostile_layout_is_read_within_the_capture_timeout(tmp, monkeypatch, layout):
    repo = LAYOUTS[layout](tmp, monkeypatch)
    _trusted_read(monkeypatch, repo.path, repo.base_commit, repo.path / ".git", TIMEOUT)


@pytest.mark.parametrize("layout", sorted(LAYOUTS))
def test_a_hostile_layout_cannot_hold_spot_past_the_blob_timeout(tmp, monkeypatch, capsys, layout):
    repo = LAYOUTS[layout](tmp, monkeypatch)
    monkeypatch.setattr(gitblob, "TIMEOUT_SECONDS", TIMEOUT)
    _trusted_reads(monkeypatch, repo.path)
    code, elapsed, out = _spot(tmp, repo)
    assert elapsed <= TIMEOUT + SLACK, f"{layout}: {elapsed:.2f}s"
    _spot_published(code, out, capsys)


@pytest.mark.parametrize("layout", ["junction config", "worktree flood", "included worktree flood"])
def test_worktree_values_cannot_hold_spot_past_the_default_blob_timeout(tmp, monkeypatch, capsys, layout):
    repo = LAYOUTS[layout](tmp, monkeypatch)
    _trusted_reads(monkeypatch, repo.path)
    code, elapsed, out = _spot(tmp, repo)
    assert elapsed <= gitblob.TIMEOUT_SECONDS + SLACK, f"{layout}: {elapsed:.2f}s"
    _spot_published(code, out, capsys)


def test_no_timeout_still_bounds_the_checks_before_git(tmp, monkeypatch):
    """Each object-store entry the checks look at is made to cost a tenth of a second of the check clock."""
    repo = make_repo(tmp, {OPS_PATH: ops_text()})
    skew = [0.0]
    real_monotonic, real_linked = time.monotonic, _guard._linked

    def slow(info):
        skew[0] += 0.1
        return real_linked(info)

    monkeypatch.setattr(time, "monotonic", lambda: real_monotonic() + skew[0])
    monkeypatch.setattr(_guard, "_linked", slow)
    monkeypatch.setattr(_guard, "GIT_TIMEOUT_SECONDS", TIMEOUT, raising=False)
    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: pytest.fail("Git started past the default limit"))
    outcome, elapsed = _timed(lambda: _cat_file(repo, None))
    assert elapsed <= TIMEOUT + SLACK, f"{elapsed:.2f}s"
    assert isinstance(outcome, _guard.GitRefused), outcome
    assert "timeout" in outcome.stderr


def test_a_network_worktree_value_is_still_refused(tmp, monkeypatch):
    repo = make_repo(tmp, {OPS_PATH: ops_text()})
    _append_config(repo, "[core]\n\tworktree = //server/share/tree\n")
    _trusted_read(monkeypatch, repo.path, repo.base_commit, repo.path / ".git")
    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: pytest.fail("Git started on a network worktree"))
    done = _guard.run_git(["cat-file", "-t", repo.base_commit], str(repo.path), timeout=5)
    assert done.returncode == 128 and done.stdout == ""
    assert "network or device path" in done.stderr


def test_ordinary_submodule_and_sizeable_configs_stay_readable(tmp):
    repo = make_repo(tmp, {OPS_PATH: ops_text()})
    branches = "".join(f'[branch "topic-{index}"]\n\tremote = origin\n\tmerge = refs/heads/topic-{index}\n'
                       for index in range(1500))
    _append_config(repo, branches)
    assert (repo.path / ".git/config").stat().st_size > 100_000
    for name in ("one", "two"):
        folder = repo.path / ".git/modules" / name
        (folder / "objects/info").mkdir(parents=True)
        (folder / "config").write_text(f"[core]\n\tbare = false\n\tworktree = ../../../{name}\n",
                                       encoding="ascii", newline="\n")
    assert gitblob.read_blob(repo.path, repo.base_commit, OPS_PATH) == ops_text()


def test_the_capture_never_parses_the_repository_config(tmp, monkeypatch):
    repo = make_repo(tmp, {OPS_PATH: ops_text()})
    _append_config(repo, "[s]\n\tk = " + "x" * 262_144 + "\n")
    monkeypatch.setattr(_guard, "_config_pairs", lambda text: pytest.fail("parsed the repository config"))
    _trusted_read(monkeypatch, repo.path, repo.base_commit, repo.path / ".git")
