"""A red baseline must not read as a finished, successful drill.

A red baseline exits 3 after writing the record and maps. Green baselines still exit 0, and
containment, headcount and input failures keep their higher-priority exit codes.

Real temporary repositories in the system temp dir. No test starts kiro-cli.
"""

from __future__ import annotations

import importlib
import json

import pytest

from _gitutil import git, install_containment
from _slice_world import World
from redrabbit import drillcmd
from redrabbit.drill import is_green
from redrabbit.headcount import HeadcountError
from redrabbit.mcpserver.jobs import JobInfo
from redrabbit.mcpserver.linetools import _finish_drill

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
    assert code == 3, err
    record = json.loads((red_world.out / "drill-record.json").read_text(encoding="utf-8"))
    assert record["planted_count"] == 0
    assert record["baseline_answers"]
    for name in ("promise-map.txt", "promise-map.html"):
        assert (red_world.out / name).read_text(encoding="utf-8")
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


def test_mcp_red_baseline_answer_explains_exit_3(red_world, capsys):
    code, _, _ = _run(red_world, capsys)
    assert code == 3
    info = JobInfo("test", "drill", str(red_world.out), str(red_world.out / "drill-record.json"))
    result = _finish_drill(info, code, "")
    fields = json.loads(result.text)
    assert result.is_error and fields["state"] == "failed"
    assert fields["exit_code"] == 3 and fields["record_written"]
    for gate in ("examples", "full"):
        assert f"NOT RATED: the {gate} gate" in fields["notice"]


def test_notice_lines_are_empty_for_a_record_without_a_red_baseline():
    class Record:
        baseline_answers: dict = {}

    assert drillcmd.red_baseline_lines(Record()) == []


def test_one_red_baseline_among_green_baselines_exits_3(monkeypatch, capsys):
    w = World(install=False)
    try:
        (w.repo / "test_full_only.py").write_text(
            "import pytest\n\n@pytest.mark.hypothesis\ndef test_red():\n    assert False\n",
            encoding="utf-8",
        )
        git(w.repo, "add", "test_full_only.py")
        git(w.repo, "commit", "-q", "-m", "red full baseline")
        install_containment(w.repo)
        w.env(monkeypatch)
        code, out, err = _run(w, capsys)
        assert code == 3, err
        assert "some gates were not rated" in out
        assert "NOT RATED: the full gate" in out
        assert "NOT RATED: the examples gate" not in out
        for name in ("drill-record.json", "promise-map.txt", "promise-map.html"):
            assert (w.out / name).is_file()
    finally:
        w.close()


def test_headcount_failure_with_a_red_baseline_keeps_exit_1(red_world, monkeypatch, capsys):
    def fail_headcount(repo, record):
        assert record.baseline_answers
        assert all(not is_green(a) for a in record.baseline_answers.values())
        raise HeadcountError("forced headcount failure")

    monkeypatch.setattr(drillcmd, "run_headcount", fail_headcount)
    code, _, err = _run(red_world, capsys)
    assert code == 1
    assert "forced headcount failure" in err
    assert json.loads((red_world.out / "drill-record.json").read_text(encoding="utf-8"))
    assert not (red_world.out / "promise-map.txt").exists()
    assert not (red_world.out / "promise-map.html").exists()


@pytest.mark.parametrize("extra", [("--seeds", "0", "0"), ()], ids=["input", "credits"])
def test_refusal_with_a_red_repository_keeps_exit_2(red_world, capsys, extra):
    code = replay_module.main(red_world.argv(*extra, agent=False, confirm=False))
    cap = capsys.readouterr()
    assert code == 2, cap.err
    assert not red_world.out.exists()
