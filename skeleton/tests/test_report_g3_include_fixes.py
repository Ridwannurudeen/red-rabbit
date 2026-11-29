"""Include regressions: an include the checks cannot place, or a flood of aliased includes, stops git before it starts."""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

import pytest

from _report_g3 import OPS_PATH, ops_text, spot_drill_dict, write_rabbit_folder
from _report_support import drill_record_bytes, make_repo, temp_folder
from redrabbit import _guard
from redrabbit.report import cli, gitblob

TIMEOUT = 1.0
SLACK = 1.0
NETWORK_TARGET = "//192.0.2.1/attacker-share/pwn.cfg"
NETWORK_INCLUDE = f"[include]\n\tpath = {NETWORK_TARGET}\n"


@pytest.fixture
def tmp():
    with temp_folder("rr-g3-include-") as path:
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


def _no_git(monkeypatch):
    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: pytest.fail("Git started"))
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: pytest.fail("Git started"))


def _capture(repo, timeout):
    return _guard.run_git(["cat-file", "-t", repo.base_commit], str(repo.path), timeout=timeout,
                          max_output_bytes=gitblob.MAX_METADATA_BYTES)


def _default(repo, timeout):
    return _guard.run_git(["cat-file", "-t", repo.base_commit], str(repo.path), timeout=timeout)


def _timed(call):
    started = time.perf_counter()
    try:
        outcome = call()
    except subprocess.TimeoutExpired as exc:
        outcome = exc
    return outcome, time.perf_counter() - started


