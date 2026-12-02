"""A red baseline must not read as a finished, successful drill.

The drill's exit codes are documented in README.md and are not changed here: exit code 0 still means
the drill finished and the headcount passed, whatever the verdicts. What changes is the output: it
says in plain words that a gate was not rated, why, and that no rabbit was tested.

Real temporary repositories in the system temp dir. No test starts kiro-cli.
"""

from __future__ import annotations

import importlib

import pytest

from _gitutil import git, install_containment
from _slice_world import World
from redrabbit import drillcmd

replay_module = importlib.import_module("redrabbit.replay")


@pytest.fixture
def red_world(monkeypatch):
    """A world whose clean base commit fails its own test, so every baseline is red."""
    w = World(install=False)
    broken = (w.repo / "test_mod.py").read_text(encoding="utf-8").replace("== 1", "== 99", 1)
    (w.repo / "test_mod.py").write_text(broken, encoding="utf-8")
    git(w.repo, "add", "test_mod.py")
    git(w.repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "red base")
    install_containment(w.repo)
    w.env(monkeypatch)
    yield w
    w.close()


def _run(world, capsys, *extra):
    code = replay_module.main(world.argv("--gates", "examples", "full", *extra, agent=False))
    cap = capsys.readouterr()
    return code, cap.out, cap.err


def test_a_red_baseline_says_nothing_was_rated_and_why(red_world, capsys):
    code, out, err = _run(red_world, capsys)
    assert code == 0, err  # the documented exit code for a finished drill is kept
    assert "drill complete" not in out
    for gate in ("examples", "full"):
        assert f"NOT RATED: the {gate} gate" in out
    assert "nothing was rated" in out
    assert "baseline was red" in out
    assert "no rabbit was tested" in out
    assert "pytest exited with code" in out or "exit code 1" in out
    assert "written to" in out  # where the record is


def test_a_green_baseline_still_reads_complete(capsys, monkeypatch):
    w = World()
    try:
        w.env(monkeypatch)
        code, out, err = _run(w, capsys)
        assert code == 0, err
        assert "drill complete" in out
        assert "NOT RATED:" not in out
        assert "nothing was rated" not in out
    finally:
        w.close()


def test_notice_lines_are_empty_for_a_record_without_a_red_baseline():
    class Record:
        baseline_answers: dict = {}

    assert drillcmd.red_baseline_lines(Record()) == []
