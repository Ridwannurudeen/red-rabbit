"""Example tests for the argument checker (Requirement 3)."""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from redrabbit.mcpserver import argcheck
from redrabbit.mcpserver.argcheck import (
    LINE_DRILL_CHECKS,
    SIDE_EFFECT_CHECKS,
    CheckContext,
    check_arguments,
    check_out,
    check_path,
    check_wait,
    run_checks,
)
from redrabbit.mcpserver.framework import ToolSpec
from redrabbit.mcpserver.jobs import ToolFault

SPEC = ToolSpec(
    name="t",
    description="t",
    properties={
        "repo": {"type": "string"},
        "spec": {"type": "string"},
        "out": {"type": "string"},
        "gates": {"type": "array"},
        "seeds": {"type": "array"},
        "task": {"type": "string"},
        "wait_seconds": {"type": "integer"},
        "confirm_credits": {"type": "boolean"},
    },
    required=("repo",),
    credit=lambda a: True,
)

ABS = str(Path(tempfile.gettempdir()).resolve() / "x")


def fault(arguments, match):
    with pytest.raises(ToolFault, match=match):
        check_arguments(SPEC, arguments)


def test_valid_arguments_pass():
    got = check_arguments(SPEC, {"repo": ABS, "wait_seconds": 0, "task": "1.5"})
    assert got["repo"] == ABS


def test_missing_extra_and_wrong_type():
    fault({}, "missing required argument: repo")
    fault({"repo": ABS, "bogus": 1}, "undeclared argument: bogus")
    fault({"repo": 5}, "repo must be of type string")
    fault([], "JSON object")


@pytest.mark.parametrize("name", ["kiro_cli", "command", "env", "shell"])
def test_override_properties_are_undeclared(name):
    fault({"repo": ABS, name: "x"}, f"undeclared argument: {name}")


def test_path_faults():
    fault({"repo": ""}, "empty")
    fault({"repo": ABS + "a" * 5000}, "longer than")
    fault({"repo": ABS + "\x00"}, "NUL")
    fault({"repo": "relative/dir"}, "absolute")


def test_spec_may_be_relative():
    assert check_arguments(SPEC, {"repo": ABS, "spec": "specs/a"})["spec"] == "specs/a"


def test_missing_folder_is_reported_by_existence_check(tmp_path):
    ctx = CheckContext(spec=SPEC, arguments={"repo": str(tmp_path / "nope")})
    with pytest.raises(ToolFault, match="not an existing folder"):
        run_checks(LINE_DRILL_CHECKS, ctx)


def test_out_inside_repo(tmp_path):
    with pytest.raises(ToolFault, match="outside"):
        check_out(tmp_path / "sub", tmp_path)
    with pytest.raises(ToolFault, match="outside"):
        check_out(tmp_path, tmp_path)


def test_out_existing_file_and_non_empty_folder(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    f = tmp_path / "f.txt"
    f.write_text("x", encoding="utf-8")
    with pytest.raises(ToolFault, match="existing file"):
        check_out(f, repo)
    d = tmp_path / "d"
    d.mkdir()
    (d / "a").write_text("x", encoding="utf-8")
    with pytest.raises(ToolFault, match="non-empty"):
        check_out(d, repo)


def test_out_absent_or_empty_folder_passes(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    assert check_out(None, repo) is None
    empty = tmp_path / "e"
    empty.mkdir()
    assert check_out(empty, repo) is not None
    assert not (tmp_path / "new").exists()
    check_out(tmp_path / "new", repo)
    assert not (tmp_path / "new").exists()


@pytest.mark.parametrize("bad", [121, -1, 1.5, True, "5", None])
def test_wait_seconds_faults(bad):
    with pytest.raises(ToolFault):
        check_wait(bad)


def test_wait_seconds_bounds():
    assert check_wait(0) == 0
    assert check_wait(120) == 120
    fault({"repo": ABS, "wait_seconds": 121}, "wait_seconds")
    fault({"repo": ABS, "wait_seconds": True}, "wait_seconds")


@pytest.mark.parametrize("bad", [5, True, ["a"], "", "a b", "x" * 65])
def test_task_faults(bad):
    fault({"repo": ABS, "task": bad}, "task")


def test_gates_and_seeds_faults():
    fault({"repo": ABS, "gates": []}, "gates")
    fault({"repo": ABS, "gates": ["nope"]}, "unknown gate")
    fault({"repo": ABS, "gates": ["full", "full"]}, "twice")
    fault({"repo": ABS, "seeds": [True]}, "integers")
    fault({"repo": ABS, "seeds": [1, 1]}, "twice")


def test_credits_rule(tmp_path):
    repo = tmp_path
    for args in ({"repo": str(repo)}, {"repo": str(repo), "confirm_credits": False}):
        ctx = CheckContext(spec=SPEC, arguments=args, credit_flag=SPEC.credit)
        with pytest.raises(ToolFault, match="NOT STARTED"):
            run_checks(LINE_DRILL_CHECKS, ctx)
    ctx = CheckContext(
        spec=SPEC,
        arguments={"repo": str(repo), "confirm_credits": True},
        credit_flag=SPEC.credit,
    )
    run_checks(LINE_DRILL_CHECKS, ctx)


def test_check_order_and_side_effect_last():
    names = [c.__name__ for c in LINE_DRILL_CHECKS]
    assert names == [
        "check_shape",
        "check_path_values",
        "check_absolute",
        "check_numbers",
        "check_lists_and_task",
        "check_credits",
        "check_existence",
        "check_out_argument",
        "check_criteria_at_head",
        "check_clean_tree",
        "check_rabbit_filter",
    ]
    for name in names[:-1]:
        assert name not in SIDE_EFFECT_CHECKS
    assert names[-1] in SIDE_EFFECT_CHECKS


def test_first_fault_wins_and_later_hooks_do_not_run():
    ran = []
    ctx = CheckContext(
        spec=SPEC,
        arguments={"repo": "relative", "wait_seconds": 999},
        clean_tree=lambda c: ran.append("clean"),
        rabbit_filter=lambda c: ran.append("filter"),
    )
    with pytest.raises(ToolFault, match="absolute"):
        run_checks(LINE_DRILL_CHECKS, ctx)
    assert ran == []


def test_check_path_returns_path():
    assert check_path("repo", ABS, absolute=True) == Path(ABS)
    assert argcheck.is_inside(Path(ABS) / "a", ABS)
