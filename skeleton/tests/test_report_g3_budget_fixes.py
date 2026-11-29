"""Budget regressions: no order of includes slips past the include cap, every path walk is charged, and one --spot has one deadline."""

from __future__ import annotations

import os
import time

import pytest

from _report_g3 import OPS_PATH, ops_text, spot_drill_dict, write_rabbit_folder
from _report_support import drill_record_bytes, make_repo, temp_folder
from redrabbit import _guard
from redrabbit.report import cli, gitblob
from test_report_g3_include_fixes import (SLACK, TIMEOUT, _append_config, _capture, _default, _no_git, _spot,
                                          _spot_published, _timed, _trusted_read)

ROUTES = {"capture": _capture, "default": _default}
# Back-edges git never follows, which the checks follow first: a plain ``path`` of any section,
# and an include under a condition that never holds.
BACK_EDGES = {"plain path back-edge": ("[z]", 14, 4),
              "false includeIf back-edge": ('[includeIf "gitdir:NEVER_MATCHES_XYZ/"]', 8, 5)}


@pytest.fixture
def tmp():
    with temp_folder("rr-g3-budget-") as path:
        yield path


def _reverse_order_dag(tmp, back_section, width, depth):
    """A ~1 KB config: ``a{k}`` includes ``a{k-1}`` ``width`` times, and a back-edge makes the checks visit them leaf first."""
    repo = make_repo(tmp / "dag", {OPS_PATH: ops_text()})
    (repo.path / ".git/z_leaf.cfg").write_text("[ok]\n\tv = 1\n", encoding="ascii", newline="\n")
    for k in range(depth):
        lines = [f"{back_section}\n\tpath = a{k + 1}.cfg\n"] if k + 1 < depth else []
        target = "z_leaf.cfg" if k == 0 else f"a{k - 1}.cfg"
        lines.append("[include]\n" + f"\tpath = {target}\n" * width)
        (repo.path / f".git/a{k}.cfg").write_text("".join(lines), encoding="ascii", newline="\n")
    _append_config(repo, f"\n{back_section}\n\tpath = a0.cfg\n[include]\n\tpath = a{depth - 1}.cfg\n")
    return repo


@pytest.mark.parametrize("route", sorted(ROUTES))
@pytest.mark.parametrize("edge", sorted(BACK_EDGES))
def test_an_include_tree_visited_leaf_first_is_still_counted_in_full(tmp, monkeypatch, edge, route):
    repo = _reverse_order_dag(tmp, *BACK_EDGES[edge])
    if route == "capture":
        _trusted_read(monkeypatch, repo.path, repo.base_commit, repo.path / ".git", TIMEOUT)
        return
    _no_git(monkeypatch)
    outcome, elapsed = _timed(lambda: ROUTES[route](repo, 30))
    assert isinstance(outcome, _guard.GitRefused), outcome
    assert outcome.returncode == 128 and outcome.stdout == ""
    assert elapsed <= TIMEOUT + SLACK, f"{elapsed:.2f}s"


@pytest.mark.parametrize("edge", sorted(BACK_EDGES))
def test_an_include_tree_visited_leaf_first_cannot_hold_spot(tmp, monkeypatch, capsys, edge):
    repo = _reverse_order_dag(tmp, *BACK_EDGES[edge])
    code, elapsed, out = _spot(tmp, repo, monkeypatch)
    assert elapsed <= TIMEOUT + SLACK, f"{elapsed:.2f}s"
    _spot_published(code, out, capsys)


def test_an_include_loop_is_counted_as_deep_as_git_follows_it(tmp, monkeypatch):
    """Two files including each other twice: git opens 2 + 4 + ... + 1024 files before it stops at depth 10."""
    repo = make_repo(tmp, {OPS_PATH: ops_text()})
    (repo.path / ".git/a.cfg").write_text("[include]\n" + "\tpath = b.cfg\n" * 2, encoding="ascii", newline="\n")
    (repo.path / ".git/b.cfg").write_text("[include]\n" + "\tpath = a.cfg\n" * 2, encoding="ascii", newline="\n")
    _append_config(repo, '[includeIf "gitdir:NEVER_MATCHES_XYZ/"]\n\tpath = a.cfg\n')
    _trusted_read(monkeypatch, repo.path, repo.base_commit, repo.path / ".git")
    _no_git(monkeypatch)
    done = _default(repo, 5)
    assert isinstance(done, _guard.GitRefused), done
    assert f"more than {_guard.MAX_GIT_INCLUDES} includes" in done.stderr