def _spot(tmp, repo, monkeypatch, *, spot=None):
    """``cli.main --spot`` over ``repo``, from a site built first; no git may start in ``repo``."""
    site = make_repo(tmp / "site")
    record = spot_drill_dict(repo.base_commit)
    drill = site.path / "drill.json"
    drill.write_bytes(drill_record_bytes(record))
    rabbits = write_rabbit_folder(site.path / "rabbits", record)
    out = site.path / "docs"
    hostile, real_popen = os.path.normcase(str(repo.path)), subprocess.Popen

    def popen(*args, **kwargs):
        if os.path.normcase(str(kwargs.get("cwd", ""))).startswith(hostile):
            pytest.fail("Git started")
        return real_popen(*args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", popen)
    started = time.perf_counter()
    code = cli.main(["--out", str(out), "--drill", str(drill), "--spot", str(spot or drill),
                     "--rabbits", str(rabbits), "--repo", str(repo.path)])
    return code, time.perf_counter() - started, out


# Include values whose file depends on the current drive or folder on Windows. Git, started in
# the repository, opens them there; the checks, run elsewhere, would look somewhere else.
PLACELESS = ["drive-relative", "prefix drive-relative", "root-relative slash", "root-relative backslash"]
SECTIONS = ["[include]", '[includeIf "gitdir/i:**"]']


def _placeless(tmp, form, section):
    repo = make_repo(tmp / "placeless", {OPS_PATH: ops_text()})
    drive = os.path.splitdrive(str(repo.path))[0]
    value = {"drive-relative": f"{drive}evil_cwd.cfg", "prefix drive-relative": f"%(prefix)/{drive}evil_cwd.cfg",
             "root-relative slash": "/evil_cwd.cfg", "root-relative backslash": "\\\\evil_cwd.cfg"}[form]
    (repo.path / "evil_cwd.cfg").write_text(NETWORK_INCLUDE, encoding="ascii", newline="\n")
    _append_config(repo, f"\n{section}\n\tpath = {value}\n")
    return repo


windows_only = pytest.mark.skipif(os.name != "nt", reason="drive-relative and driveless paths are Windows forms")


@windows_only
@pytest.mark.parametrize("section", SECTIONS)
@pytest.mark.parametrize("form", PLACELESS)
@pytest.mark.parametrize("route", ["capture", "default"])
def test_an_include_that_depends_on_the_current_drive_or_folder_is_refused(tmp, monkeypatch, route, form, section):
    repo = _placeless(tmp, form, section)
    _no_git(monkeypatch)
    done = (_capture if route == "capture" else _default)(repo, 5)
    assert isinstance(done, _guard.GitRefused), done
    assert done.returncode == 128 and done.stdout == ""
    assert "depends on the current drive or folder" in done.stderr


@windows_only
@pytest.mark.parametrize("form", PLACELESS)
def test_an_include_that_depends_on_the_current_drive_or_folder_cannot_reach_spot(tmp, monkeypatch, capsys, form):
    repo = _placeless(tmp, form, "[include]")
    code, _elapsed, out = _spot(tmp, repo, monkeypatch)
    assert code == 2, capsys.readouterr().err
    assert not out.exists()


@windows_only
def test_an_absolute_drive_include_is_still_followed_and_checked(tmp, monkeypatch):
    repo = make_repo(tmp / "absolute", {OPS_PATH: ops_text()})
    (repo.path / "evil_cwd.cfg").write_text(NETWORK_INCLUDE, encoding="ascii", newline="\n")
    _append_config(repo, f"\n[include]\n\tpath = {(repo.path / 'evil_cwd.cfg').as_posix()}\n")
    _no_git(monkeypatch)
    done = _capture(repo, 5)
    assert isinstance(done, _guard.GitRefused)
    assert "network or device path" in done.stderr


def _network_last(repo, network):
    """With ``network``, an include of a config naming the network, spelt to sort after the flood's: the checks meet it last."""
    if not network:
        return ""
    (repo.path / ".git/zz.cfg").write_text(NETWORK_INCLUDE, encoding="ascii", newline="\n")
    return "path = zz.cfg\n"


def _plain_alias_flood(tmp, network=True):
    """A config, well under the capture text limit, of thousands of spellings of one include, then a network include."""
    repo = make_repo(tmp / "plain-alias", {OPS_PATH: ops_text()})
    deep = repo.path
    for _ in range(60):
        deep = deep / "d"
    deep.mkdir(parents=True)
    _append_config(repo, "[include]\n\tpath = " + "/".join([".."] + ["d"] * 60 + ["p0.cfg"]) + "\n"
                   + _network_last(repo, network))
    (deep / "p0.cfg").write_text("[include]\n" + "".join(f"path=x{index}/../a\n" for index in range(4000)),
                                 encoding="ascii", newline="\n")
    return repo


def _case_variants(word, count):
    found = []
    for mask in range(count):
        found.append("".join(char.upper() if (mask >> index) & 1 else char for index, char in enumerate(word)))
    return found


def _junction_alias_flood(tmp, network=True):
    """Thousands of case spellings of one include through a chain of 38 local junctions, then a network include."""
    repo = make_repo(tmp / "junction-alias", {OPS_PATH: ops_text()})
    chain = repo.path / "j"
    chain.mkdir()
    previous = chain / "leaf"
    previous.mkdir()
    for index in range(38):
        link = chain / f"h{index}"
        _directory_link(link, previous)
        previous = link
    _append_config(repo, "[include]\n" + "".join(f"path=../j/h37/{variant}\n"
                                                 for variant in _case_variants("abcdefghijkl", 2000))
                   + _network_last(repo, network))
    return repo


FLOODS = {"plain alias flood": _plain_alias_flood, "junction alias flood": _junction_alias_flood}


@pytest.mark.parametrize("route", ["capture", "default"])
@pytest.mark.parametrize("flood", sorted(FLOODS))
def test_an_include_alias_flood_alone_is_refused_within_the_timeout(tmp, monkeypatch, flood, route):
    """The flood as found, nothing else in it: the checks walk its one file once, but git would open it every time."""
    repo = FLOODS[flood](tmp, network=False)
    _no_git(monkeypatch)
    outcome, elapsed = _timed(lambda: (_capture if route == "capture" else _default)(repo, TIMEOUT))
    assert elapsed <= TIMEOUT + SLACK, f"{flood} {route}: {elapsed:.2f}s"
    assert isinstance(outcome, _guard.GitRefused), outcome
    assert f"more than {_guard.MAX_GIT_INCLUDES} includes" in outcome.stderr


@pytest.mark.parametrize("route", ["capture", "default"])
@pytest.mark.parametrize("flood", sorted(FLOODS))
def test_an_include_alias_flood_is_refused_within_the_timeout(tmp, monkeypatch, flood, route):
    repo = FLOODS[flood](tmp)
    _no_git(monkeypatch)
    outcome, elapsed = _timed(lambda: (_capture if route == "capture" else _default)(repo, TIMEOUT))
    assert elapsed <= TIMEOUT + SLACK, f"{flood} {route}: {elapsed:.2f}s"
    assert isinstance(outcome, _guard.GitRefused), outcome
    assert outcome.returncode == 128 and outcome.stdout == ""


@pytest.mark.parametrize("flood", sorted(FLOODS))
def test_an_include_alias_flood_cannot_hold_spot_past_the_blob_timeout(tmp, monkeypatch, capsys, flood):
    repo = FLOODS[flood](tmp)
    monkeypatch.setattr(gitblob, "TIMEOUT_SECONDS", TIMEOUT)
    code, elapsed, out = _spot(tmp, repo, monkeypatch)
    assert elapsed <= TIMEOUT + SLACK, f"{flood}: {elapsed:.2f}s"
    assert code == 2, capsys.readouterr().err
    assert not out.exists()


def test_an_include_alias_flood_cannot_hold_spot_past_the_default_blob_timeout(tmp, monkeypatch, capsys):
    repo = _junction_alias_flood(tmp)
    code, elapsed, out = _spot(tmp, repo, monkeypatch)
    assert elapsed <= gitblob.TIMEOUT_SECONDS + SLACK, f"{elapsed:.2f}s"
    assert code == 2, capsys.readouterr().err
    assert not out.exists()


def test_ordinary_includes_stay_readable(tmp):
    repo = make_repo(tmp, {OPS_PATH: ops_text()})
    (repo.path / ".git/extra.cfg").write_text("[user]\n\tname = Someone\n", encoding="ascii", newline="\n")
    (repo.path / ".git/more.cfg").write_text("[core]\n\tautocrlf = false\n", encoding="ascii", newline="\n")
    _append_config(repo, f"[include]\n\tpath = extra.cfg\n\tpath = {(repo.path / '.git/more.cfg').as_posix()}\n"
                         '[includeIf "gitdir/i:**"]\n\tpath = extra.cfg\n')
    assert gitblob.read_blob(repo.path, repo.base_commit, OPS_PATH) == ops_text()
    assert _default(repo, 30).stdout == "commit\n"


def test_spot_reads_no_more_than_the_largest_drill_record(tmp, monkeypatch, capsys):
    repo = make_repo(tmp / "repo", {OPS_PATH: ops_text()})
    huge = tmp / "huge.json"
    huge.write_bytes(b"{" + b" " * 4_000_000 + b"}")
    asked = []
    real_open = open

    class Counted:
        def __init__(self, handle):
            self.handle = handle

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.handle.close()

        def read(self, size=-1):
            asked.append(size)
            return self.handle.read(size)

    def counted_open(path, *args, **kwargs):
        handle = real_open(path, *args, **kwargs)
        return Counted(handle) if os.path.normcase(str(path)) == os.path.normcase(str(huge)) else handle

    monkeypatch.setattr(cli, "open", counted_open, raising=False)
    code, _elapsed, out = _spot(tmp, repo, monkeypatch, spot=huge)
    assert code == 2
    largest = len(drill_record_bytes(spot_drill_dict(repo.base_commit)))
    assert asked and all(0 <= size <= largest + 1 for size in asked), asked
    assert "is not byte-identical to any --drill record" in capsys.readouterr().err
    assert not out.exists()
