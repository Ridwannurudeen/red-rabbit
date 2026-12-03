"""Tests added for the Guard Drill exhibit: the four ``drill`` command promises the before tests missed.

Each test states one acceptance criterion of ``.kiro/specs/guard-drill/requirements.md``,
Requirement 1. ``cli.run_drill`` is replaced by a stand-in that records the options it gets, so
no gate runs and the tests stay fast.
"""

from __future__ import annotations

import pytest

import _support
from guarddrill import cli
from guarddrill.runner import DrillResult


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
    folder = _support.make_tempdir("rrgd-afterout-")
    yield folder / "out"
    _support.remove_tempdir(folder)


@pytest.fixture
def seen(monkeypatch):
    options = []

    def stand_in(opts):
        options.append(opts)
        return DrillResult(exit_code=1, message="stand-in failure")

    monkeypatch.setattr(cli, "run_drill", stand_in)
    return options


def _drill(project, out, *extra):
    return cli.main(["drill", "--project", str(project), "--out", str(out), *extra])


def test_default_timeout_is_30_seconds(project, out_dir, seen):
    # Requirement 1.3
    _drill(project, out_dir)
    assert seen[0].timeout == 30.0


def test_rule_given_twice_is_drilled_once(project, out_dir, seen):
    # Requirement 1.4
    rule = ".kiro/agents/agent.json#rule0"
    _drill(project, out_dir, "--rule", rule, "--rule", rule)
    assert seen[0].rules == (rule,)


def test_failed_drill_exits_with_code_1_and_prints_the_message(project, out_dir, seen, capsys):
    # Requirement 1.13
    assert _drill(project, out_dir) == 1
    assert "stand-in failure" in capsys.readouterr().err


def test_timeout_of_exactly_3600_is_accepted(project, out_dir, seen):
    # Requirement 1.15
    _drill(project, out_dir, "--timeout", "3600")
    assert seen and seen[0].timeout == 3600.0