def test_a_diamond_of_includes_stays_readable(tmp):
    repo = make_repo(tmp, {OPS_PATH: ops_text()})
    (repo.path / ".git/common.cfg").write_text("[user]\n\tname = x\n", encoding="ascii", newline="\n")
    for name in ("a", "b"):
        (repo.path / f".git/{name}.cfg").write_text("[include]\n\tpath = common.cfg\n", encoding="ascii", newline="\n")
    _append_config(repo, "[include]\n\tpath = a.cfg\n\tpath = b.cfg\n")
    assert gitblob.read_blob(repo.path, repo.base_commit, OPS_PATH) == ops_text()
    assert _default(repo, 30).stdout == "commit\n"


def _worktree_flood(tmp, count=12):
    """Plain ``worktrees/w*/gitdir`` files, each a 15,500-folder path the checks walk one folder at a time."""
    repo = make_repo(tmp / "worktrees", {OPS_PATH: ops_text()})
    for index in range(count):
        folder = repo.path / f".git/worktrees/w{index}"
        folder.mkdir(parents=True)
        (folder / "gitdir").write_text("a/" * 15_500 + "x\n", encoding="ascii", newline="\n")
    return repo


@pytest.mark.parametrize("route", sorted(ROUTES))
def test_a_worktree_gitdir_flood_is_refused_within_the_timeout(tmp, monkeypatch, route):
    repo = _worktree_flood(tmp)
    if route == "capture":
        _trusted_read(monkeypatch, repo.path, repo.base_commit, repo.path / ".git", TIMEOUT)
        return
    _no_git(monkeypatch)
    outcome, elapsed = _timed(lambda: ROUTES[route](repo, TIMEOUT))
    assert elapsed <= TIMEOUT + SLACK, f"{elapsed:.2f}s"
    assert isinstance(outcome, _guard.GitRefused), outcome


def test_a_worktree_gitdir_flood_cannot_hold_spot_past_its_timeout(tmp, monkeypatch, capsys):
    repo = _worktree_flood(tmp)
    code, elapsed, out = _spot(tmp, repo, monkeypatch)
    assert elapsed <= gitblob.TIMEOUT_SECONDS + SLACK, f"{elapsed:.2f}s"
    _spot_published(code, out, capsys)


def test_every_walk_of_one_path_is_charged_to_the_scan(tmp, monkeypatch):
    deep = str(tmp / ("a/" * 500 + "x"))
    scan = _guard._Scan(60)
    before = scan.components
    if os.name == "nt":
        # A path past the length limit is refused before it is walked, but the walk is
        # still charged to the scan budget first (the charge runs before the length rule).
        with pytest.raises(ValueError, match="path too long"):
            scan.reach(deep)
    else:
        assert not scan.reach(deep)
    assert before - scan.components >= 500
    monkeypatch.setattr(_guard, "MAX_WALK_COMPONENTS", 400)
    with pytest.raises(ValueError, match="path components"):
        _guard._Scan(60).reach(deep)


def test_one_spot_shares_one_deadline_across_its_git_calls(tmp, monkeypatch, capsys):
    """Each call may take most of the timeout; together they still end within it."""
    repo = make_repo(tmp, {OPS_PATH: ops_text()})
    real = _guard.run_git
    deadlines = []

    def slow(args, *rest, **kwargs):
        deadlines.append(kwargs.get("deadline"))
        end = kwargs.get("deadline") or time.monotonic() + 0.4
        time.sleep(max(0.0, min(0.4, end - time.monotonic())))
        return real(args, *rest, **kwargs)

    site = make_repo(tmp / "site")
    record = spot_drill_dict(repo.base_commit)
    drill = site.path / "drill.json"
    drill.write_bytes(drill_record_bytes(record))
    rabbits = write_rabbit_folder(site.path / "rabbits", record)
    monkeypatch.setattr(gitblob, "TIMEOUT_SECONDS", TIMEOUT)
    monkeypatch.setattr(_guard, "run_git", slow)
    code, elapsed = _timed(lambda: cli.main(["--out", str(site.path / "docs"), "--drill", str(drill), "--spot",
                                             str(drill), "--rabbits", str(rabbits), "--repo", str(repo.path)]))
    assert elapsed <= TIMEOUT + SLACK, f"{elapsed:.2f}s"
    assert len(set(deadlines)) == 1 and None not in deadlines, deadlines
    assert code == 2, capsys.readouterr().err


def test_a_deadline_already_past_refuses_before_git_starts(tmp, monkeypatch):
    repo = make_repo(tmp, {OPS_PATH: ops_text()})
    _no_git(monkeypatch)
    done = _guard.run_git(["cat-file", "-t", repo.base_commit], str(repo.path), timeout=30,
                          max_output_bytes=gitblob.MAX_METADATA_BYTES, deadline=time.monotonic() - 1)
    assert isinstance(done, _guard.GitRefused) and "timeout" in done.stderr, done
