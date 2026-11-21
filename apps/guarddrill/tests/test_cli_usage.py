"""Usage faults of the drill command: exit 2, nothing written, check order, no guard found."""

from __future__ import annotations

import json

import pytest

import _support
from guarddrill import cli


@pytest.fixture
def project():
    repo = _support.make_git_repo()
    _support.write_agent_file(
        repo, "agent.json",
        _support.agent_config([_support.permission_rule("fs_write", ["**/.env"], "deny")]),
    )
    yield repo
    _support.remove_tempdir(repo.parent)


@pytest.fixture
def out_dir():
    folder = _support.make_tempdir("rrgd-usageout-")
    yield folder / "out"
    _support.remove_tempdir(folder)


def _drill(project, out, *extra):
    return cli.main(["drill", "--project", str(project), "--out", str(out), *extra])


def test_out_equal_to_project_is_refused_naming_both(project, capsys):
    assert _drill(project, project) == 2
    err = capsys.readouterr().err
    assert str(project) in err


def test_out_inside_project_wins_over_unknown_rule(project, capsys):
    out = project / "inside"
    assert _drill(project, out, "--rule", "ghost") == 2
    err = capsys.readouterr().err
    assert str(out) in err and "ghost" not in err
    assert not out.exists()


def test_unknown_rule_wins_over_bad_cases_from(project, out_dir, capsys):
    assert _drill(project, out_dir, "--rule", "ghost", "--cases-from", str(project.parent / "none.json")) == 2
    err = capsys.readouterr().err
    assert "ghost" in err and "--cases-from" not in err
    assert not out_dir.exists()


def test_one_unknown_rule_among_known_is_refused_and_lists_known(project, out_dir, capsys):
    assert _drill(project, out_dir, "--rule", ".kiro/agents/agent.json#rule0", "--rule", "ghost") == 2
    err = capsys.readouterr().err
    assert "ghost" in err and ".kiro/agents/agent.json#rule0" in err
    assert not out_dir.exists()


def test_duplicated_rule_counts_once(project, out_dir, capsys):
    rule = ".kiro/agents/agent.json#rule0"
    assert _drill(project, out_dir / "a", "--rule", rule) == 0
    once = capsys.readouterr().out.rstrip("\n").splitlines()[-1]
    assert _drill(project, out_dir / "b", "--rule", rule, "--rule", rule) == 0
    twice = capsys.readouterr().out.rstrip("\n").splitlines()[-1]
    assert once.split(" ", 1)[1] == twice.split(" ", 1)[1]


def test_cases_from_that_is_not_json_is_refused(project, out_dir, capsys):
    bad = project.parent / "bad.json"
    bad.write_text("{ nope", encoding="utf-8", newline="\n")
    assert _drill(project, out_dir, "--cases-from", str(bad)) == 2
    err = capsys.readouterr().err
    assert "--cases-from" in err and "bad.json" in err
    assert not out_dir.exists()


def test_cases_from_that_fails_the_codec_is_refused(project, out_dir, capsys):
    bad = project.parent / "wrong.json"
    bad.write_text(json.dumps({"hello": 1}), encoding="utf-8", newline="\n")
    assert _drill(project, out_dir, "--cases-from", str(bad)) == 2
    assert "--cases-from" in capsys.readouterr().err
    assert not out_dir.exists()


def test_cases_from_with_unknown_rule_id_names_it(project, out_dir, capsys):
    first = out_dir.parent / "first"
    assert _drill(project, first) == 0
    capsys.readouterr()
    other = _support.make_git_repo()
    try:
        # A project with no guards: the recorded Rule_Ids are not found by Discovery.
        assert _drill(other, out_dir, "--cases-from", str(first / "guard-drill-record.json")) == 2
        err = capsys.readouterr().err
        assert "--cases-from" in err and ".kiro/agents/agent.json#rule0" in err
        assert not out_dir.exists()
    finally:
        _support.remove_tempdir(other.parent)


def test_no_guard_found_exits_0_with_a_record_and_a_map(out_dir, capsys):
    bare = _support.make_git_repo()
    try:
        assert _drill(bare, out_dir) == 0
        out = capsys.readouterr().out
        assert out.rstrip("\n").splitlines()[-1] == f"out={out_dir} rules=0 rabbits=0 answers=0"
        assert (out_dir / cli.MAP_NAME).is_file()
    finally:
        _support.remove_tempdir(bare.parent)


def test_usage_fault_writes_nothing_into_the_project(project, out_dir):
    before = sorted(p.relative_to(project).as_posix() for p in project.rglob("*") if ".git" not in p.parts)
    assert _drill(project, out_dir, "--timeout", "0") == 2
    after = sorted(p.relative_to(project).as_posix() for p in project.rglob("*") if ".git" not in p.parts)
    assert before == after and not out_dir.exists()
