"""Include regressions: an include the checks cannot place, or a flood of aliased includes, stops git before it starts."""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

import pytest

from _report_g3 import OPS_PATH, ops_text, spot_drill_dict, write_rabbit_folder
from _report_support import drill_record_bytes, make_repo
from redrabbit import _guard
from redrabbit.report import cli, gitblob
from test_report_g3_longpath_fixes import short_root

TIMEOUT = 1.0
SLACK = 1.0
NETWORK_TARGET = "//192.0.2.1/attacker-share/pwn.cfg"
NETWORK_INCLUDE = f"[include]\n\tpath = {NETWORK_TARGET}\n"

# The cap refusals the include checks can stop an alias flood with. Which one fires depends on the
# platform (Windows merges the aliased spellings; Linux walks each one distinctly) and on the
# machine's speed, so the floods accept any of them.
CAP_MESSAGES = ("includes", "files", "path components", "timeout")


@pytest.fixture
def tmp(short_root):
    yield Path(short_root)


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
        if any(os.path.normcase(str(value)).startswith(hostile)
               for value in (kwargs.get("cwd", ""), (kwargs.get("env") or {}).get("GIT_DIR", ""))):
            pytest.fail("Git started")
        return real_popen(*args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", popen)
    started = time.perf_counter()
    code = cli.main(["--out", str(out), "--drill", str(drill), "--spot", str(spot or drill),
                     "--rabbits", str(rabbits), "--repo", str(repo.path)])
    return code, time.perf_counter() - started, out


def _spot_published(code, out, capsys):
    """The run wrote the spot page, with excerpts of the repository's own committed file."""
    assert code == 0, capsys.readouterr().err
    assert "return a + " in (out / "spot.html").read_text(encoding="utf-8")


def _trusted_reads(monkeypatch, *folders):
    """Record each git child; fail one whose folder, git dir, argv or environment, but its object store, is in ``folders``."""
    seen, real_popen = [], subprocess.Popen
    marks = [os.path.normcase(str(folder)) for folder in folders]

    def popen(*args, **kwargs):
        env = kwargs.get("env") or {}
        named = [kwargs.get("cwd", ""), *args[0], *(value for key, value in env.items() if key != "GIT_OBJECT_DIRECTORY")]
        reached = [value for value in named if any(mark in os.path.normcase(str(value)) for mark in marks)]
        if reached:
            pytest.fail(f"Git started with the repository in reach: {reached}")
        seen.append(kwargs)
        return real_popen(*args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", popen)
    return seen


def _trusted_read(monkeypatch, root, commit, common, timeout=5):
    """A bounded ``cat-file -t``: one git, in a git dir of its own with only ``common``'s objects, reads the commit in time."""
    seen = _trusted_reads(monkeypatch, root, os.path.dirname(common))
    outcome, elapsed = _timed(lambda: _guard.run_git(["cat-file", "-t", commit], str(root), timeout=timeout,
                                                     max_output_bytes=gitblob.MAX_METADATA_BYTES))
    assert not isinstance(outcome, (_guard.GitRefused, subprocess.TimeoutExpired)), outcome
    assert (outcome.returncode, outcome.stdout) == (0, "commit\n"), outcome
    assert elapsed <= timeout + SLACK, f"{elapsed:.2f}s"
    assert len(seen) == 1, seen
    env = seen[0]["env"]
    assert os.path.normcase(env["GIT_OBJECT_DIRECTORY"]) == os.path.normcase(os.path.join(str(common), "objects"))
    assert "GIT_COMMON_DIR" not in env and "GIT_WORK_TREE" not in env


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
    if route == "capture":
        _trusted_read(monkeypatch, repo.path, repo.base_commit, repo.path / ".git")
        return
    _no_git(monkeypatch)
    done = _default(repo, 5)
    assert isinstance(done, _guard.GitRefused), done
    assert done.returncode == 128 and done.stdout == ""
    assert "depends on the current drive or folder" in done.stderr


@windows_only
@pytest.mark.parametrize("form", PLACELESS)
def test_an_include_that_depends_on_the_current_drive_or_folder_cannot_reach_spot(tmp, monkeypatch, capsys, form):
    repo = _placeless(tmp, form, "[include]")
    code, _elapsed, out = _spot(tmp, repo, monkeypatch)
    _spot_published(code, out, capsys)


@windows_only
def test_an_absolute_drive_include_is_still_followed_and_checked(tmp, monkeypatch):
    repo = make_repo(tmp / "absolute", {OPS_PATH: ops_text()})
    (repo.path / "evil_cwd.cfg").write_text(NETWORK_INCLUDE, encoding="ascii", newline="\n")
    _append_config(repo, f"\n[include]\n\tpath = {(repo.path / 'evil_cwd.cfg').as_posix()}\n")
    _trusted_read(monkeypatch, repo.path, repo.base_commit, repo.path / ".git")
    _no_git(monkeypatch)
    done = _default(repo, 5)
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


def _long_spelling(repo):
    """The raw include spelling ``.git/../d/.../d/p0.cfg`` git resolves to the ``d`` chain, name-side down to the physical file."""
    return "/".join([".."] + ["d"] * 60 + ["p0.cfg"])


def _deep_scratch(tmp):
    """A folder deep enough that a repo under it makes the raw include spelling reach 260.

    The raw spelling is 8 characters longer than its ``.git/../``-collapsed form (the
    length of ``.git/../``). Nest the repo so ``len(repo)`` lands in ``[125, 132]``:
    the raw spelling is then at least 260 while the collapsed one stays under it,
    whatever the machine's TEMP length. Each ``/d`` step moves two characters, so the
    loop stops at the first length whose raw spelling crosses 260 (125 or 126).
    """
    base = tmp
    while len(str(base)) + len(os.sep + "repo") < 125:
        base = base / "d"
    return base


def _long_alias_flood(tmp, network=False):
    """The plain alias flood under a deep scratch folder, so the raw spelling crosses 260."""
    repo = make_repo(_deep_scratch(tmp), {OPS_PATH: ops_text()})
    deep = repo.path
    for _ in range(60):
        deep = deep / "d"
    deep.mkdir(parents=True)
    _append_config(repo, "[include]\n\tpath = " + _long_spelling(repo) + "\n" + _network_last(repo, network))
    (deep / "p0.cfg").write_text("[include]\n" + "".join(f"path=x{index}/../a\n" for index in range(4000)),
                                 encoding="ascii", newline="\n")
    return repo


def _long_nested_network(tmp):
    """A config reached only through the raw ``.git/../`` spelling that nests a network include."""
    repo = make_repo(_deep_scratch(tmp), {OPS_PATH: ops_text()})
    deep = repo.path
    for _ in range(60):
        deep = deep / "d"
    deep.mkdir(parents=True)
    (deep / "p0.cfg").write_text(NETWORK_INCLUDE, encoding="ascii", newline="\n")
    _append_config(repo, "[include]\n\tpath = " + _long_spelling(repo) + "\n")
    return repo


def _assert_long_spelling(repo):
    """Assert the fixture's raw include spelling reaches 260 while its collapsed spelling stays under."""
    raw = os.path.join(str(repo.path), ".git", _long_spelling(repo))
    assert len(raw) >= 260, f"raw include spelling is only {len(raw)} characters: {raw}"
    assert len(os.path.normpath(raw)) < 260, f"collapsed spelling is {len(os.path.normpath(raw))} characters"
    return raw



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
    if route == "capture":
        _trusted_read(monkeypatch, repo.path, repo.base_commit, repo.path / ".git", TIMEOUT)
        return
    _no_git(monkeypatch)
    outcome, elapsed = _timed(lambda: _default(repo, TIMEOUT))
    assert elapsed <= TIMEOUT + SLACK, f"{flood} {route}: {elapsed:.2f}s"
    assert isinstance(outcome, _guard.GitRefused), outcome
    assert any(cap in outcome.stderr for cap in CAP_MESSAGES), outcome.stderr


@pytest.mark.parametrize("flood", ["plain alias flood"])
def test_an_include_alias_flood_at_a_long_path_is_refused_within_the_timeout(tmp, monkeypatch, flood):
    """The same alone-flood, but the raw ``.git/../`` spelling crosses 260 while the file stays under.

    The machine's TEMP length must not decide the bug: the fixture nests the repo deep
    enough on its own (``_deep_scratch``). On the bug, the guard reads the raw spelling
    as absent and reaches the git launch; ``_no_git`` then fails with "Git started".
    """
    repo = _long_alias_flood(tmp, network=False)
    _assert_long_spelling(repo)
    _no_git(monkeypatch)
    outcome, elapsed = _timed(lambda: _default(repo, TIMEOUT))
    assert elapsed <= TIMEOUT + SLACK, f"{flood} long path: {elapsed:.2f}s"
    assert isinstance(outcome, _guard.GitRefused), outcome
    assert outcome.returncode == 128 and outcome.stdout == ""
    if os.name == "nt":
        assert "path too long" in outcome.stderr, outcome.stderr
    else:
        assert any(cap in outcome.stderr for cap in CAP_MESSAGES), outcome.stderr


def test_a_nested_network_include_through_a_long_spelling_is_refused(tmp, monkeypatch):
    """A config git reaches only through the raw ``.git/../`` spelling that nests a network include.

    The fake UNC value is data only: ``network_path`` detects it by shape and nothing
    resolves it. Git must never start.
    """
    repo = _long_nested_network(tmp)
    _assert_long_spelling(repo)
    _no_git(monkeypatch)
    done = _default(repo, 5)
    assert isinstance(done, _guard.GitRefused), done
    assert done.returncode == 128 and done.stdout == ""
    if os.name == "nt":
        assert "path too long to check safely" in done.stderr, done.stderr
    else:
        assert "names a network or device path" in done.stderr, done.stderr


@pytest.mark.parametrize("route", ["capture", "default"])
@pytest.mark.parametrize("flood", sorted(FLOODS))
def test_an_include_alias_flood_is_refused_within_the_timeout(tmp, monkeypatch, flood, route):
    repo = FLOODS[flood](tmp)
    if route == "capture":
        _trusted_read(monkeypatch, repo.path, repo.base_commit, repo.path / ".git", TIMEOUT)
        return
    _no_git(monkeypatch)
    outcome, elapsed = _timed(lambda: _default(repo, TIMEOUT))
    assert elapsed <= TIMEOUT + SLACK, f"{flood} {route}: {elapsed:.2f}s"
    assert isinstance(outcome, _guard.GitRefused), outcome
    assert outcome.returncode == 128 and outcome.stdout == ""


@pytest.mark.parametrize("flood", sorted(FLOODS))
def test_an_include_alias_flood_cannot_hold_spot_past_the_blob_timeout(tmp, monkeypatch, capsys, flood):
    repo = FLOODS[flood](tmp)
    monkeypatch.setattr(gitblob, "TIMEOUT_SECONDS", TIMEOUT)
    code, elapsed, out = _spot(tmp, repo, monkeypatch)
    assert elapsed <= TIMEOUT + SLACK, f"{flood}: {elapsed:.2f}s"
    _spot_published(code, out, capsys)


def test_an_include_alias_flood_cannot_hold_spot_past_the_default_blob_timeout(tmp, monkeypatch, capsys):
    repo = _junction_alias_flood(tmp)
    code, elapsed, out = _spot(tmp, repo, monkeypatch)
    assert elapsed <= gitblob.TIMEOUT_SECONDS + SLACK, f"{elapsed:.2f}s"
    _spot_published(code, out, capsys)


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
