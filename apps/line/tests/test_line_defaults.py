"""The Slice Drill's defaults: their values, and their equality with the engine's own."""

from __future__ import annotations

from _line_support import app_parse, legacy_parse

from line import defaults


def test_values() -> None:
    assert defaults.DEFAULT_GATES == ("examples", "full", "reviewer")
    assert defaults.DEFAULT_SEEDS == (0,)
    assert defaults.DEFAULT_KIRO_CLI == ("kiro-cli",)
    assert defaults.DEFAULT_PER_PROMISE == "3"
    assert defaults.RECORD_NAME == "drill-record.json"
    assert defaults.TEXT_NAME == "promise-map.txt"
    assert defaults.HTML_NAME == "promise-map.html"
    assert defaults.PLANTER_RECORD_NAME == "planter-record.json"
    assert (defaults.EXIT_OK, defaults.EXIT_FAILURE, defaults.EXIT_USAGE) == (0, 1, 2)


def test_file_names_and_gates_equal_the_engine() -> None:
    from redrabbit import drillcmd
    from redrabbit.inputs import GATE_NAMES
    from redrabbit.planter import plantrecord

    assert list(defaults.DEFAULT_GATES) == drillcmd.DEFAULT_GATES
    assert defaults.RECORD_NAME == drillcmd.RECORD_NAME
    assert defaults.TEXT_NAME == drillcmd.TEXT_NAME
    assert defaults.HTML_NAME == drillcmd.HTML_NAME
    assert defaults.PLANTER_RECORD_NAME == plantrecord.RECORD_FILE
    assert set(defaults.DEFAULT_GATES) <= set(GATE_NAMES)


def test_plant_defaults_equal_the_engine() -> None:
    from redrabbit.planter import cli as plantcli

    assert defaults.DEFAULT_KIRO_CLI == plantcli.DEFAULT_KIRO_CLI
    assert defaults.DEFAULT_PER_PROMISE == plantcli.PER_PROMISE_DEFAULT


def test_defaults_equal_the_legacy_parser_defaults() -> None:
    from line import cli

    drill = ["drill", "--repo", "r", "--spec", "s", "--rabbits", "b", "--out", "o"]
    legacy = legacy_parse(drill)
    ours = vars(cli.drill_namespace(app_parse(drill)))
    assert legacy is not None
    assert (ours["gates"], ours["seeds"], ours["kiro_cli"]) == (legacy.gates, legacy.seeds, legacy.kiro_cli)
    assert legacy.gates == list(defaults.DEFAULT_GATES)
    assert legacy.seeds == list(defaults.DEFAULT_SEEDS)
    assert legacy.kiro_cli == list(defaults.DEFAULT_KIRO_CLI)

    plant = ["plant", "--repo", "r", "--spec", "s", "--out", "o"]
    legacy = legacy_parse(plant)
    ours = vars(cli.plant_namespace(app_parse(plant)))
    assert legacy is not None
    assert ours["per_promise"] == legacy.per_promise == defaults.DEFAULT_PER_PROMISE
    assert ours["kiro_cli"] is None and legacy.kiro_cli is None
