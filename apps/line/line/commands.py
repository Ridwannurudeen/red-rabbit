"""The three Slice Drill commands: each is one call into a public engine function.

The functions take the Engine_Namespace that ``line.cli`` built (the attribute names of the
engine's own parser). They check nothing themselves: the engine validates every input, runs the
gates and writes the files. This module only passes the exit code through and keeps a stray
exception from showing a traceback.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable

from redrabbit import drillcmd, rendercmd

from line.defaults import EXIT_FAILURE

_PLANTER_MODULES = ("redrabbit.planter", "redrabbit.planter.cli")


def _guarded(call: Callable[[], int]) -> int:
    """Return the engine's exit code. An unhandled ``Exception`` becomes one line and code 1.

    ``KeyboardInterrupt`` and ``SystemExit`` are not caught.
    """
    try:
        return int(call())
    except Exception as exc:  # noqa: BLE001 - the boundary of the command line
        print(f"line: error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return EXIT_FAILURE


def run_drill(namespace: argparse.Namespace) -> int:
    """Plant the rabbits of a folder, run the gates, write the record and the maps."""
    return _guarded(lambda: drillcmd.run_drill(namespace))


def run_render(namespace: argparse.Namespace) -> int:
    """Write the two maps again from a stored drill record."""
    return _guarded(lambda: rendercmd.run_render(namespace))


def run_plant(namespace: argparse.Namespace) -> int:
    """Breed rabbits per acceptance criterion. The planter package is imported only here."""
    try:
        from redrabbit.planter import cli as plantcli
    except ModuleNotFoundError as exc:
        if exc.name not in _PLANTER_MODULES:
            raise
        print(
            "line: error: plant needs the package redrabbit.planter, which this install lacks",
            file=sys.stderr,
        )
        return EXIT_FAILURE
    return _guarded(lambda: plantcli.run_plant(namespace))
