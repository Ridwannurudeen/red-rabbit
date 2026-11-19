"""Hardened environment for gate subprocesses.

Code under test (rabbit code run by pytest) must not be able to prompt for or
reuse git credentials. The environment built here disables terminal prompts,
points the askpass hooks at a script that always fails, and clears any
configured credential helper.
"""

from __future__ import annotations

import os
import stat
import sys
from collections.abc import Mapping
from pathlib import Path

__all__ = ["build_gate_env"]


def _write_failing_askpass(scratch: Path) -> Path:
    scratch.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        script = scratch / "redrabbit-askpass.cmd"
        with open(script, "w", encoding="utf-8", newline="") as fh:
            fh.write("@echo off\r\nexit /b 1\r\n")
    else:
        script = scratch / "redrabbit-askpass.sh"
        with open(script, "w", encoding="utf-8", newline="") as fh:
            fh.write("#!/bin/sh\nexit 1\n")
        script.chmod(script.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return script


def build_gate_env(base: Mapping[str, str], scratch: Path) -> dict[str, str]:
    """Return a copy of ``base`` with git credential access disabled.

    ``scratch`` holds the failing askpass script. ``base`` is not modified. An
    existing ``GIT_CONFIG_COUNT`` is kept and the empty credential helper is
    appended after it.
    """
    env = dict(base)
    askpass = str(_write_failing_askpass(Path(scratch)))
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_ASKPASS"] = askpass
    env["SSH_ASKPASS"] = askpass
    try:
        index = max(int(env.get("GIT_CONFIG_COUNT", "0")), 0)
    except ValueError:
        index = 0
    env[f"GIT_CONFIG_KEY_{index}"] = "credential.helper"
    env[f"GIT_CONFIG_VALUE_{index}"] = ""
    env["GIT_CONFIG_COUNT"] = str(index + 1)
    return env
