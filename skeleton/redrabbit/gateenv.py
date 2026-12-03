"""Hardened environment for gate subprocesses.

Code under test (rabbit code run by pytest) must not be able to prompt for or
reuse git credentials. The environment built here disables terminal prompts,
points the askpass hooks at a script that always fails, clears any configured
credential helper, and allows no git transport at all.
"""

from __future__ import annotations

import re
import stat
import sys
from collections.abc import Mapping
from pathlib import Path

__all__ = ["ALLOW_NO_PROTOCOL", "build_gate_env", "pin_cwd"]

# Not a git transport name, so no transport matches and git refuses all of them.
ALLOW_NO_PROTOCOL = "none"
_CONFIG_ENTRY = re.compile(r"GIT_CONFIG_(KEY|VALUE)_\d+")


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


def pin_cwd(env: dict[str, str], cwd: Path | str) -> dict[str, str]:
    """Set ``PWD`` to the child's working directory and drop ``OLDPWD``, in place.

    A shell child trusts an inherited ``PWD`` when it names the same directory as
    ``.``; one left over from the parent would point at the real workspace.
    """
    for key in [k for k in env if k.upper() in ("PWD", "OLDPWD")]:
        del env[key]
    env["PWD"] = str(cwd)
    return env


def build_gate_env(base: Mapping[str, str], scratch: Path) -> dict[str, str]:
    """Return a copy of ``base`` with git credential access and transports disabled.

    ``scratch`` holds the failing askpass script. ``base`` is not modified. Every
    inherited ``GIT_CONFIG_KEY_n`` and ``GIT_CONFIG_VALUE_n`` is dropped, and the
    result carries exactly one entry: an empty ``credential.helper``.
    ``GIT_ALLOW_PROTOCOL`` names no real transport, so a ``git`` run with this
    environment refuses every fetch and push (file, https, ssh and the rest).
    """
    env = {k: v for k, v in base.items() if not _CONFIG_ENTRY.fullmatch(k.upper())}
    askpass = str(_write_failing_askpass(Path(scratch)))
    env["PYTHONDONTWRITEBYTECODE"] = "1"  # a gate's Python must leave no __pycache__ behind
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_ASKPASS"] = askpass
    env["SSH_ASKPASS"] = askpass
    env["GIT_ALLOW_PROTOCOL"] = ALLOW_NO_PROTOCOL
    env["GIT_CONFIG_COUNT"] = "1"
    env["GIT_CONFIG_KEY_0"] = "credential.helper"
    env["GIT_CONFIG_VALUE_0"] = ""
    return env