"""The parser of the Slice Drill: options, refusals, help, and the entry point."""

from __future__ import annotations

from pathlib import Path

import pytest
from _line_support import app_parse, run_child

from line import cli

DRILL = ["drill", "--repo", "r", "--spec", "s", "--rabbits", "b", "--out", "o"]
PLANT = ["plant", "--repo", "r", "--spec", "s", "--out", "o"]
RENDER = ["render", "--record", "x.json", "--out", "o"]


def test_subcommands_are_the_four() -> None:
    assert cli.SUBCOMMANDS == ("plant", "drill", "render", "acceptance")
    text = cli.build_parser().format_help()
    for name in cli.SUBCOMMANDS:
        assert name in text
    for name in ("replay", "live", "containment"):
        assert f" {name} " not in text


def test_drill_options_parse_with_types() -> None:
    args = app_parse(
        DRILL + ["--gates", "examples", "full", "--seeds", "1", "2", "--reviewer-agent", "a.json",
                 "--kiro-cli", "py", "x.py"]
    )
    assert args.repo == Path("r") and args.rabbits == Path("b")
    assert args.gates == ["examples", "full"] and args.seeds == [1, 2]
    assert args.reviewer_agent == Path("a.json") and args.kiro_cli == ["py", "x.py"]


def test_drill_confirm_credits_is_a_valueless_flag() -> None:
    """line-app Requirement 5.1 and 5.6: true when given, false when absent, no value."""
    assert app_parse(DRILL).confirm_credits is False
    assert cli.drill_namespace(app_parse(DRILL)).confirm_credits is False
    given = app_parse(DRILL + ["--confirm-credits"])
    assert given.confirm_credits is True
    assert cli.drill_namespace(given).confirm_credits is True
    assert app_parse(DRILL + ["--confirm-credits=yes"]) is None


@pytest.mark.parametrize("prefix, abbrev", [(DRILL, "--confirm"), (DRILL, "--c"), (PLANT, "--confirm")])
def test_abbreviations_of_confirm_credits_are_refused(prefix, abbrev) -> None:
    """A prefix of ``--confirm-credits`` never turns the flag on: exact spelling only."""
    assert app_parse(prefix + [abbrev]) is None, abbrev


def test_drill_confirm_credits_reads_no_environment(monkeypatch) -> None:
    for key in ("RR_CONFIRM_CREDITS", "REDRABBIT_CONFIRM_CREDITS", "CONFIRM_CREDITS",
                "LINE_CONFIRM_CREDITS"):
        monkeypatch.setenv(key, "1")
    assert cli.drill_namespace(app_parse(DRILL)).confirm_credits is False


def test_plant_options_parse() -> None:
    args = app_parse(
        PLANT + ["--confirm-credits", "--controls", "--per-promise", "2", "--promise", "AC-1",
                 "--promise", "AC-2", "--kiro-cli", "py", "x.py"]
    )
    assert args.confirm_credits is True and args.controls is True
    assert args.per_promise == "2" and args.promise == ["AC-1", "AC-2"]
    assert args.kiro_cli == ["py", "x.py"]


def test_plant_kiro_cli_may_be_empty_so_the_engine_names_it() -> None:
    args = app_parse(PLANT + ["--kiro-cli"])
    assert args.kiro_cli == []
    assert cli.plant_namespace(args).kiro_cli == []


@pytest.mark.parametrize(
    "argv",
    [
        ["drill", "--repo", "r"],
        ["plant", "--repo", "r", "--spec", "s"],
        ["render", "--record", "x"],
        ["drill", *DRILL[1:], "--seeds", "x"],
        ["drill", *DRILL[1:], "--bogus"],
        ["nothing"],
    ],
)
def test_refused_command_lines_exit_2_with_one_error_line(argv, capsys) -> None:
    assert cli.main(argv) == 2
    err = capsys.readouterr().err
    assert "line: error:" in err and "Traceback" not in err
    assert "\nsubcommands:" not in err


def test_no_subcommand_exits_2_and_lists_them(capsys) -> None:
    assert cli.main([]) == 2
    err = capsys.readouterr().err
    assert "{plant,drill,render,acceptance}" in err


def test_acceptance_without_an_action_exits_2(capsys) -> None:
    assert cli.main(["acceptance"]) == 2
    assert "{commands,check,set}" in capsys.readouterr().err


@pytest.mark.parametrize(
    "argv",
    [["--help"], ["-h"], ["drill", "--help"], ["plant", "-h"], ["render", "--help"],
     ["acceptance", "--help"], ["acceptance", "set", "-h"]],
)
def test_help_exits_0(argv, capsys) -> None:
    assert cli.main(argv) == 0
    assert "usage: " in capsys.readouterr().out


def test_namespace_builders_use_the_engine_attribute_names() -> None:
    drill = vars(cli.drill_namespace(app_parse(DRILL)))
    assert set(drill) == {"repo", "spec", "rabbits", "out", "gates", "seeds", "reviewer_agent",
                          "kiro_cli", "confirm_credits"}
    plant = vars(cli.plant_namespace(app_parse(PLANT)))
    assert set(plant) == {"repo", "spec", "out", "confirm_credits", "controls", "per_promise",
                          "promise", "kiro_cli"}
    assert set(vars(cli.render_namespace(app_parse(RENDER)))) == {"record", "out"}


def test_entry_point_help_runs_as_a_child_process() -> None:
    proc = run_child("-m", "line", "--help")
    assert proc.returncode == 0, proc.stderr
    assert "plant" in proc.stdout and "acceptance" in proc.stdout


def test_entry_point_refusal_exits_2_as_a_child_process() -> None:
    proc = run_child("-m", "line", "drill")
    assert proc.returncode == 2
    assert "line: error:" in proc.stderr


def test_legacy_entry_still_lists_its_commands() -> None:
    proc = run_child("-m", "redrabbit", "--help")
    assert proc.returncode == 0, proc.stderr
    for name in ("replay", "drill", "render", "plant"):
        assert name in proc.stdout
