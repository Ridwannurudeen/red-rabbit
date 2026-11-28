"""The Kiro power in apps/line/power keeps reaching an engine entry point that exists."""

from __future__ import annotations

import importlib
import json
import tomllib
from pathlib import Path

from _line_support import REPO, app_parse, legacy_parse

POWER = REPO / "apps" / "line" / "power"
PINNED_FILES = [
    "README.md",
    "TRIALS.md",
    "mcp.json",
    "plugin.json",
    "skills/drill/SKILL.md",
    "skills/map/SKILL.md",
]


def _power_files() -> list[str]:
    return sorted(p.relative_to(POWER).as_posix() for p in POWER.rglob("*") if p.is_file())


def test_the_power_holds_exactly_its_pinned_files() -> None:
    assert _power_files() == sorted(PINNED_FILES)


def test_the_power_starts_the_engine_console_script() -> None:
    with open(POWER / "mcp.json", encoding="utf-8") as fh:
        config = json.load(fh)
    servers = config["mcpServers"]
    assert [s["command"] for s in servers.values()] == ["redrabbit-mcp"]


def test_the_console_script_exists_and_its_target_imports() -> None:
    text = (REPO / "skeleton" / "pyproject.toml").read_text(encoding="utf-8")
    scripts = tomllib.loads(text)["project"]["scripts"]
    target = scripts["redrabbit-mcp"]
    module_name, _, attr = target.partition(":")
    assert callable(getattr(importlib.import_module(module_name), attr))


def test_the_server_child_commands_start_the_engine_entry_point() -> None:
    from redrabbit.mcpserver import childcmd

    drill = childcmd.drill_argv("r", "s", "b", "o", gates=["examples"], seeds=[0], reviewer_agent="a.json")
    plant = childcmd.plant_argv("r", "s", "o", per_promise=2, promise=["AC-1"], controls=True,
                                confirm_credits=True)
    assert drill[1:4] == ["-m", "redrabbit", "drill"]
    assert plant[1:4] == ["-m", "redrabbit", "plant"]


def test_the_server_child_commands_are_accepted_by_both_parsers() -> None:
    from redrabbit.mcpserver import childcmd

    drill = childcmd.drill_argv("r", "s", "b", "o", gates=["examples", "full"], seeds=[0, 1],
                                reviewer_agent="a.json")[3:]
    plant = childcmd.plant_argv("r", "s", "o", per_promise=2, promise=["AC-1", "AC-2"], controls=True,
                                confirm_credits=True)[3:]
    for argv in (drill, plant):
        assert legacy_parse(argv) is not None and app_parse(argv) is not None
        assert vars(app_parse(argv)).keys() == vars(legacy_parse(argv)).keys()
