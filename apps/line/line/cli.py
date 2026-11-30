"""Command line of the Slice Drill: argument parsing, defaults and the call into the engine.

The parser matches the engine's own parser (``python -m redrabbit``) for ``plant``, ``drill``
and ``render``, except it deliberately refuses abbreviated options. A refused command line raises
:class:`UsageError`, so no engine function runs. Every input check beyond the syntax stays in the engine.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from line import acceptance, commands
from line.defaults import (
    DEFAULT_GATES,
    DEFAULT_KIRO_CLI,
    DEFAULT_PER_PROMISE,
    DEFAULT_SEEDS,
    EXIT_OK,
    EXIT_USAGE,
)

SUBCOMMANDS = ("plant", "drill", "render", "acceptance")


class UsageError(Exception):
    """A command line that the Slice Drill refuses. Nothing is started and nothing is written."""

    def __init__(self, message: str, usage: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.usage = usage


class LineParser(argparse.ArgumentParser):
    """ArgumentParser whose errors raise :class:`UsageError` instead of exiting."""

    def __init__(self, *args, **kwargs) -> None:
        # No prefix matching: ``--confirm``/``--c`` must never silently confirm credits.
        kwargs["allow_abbrev"] = False
        super().__init__(*args, **kwargs)

    def error(self, message: str):  # type: ignore[override]
        raise UsageError(message, self.format_usage())


def build_parser() -> LineParser:
    parser = LineParser(
        prog="line",
        description="The Slice Drill. Subcommands: " + ", ".join(SUBCOMMANDS) + ".",
    )
    sub = parser.add_subparsers(
        dest="command",
        metavar="{" + ",".join(SUBCOMMANDS) + "}",
        parser_class=LineParser,
        required=True,
    )

    pp = sub.add_parser("plant", help="breed rabbits per acceptance criterion of a spec")
    pp.add_argument("--repo", type=Path, required=True)
    pp.add_argument("--spec", type=Path, required=True)
    pp.add_argument("--out", type=Path, required=True)
    pp.add_argument("--confirm-credits", action="store_true")
    pp.add_argument("--controls", action="store_true")
    pp.add_argument("--per-promise", type=str, default=None)
    pp.add_argument("--promise", action="append", default=None)
    pp.add_argument("--kiro-cli", nargs="*", default=None)

    dp = sub.add_parser("drill", help="plant rabbits per acceptance criterion and report the map")
    dp.add_argument("--repo", type=Path, required=True)
    dp.add_argument("--spec", type=Path, required=True)
    dp.add_argument("--rabbits", type=Path, required=True)
    dp.add_argument("--out", type=Path, required=True)
    dp.add_argument("--gates", nargs="+", default=None)
    dp.add_argument("--seeds", type=int, nargs="+", default=None)
    dp.add_argument("--reviewer-agent", type=Path, default=None)
    dp.add_argument("--kiro-cli", nargs="+", default=None)
    dp.add_argument("--confirm-credits", action="store_true")

    rp = sub.add_parser("render", help="render the maps again from a drill record")
    rp.add_argument("--record", type=Path, required=True)
    rp.add_argument("--out", type=Path, required=True)

    acceptance.add_acceptance_parser(sub)
    return parser


def drill_namespace(args: argparse.Namespace) -> argparse.Namespace:
    """The Engine_Namespace of ``drill``. An absent option gets a new list of its default."""
    return argparse.Namespace(
        repo=args.repo,
        spec=args.spec,
        rabbits=args.rabbits,
        out=args.out,
        gates=list(DEFAULT_GATES) if args.gates is None else list(args.gates),
        seeds=list(DEFAULT_SEEDS) if args.seeds is None else list(args.seeds),
        reviewer_agent=args.reviewer_agent,
        kiro_cli=list(DEFAULT_KIRO_CLI) if args.kiro_cli is None else list(args.kiro_cli),
        confirm_credits=bool(args.confirm_credits),
    )


def plant_namespace(args: argparse.Namespace) -> argparse.Namespace:
    """The Engine_Namespace of ``plant``.

    ``--kiro-cli`` stays ``None`` when absent: the engine reads ``None`` as its own default
    prefix and an empty list as a fault that names the option.
    """
    return argparse.Namespace(
        repo=args.repo,
        spec=args.spec,
        out=args.out,
        confirm_credits=bool(args.confirm_credits),
        controls=bool(args.controls),
        per_promise=DEFAULT_PER_PROMISE if args.per_promise is None else args.per_promise,
        promise=None if args.promise is None else list(args.promise),
        kiro_cli=None if args.kiro_cli is None else list(args.kiro_cli),
    )


def render_namespace(args: argparse.Namespace) -> argparse.Namespace:
    """The Engine_Namespace of ``render``."""
    return argparse.Namespace(record=args.record, out=args.out)


def run(argv: Sequence[str]) -> int:
    """Parse ``argv`` and dispatch. Raises :class:`UsageError` for a refused command line."""
    parser = build_parser()
    args = parser.parse_args(list(argv))
    if args.command == "drill":
        return commands.run_drill(drill_namespace(args))
    if args.command == "plant":
        return commands.run_plant(plant_namespace(args))
    if args.command == "render":
        return commands.run_render(render_namespace(args))
    return acceptance.run_action(args)


def main(argv: Sequence[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else list(argv)
    try:
        return run(args)
    except UsageError as exc:
        if exc.usage:
            print(exc.usage, end="", file=sys.stderr)
        print(f"line: error: {exc.message}", file=sys.stderr)
        return EXIT_USAGE
    except SystemExit as exc:  # -h
        code = exc.code
        return code if isinstance(code, int) else EXIT_OK if code is None else 1
