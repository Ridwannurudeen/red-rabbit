"""The ``plant`` tool against the real planter argument parser.

The child command line that ``plant`` builds must parse with the parser of
``python -m redrabbit plant`` (``redrabbit.planter.cli``). A fake launcher records
the command line, so no pipeline and no kiro-cli ever starts.
"""

from __future__ import annotations

import argparse
import json
import sys

import pytest

from _mcp_client import tmp_no_onedrive  # noqa: F401  (fixture)
from redrabbit.mcpserver import childcmd, linetools
from redrabbit.mcpserver.framework import ToolCall
from redrabbit.mcpserver.jobs import JobTable
from redrabbit.mcpserver.plantool import PLANT_PROPERTIES

planter_cli = pytest.importorskip("redrabbit.planter.cli")


class _Kid:
    pid = 1
    code = 0

    def wait(self, timeout=None):
        return 0

    def terminate_tree(self):
        pass

    def join_readers(self, timeout=None):
        pass

    def stderr_tail(self):
        return ""

    def stdout_tail(self):
        return ""


def _parse(argv: list[str]) -> argparse.Namespace:
    """Parse a child command line with the planter's own subparser."""
    assert argv[1:4] == ["-m", "redrabbit", "plant"]
    parser = argparse.ArgumentParser(prog="redrabbit", exit_on_error=False)
    planter_cli.add_subparsers(parser.add_subparsers(dest="command"))
    return parser.parse_args(argv[3:])


@pytest.fixture
def world(tmp_no_onedrive):
    repo = tmp_no_onedrive / "repo"
    spec = repo / "spec"
    spec.mkdir(parents=True)
    launched: list[list[str]] = []

    def runner(argv):
        launched.append(list(argv))
        return _Kid()

    jobs = JobTable(runner=runner)
    server = linetools.build_line_server(jobs=jobs, find_planter=lambda: True, version="0")
    plant = server.tools["plant"]
    out = tmp_no_onedrive / "out"

    def call(**extra):
        args = {"repo": str(repo), "spec": str(spec), "out": str(out), "wait_seconds": 1, **extra}
        ticket = jobs.issue_ticket()
        reply = server.run_call(ToolCall(1, plant, args, ticket))
        return reply["result"]

    return call, launched, out, jobs


# ------------------------------------------------------------ argv parses


def test_confirmed_call_forwards_confirm_credits_to_the_real_parser(world):
    call, launched, out, _ = world
    result = call(confirm_credits=True)
    assert result["isError"] is False, result
    assert len(launched) == 1
    ns = _parse(launched[0])
    assert ns.confirm_credits is True
    assert ns.controls is False
    assert planter_cli.check_per_promise(ns.per_promise) == 3
    assert out.is_dir()


@pytest.mark.parametrize("controls, expected", [(True, True), (False, False), (None, False)])
def test_controls_is_a_valueless_flag(world, controls, expected):
    call, launched, _, _ = world
    extra = {} if controls is None else {"controls": controls}
    assert call(confirm_credits=True, **extra)["isError"] is False
    argv = launched[0]
    assert ("--controls" in argv) is expected
    ns = _parse(argv)
    assert ns.controls is expected
    if expected:
        assert argv[argv.index("--controls") + 1].startswith("--")


@pytest.mark.parametrize("value", [1, 0, "true", "1", None, [True]])
def test_controls_must_be_boolean(world, value):
    call, launched, out, _ = world
    result = call(confirm_credits=True, controls=value)
    assert result["isError"] is True
    assert launched == [] and not out.exists()


@pytest.mark.parametrize("per", [1, 3, 10])
def test_per_promise_in_range_parses(world, per):
    call, launched, _, _ = world
    assert call(confirm_credits=True, per_promise=per)["isError"] is False
    ns = _parse(launched[0])
    assert planter_cli.check_per_promise(ns.per_promise) == per


@pytest.mark.parametrize("per", [0, 11, -1, True, "3", 2.5])
def test_per_promise_out_of_range_starts_nothing(world, per):
    call, launched, out, jobs = world
    result = call(confirm_credits=True, per_promise=per)
    assert result["isError"] is True
    assert launched == [] and not out.exists()
    assert jobs._jobs == {}


def test_schema_bounds_match_the_planter_cli():
    assert PLANT_PROPERTIES["per_promise"] == {
        "type": "integer",
        "minimum": planter_cli.PER_PROMISE_MIN,
        "maximum": planter_cli.PER_PROMISE_MAX,
    }
    assert PLANT_PROPERTIES["controls"] == {"type": "boolean"}
    assert PLANT_PROPERTIES["confirm_credits"] == {"type": "boolean"}


def test_plant_argv_builder_matches_parser():
    argv = childcmd.plant_argv(
        "r", "s", "o", per_promise=4, promise=["1.1", "2.1"], controls=True, confirm_credits=True
    )
    ns = _parse(argv)
    assert (ns.confirm_credits, ns.controls, ns.per_promise, ns.promise) == (
        True, True, "4", ["1.1", "2.1"],
    )
    bare = childcmd.plant_argv("r", "s", "o")
    assert "--confirm-credits" not in bare and "--controls" not in bare
    assert bare[0] == sys.executable


# ------------------------------------------------------------- refusals


@pytest.mark.parametrize(
    "extra",
    [{}, {"confirm_credits": False}, {"confirm_credits": None}, {"confirm_credits": 1},
     {"confirm_credits": "true"}],
    ids=["missing", "false", "null", "one", "string-true"],
)
def test_unconfirmed_call_starts_no_job_child_or_output(world, extra):
    call, launched, out, jobs = world
    result = call(**extra)
    assert result["isError"] is True
    assert launched == [] and not out.exists()
    assert jobs._jobs == {}
    json.dumps(result)


# ------------------------------------------- optional planter dependency (req 5.1, 5.13)

_BLOCKER = """
import importlib.abc, sys

class Block(importlib.abc.MetaPathFinder):
    def __init__(self, prefix, error):
        self.prefix, self.error = prefix, error

    def find_spec(self, name, path=None, target=None):
        if name == self.prefix or name.startswith(self.prefix + "."):
            raise self.error(name=name) if self.error is ModuleNotFoundError else self.error(name)
        return None

sys.meta_path.insert(0, Block(%(prefix)r, %(error)s))
from redrabbit.mcpserver import linetools
server = linetools.build_line_server(version="0")
print(sorted(server.tools))
"""


def _start(prefix: str, error: str):
    import subprocess
    from pathlib import Path

    code = _BLOCKER % {"prefix": prefix, "error": error}
    skeleton = str(Path(__file__).resolve().parent.parent)
    env = {**__import__("os").environ, "PYTHONPATH": skeleton, "PYTHONIOENCODING": "utf-8"}
    return subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True, encoding="utf-8", errors="replace", env=env, timeout=60,
        stdin=subprocess.DEVNULL, shell=False,
    )


def test_four_line_tools_start_when_planter_is_absent():
    done = _start("redrabbit.planter", "ModuleNotFoundError")
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == str(["drill", "drill_status", "map", "task_promises"])


def test_other_import_failures_are_not_hidden():
    done = _start("redrabbit.parser", "ModuleNotFoundError")
    assert done.returncode != 0
    assert "redrabbit.parser" in done.stderr


def test_full_checkout_lists_plant():
    server = linetools.build_line_server(version="0")
    assert "plant" in server.tools
