"""The README command lines of the Slice Drill parse with the app's own parser."""

from __future__ import annotations

import re
import shlex
from pathlib import Path

import pytest
from _line_support import REPO, app_parse

from line import cli

READMES = [REPO / "README.md", REPO / "apps" / "line" / "README.md"]
LINE_COMMAND = re.compile(r"^\s*python -m line (?P<rest>.+?)\s*$")
PLACEHOLDER = re.compile(r"<[^<>]+>")


def _command_lines(path: Path) -> list[str]:
    lines = []
    in_block = False
    for raw in path.read_text(encoding="utf-8").splitlines():
        if raw.strip().startswith("```"):
            in_block = not in_block
            continue
        if in_block:
            m = LINE_COMMAND.match(raw)
            if m:
                lines.append(m.group("rest"))
    return lines


def _argv(rest: str) -> list[str]:
    # A placeholder such as <repo> becomes one word. Integers stay integers.
    def fill(match: re.Match) -> str:
        return "1" if match.group(0) in ("<code>",) else "placeholder"

    return shlex.split(PLACEHOLDER.sub(fill, rest), posix=True)


def test_the_readmes_exist_for_the_new_folders() -> None:
    for folder in (REPO / "apps" / "line", REPO / "apps" / "line" / "line", REPO / "apps" / "line" / "tests"):
        assert (folder / "README.md").is_file(), folder


@pytest.mark.parametrize("path", READMES, ids=lambda p: p.relative_to(REPO).as_posix())
def test_every_documented_line_command_parses(path: Path) -> None:
    lines = _command_lines(path)
    assert lines, f"{path.name} shows no `python -m line` command"
    for rest in lines:
        argv = _argv(rest)
        assert argv[0] in cli.SUBCOMMANDS, rest
        assert app_parse(argv) is not None, rest


def test_the_documented_commands_cover_plant_drill_and_render() -> None:
    seen = {_argv(rest)[0] for path in READMES for rest in _command_lines(path)}
    assert {"plant", "drill", "render"} <= seen


@pytest.mark.parametrize("path", READMES, ids=lambda p: p.relative_to(REPO).as_posix())
def test_every_documented_drill_that_spends_credits_confirms_them(path: Path) -> None:
    """line-app Requirement 11.5: no documented drill exits 2 for want of the flag."""
    from redrabbit.inputs import gates_spend_credits

    drills = [rest for rest in _command_lines(path) if _argv(rest)[0] == "drill"]
    assert drills, f"{path.name} shows no `python -m line drill` command"
    for rest in drills:
        args = app_parse(_argv(rest))
        assert args is not None, rest
        gates = cli.drill_namespace(args).gates
        if gates_spend_credits(gates):
            assert args.confirm_credits is True, rest


def test_the_app_readme_states_the_credit_rule() -> None:
    text = (REPO / "apps" / "line" / "README.md").read_text(encoding="utf-8")
    assert "--confirm-credits" in text and "exits with code 2" in text
    assert "gates_spend_credits" in text


def test_the_readme_of_the_app_names_the_power_and_the_engine_entry_point() -> None:
    text = (REPO / "apps" / "line" / "README.md").read_text(encoding="utf-8")
    assert "redrabbit-mcp" in text and "python -m redrabbit" in text
    assert "python -m line" in text


def test_the_root_readme_puts_the_app_on_the_module_path() -> None:
    text = (REPO / "README.md").read_text(encoding="utf-8")
    assert "apps\\line" in text and "apps/line" in text
