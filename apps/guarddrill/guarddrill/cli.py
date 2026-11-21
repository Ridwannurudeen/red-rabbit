"""Command line of Guard Drill: argument parsing, check order and exit codes."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

SUBCOMMANDS = ("drill", "compare", "live")
EXIT_OK = 0
EXIT_FAILURE = 1
EXIT_USAGE = 2


class UsageError(Exception):
    """A command line that Guard Drill refuses. Nothing is started and nothing is written."""

    def __init__(self, message: str, usage: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.usage = usage


class GuardDrillParser(argparse.ArgumentParser):
    """ArgumentParser whose errors raise :class:`UsageError` instead of exiting."""

    def error(self, message: str):  # type: ignore[override]
        raise UsageError(message, self.format_usage())


def build_parser() -> GuardDrillParser:
    parser = GuardDrillParser(
        prog="guarddrill",
        description="Drill a team's own Kiro guards. Subcommands: " + ", ".join(SUBCOMMANDS) + ".",
    )
    sub = parser.add_subparsers(
        dest="command",
        metavar="{" + ",".join(SUBCOMMANDS) + "}",
        parser_class=GuardDrillParser,
    )
    sub.add_parser("drill", help="drill the guards of a project")
    sub.add_parser("compare", help="compare two drill records")
    sub.add_parser("live", help="run the one live kiro-cli session")
    return parser


def run(argv: Sequence[str]) -> int:
    """Parse ``argv`` and dispatch. Raises :class:`UsageError` for a refused command line."""
    parser = build_parser()
    args = parser.parse_args(list(argv))
    if args.command is None:
        raise UsageError(
            "a subcommand is required: " + ", ".join(SUBCOMMANDS), parser.format_usage()
        )
    # The subcommand bodies arrive with later tasks.
    print(f"error: subcommand {args.command!r} is not implemented yet", file=sys.stderr)
    return EXIT_FAILURE


def main(argv: Sequence[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else list(argv)
    try:
        return run(args)
    except UsageError as exc:
        if exc.usage:
            print(exc.usage, end="", file=sys.stderr)
        print(f"guarddrill: error: {exc.message}", file=sys.stderr)
        print("subcommands: " + ", ".join(SUBCOMMANDS), file=sys.stderr)
        return EXIT_USAGE
    except SystemExit as exc:  # -h
        code = exc.code
        return code if isinstance(code, int) else EXIT_OK
