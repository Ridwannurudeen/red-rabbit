"""Regression: test helpers must not break a natively inherited empty Git config value.

On Windows, ``mock.patch.dict(os.environ, ...)`` restores the environment by clearing it and
assigning every variable again. Python's mapping then still holds an empty
``GIT_CONFIG_VALUE_n``, but the process's native copy of it is gone, so a later ``git`` run
that inherits the environment (``env=None``) fails with exit 128 ("missing config value").

Each test runs one real helper in a child Python process whose environment carries an empty
Git config value next to an active ``safe.bareRepository=explicit``. After the helper returns,
the child runs ``git`` with the natively inherited environment. The parent environment is
never touched. Expensive work (the reviewer gate, the planting command) is replaced by a
stand-in, so no kiro-cli starts. No environment contents are printed.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

TESTS = Path(__file__).resolve().parent
SKELETON = TESTS.parent

# Runs in the child. Prints one JSON object of booleans and integers, never environment contents.
_CHILD = r'''
import json, os, subprocess, sys
sys.path[:0] = [sys.argv[2], sys.argv[3]]
case = sys.argv[1]
result = {}


def native_git():
    done = subprocess.run(
        ["git", "config", "--get", "safe.bareRepository"],
        capture_output=True, encoding="utf-8", errors="replace",
    )
    return {"rc": done.returncode, "explicit": done.stdout.strip() == "explicit",
            "stderr": done.stderr.strip()[:200]}


result["before"] = native_git()

if case == "reviewer":
    import tempfile
    from pathlib import Path
    from unittest import mock

    import test_gates_cross_properties as mod
    from redrabbit.records import GateAnswer

    def fake_group(gate, context, rabbits):
        return {r.rabbit_id: GateAnswer("ESCAPED", "reviewer") for r in rabbits}

    with tempfile.TemporaryDirectory(prefix="rr-empty-env-") as tmp_name:
        with mock.patch.object(mod, "safe_run_group", fake_group):
            rows = mod._scenario_reviewer("all-escaped", Path(tmp_name))
    result["rows"] = len(rows)
    result["scoped_after"] = "RR_STANDIN_MODE" not in os.environ
else:
    import importlib
    from unittest import mock

    import _plant_world as pw

    # `redrabbit.replay` the attribute is a function; the module is found by name.
    replay = importlib.import_module("redrabbit.replay")

    world = pw.PlantWorld()
    seen = {}

    def fake_main(argv):
        seen["log"] = os.environ.get("RR_STANDIN_LOG") == str(world.log)
        seen["script"] = os.environ.get("RR_PLANT_SCRIPT") == json.dumps({"mode": "x"})
        seen["path"] = bool(os.environ.get("PATH"))
        return 0

    try:
        with mock.patch.object(replay, "main", fake_main):
            code, _out = pw.run_plant_cli(world, {"mode": "x"})
    finally:
        world.close()
    result["code"] = code
    result["seen"] = seen
    result["scoped_after"] = "RR_PLANT_SCRIPT" not in os.environ and "RR_STANDIN_LOG" not in os.environ

result["after"] = native_git()
print("RESULT " + json.dumps(result))
'''


def _child_env() -> dict[str, str]:
    """The parent environment plus an empty Git config value and ``safe.bareRepository=explicit``."""
    env = dict(os.environ)
    start = int(env.get("GIT_CONFIG_COUNT") or "0")
    env["GIT_CONFIG_COUNT"] = str(start + 2)
    env[f"GIT_CONFIG_KEY_{start}"] = "safe.bareRepository"
    env[f"GIT_CONFIG_VALUE_{start}"] = "explicit"
    env[f"GIT_CONFIG_KEY_{start + 1}"] = "credential.helper"
    env[f"GIT_CONFIG_VALUE_{start + 1}"] = ""
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def _run_child(case: str) -> dict:
    done = subprocess.run(
        [sys.executable, "-c", _CHILD, case, str(TESTS), str(SKELETON)],
        capture_output=True, encoding="utf-8", errors="replace", env=_child_env(),
        timeout=300, cwd=str(TESTS),
    )
    lines = [ln for ln in done.stdout.splitlines() if ln.startswith("RESULT ")]
    assert done.returncode == 0 and lines, (
        f"child {case} exited {done.returncode}; stderr tail: {done.stderr[-800:]}"
    )
    return json.loads(lines[-1][len("RESULT "):])


def _assert_git_native_ok(state: dict, when: str) -> None:
    assert state["rc"] == 0, f"native git {when} the helper exited {state['rc']}: {state['stderr']}"
    assert state["explicit"], f"safe.bareRepository=explicit was not active {when} the helper"


def test_reviewer_scenario_keeps_native_empty_git_config_value():
    result = _run_child("reviewer")
    _assert_git_native_ok(result["before"], "before")
    assert result["rows"] == 2
    assert result["scoped_after"]
    _assert_git_native_ok(result["after"], "after")


def test_run_plant_cli_keeps_native_empty_git_config_value():
    result = _run_child("plant")
    _assert_git_native_ok(result["before"], "before")
    assert result["code"] == 0
    assert result["seen"] == {"log": True, "script": True, "path": True}
    assert result["scoped_after"]
    _assert_git_native_ok(result["after"], "after")
