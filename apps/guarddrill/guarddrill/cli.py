"""Command line of Guard Drill: argument parsing, check order and exit codes."""

from __future__ import annotations

import argparse
import math
import re
import sys
from collections.abc import Sequence
from pathlib import Path

from guarddrill import textutil
from guarddrill.catalogue import CatalogueError, load_catalogue
from guarddrill.discovery import discover
from guarddrill.guardmap import render_map
from guarddrill.record import RecordError, load_record
from guarddrill.runner import DEFAULT_TIMEOUT, DrillOptions, run_drill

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
    drill = sub.add_parser("drill", help="drill the guards of a project")
    drill.add_argument("--project", default=None, help="root of the git working tree to drill")
    drill.add_argument("--out", default=None, help="output folder, outside the project")
    drill.add_argument("--timeout", default=None, help="seconds per rabbit (default 30)")
    drill.add_argument("--catalogue", default=None, help="folder of extra catalogue files")
    drill.add_argument("--rule", action="append", default=[], help="Rule_Id to drill (repeatable)")
    drill.add_argument("--cases-from", default=None, help="Guard_Record whose cases are rerun")
    drill.add_argument(
        "--credential-env", action="append", default=[],
        help="environment variable name to fill with a synthetic credential (repeatable)",
    )
    compare = sub.add_parser("compare", help="compare two drill records")
    compare.add_argument("--before", default=None, help="Guard_Record of the Before_Run")
    compare.add_argument("--after", default=None, help="Guard_Record of the After_Run")
    compare.add_argument("--out", default=None, help="output folder")
    live = sub.add_parser("live", help="run the one live kiro-cli session")
    live.add_argument("--out", default=None, help="output folder")
    live.add_argument(
        "--confirm-credits", action="store_true",
        help="confirm that this command starts kiro-cli and costs credits",
    )
    live.add_argument("--kiro-cli", default="kiro-cli", help="kiro-cli command prefix (one string)")
    return parser


_ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,127}")
MAX_TIMEOUT = 3600.0
MAP_NAME = "guard-map.txt"


def _parse_timeout(raw: str | None) -> float:
    if raw is None:
        return DEFAULT_TIMEOUT
    try:
        value = float(raw)
    except ValueError:
        value = math.nan
    if not math.isfinite(value) or not (0 < value <= MAX_TIMEOUT):
        raise UsageError(
            f"--timeout must be a finite number of seconds greater than 0 and at most 3600, got {raw!r}"
        )
    return value


def _check_drill_args(args: argparse.Namespace) -> DrillOptions:
    """Checks 1 (argparse), 15, 6, 7, 9, 8, 10 in that order. The first failure raises UsageError."""
    # Check 1
    missing = [f"--{n}" for n in ("project", "out") if getattr(args, n) is None]
    if missing:
        raise UsageError("the following arguments are required: " + ", ".join(missing))
    # Check 15
    timeout = _parse_timeout(args.timeout)
    for name in args.credential_env:
        if _ENV_NAME.fullmatch(name) is None:
            raise UsageError(f"--credential-env must match [A-Za-z_][A-Za-z0-9_]{{0,127}}, got {name!r}")
    out = Path(args.out)
    if out.exists() and not out.is_dir():
        raise UsageError(f"--out names an existing file that is not a folder: {args.out!r}")
    catalogue_dir = Path(args.catalogue) if args.catalogue is not None else None
    if catalogue_dir is not None and not catalogue_dir.is_dir():
        raise UsageError(f"--catalogue does not name an existing folder: {args.catalogue!r}")
    # Check 6
    project = Path(args.project)
    if not project.is_dir():
        raise UsageError(f"--project {args.project!r} does not exist or is not a directory")
    if not (project / ".git").exists():
        raise UsageError(f"--project {args.project!r} is not the root of a git working tree")
    # Check 7
    try:
        textutil.check_output_path(out, project)
    except ValueError as exc:
        raise UsageError(str(exc)) from exc
    # Check 9
    try:
        catalogue = load_catalogue(catalogue_dir)
    except CatalogueError as exc:
        raise UsageError(str(exc)) from exc
    rules = tuple(dict.fromkeys(args.rule))
    # Check 8 (and the discovery that check 10 needs)
    discovery = None
    if rules or args.cases_from is not None:
        discovery = discover(project, timeout)
    known = [r.rule_id for r in discovery.rules] if discovery is not None else []
    for rule_id in rules:
        if rule_id not in known:
            raise UsageError(
                f"--rule {rule_id!r} was not found by Discovery; Rule_Ids that exist: "
                + (", ".join(known) if known else "none")
            )
    # Check 10
    cases_from = Path(args.cases_from) if args.cases_from is not None else None
    if cases_from is not None:
        if not cases_from.is_file():
            raise UsageError(f"--cases-from {args.cases_from!r} does not name an existing file")
        try:
            source = load_record(cases_from)
        except (RecordError, OSError, ValueError) as exc:
            raise UsageError(f"--cases-from {args.cases_from!r}: {exc}") from exc
        case_ids = {c.id for f in catalogue.files for c in f.cases}
        for entry in source.rabbits:
            if entry.rule_id not in known:
                raise UsageError(
                    f"--cases-from {args.cases_from!r}: Rule_Id {entry.rule_id!r} was not found by Discovery"
                )
            if entry.case_id not in case_ids and not entry.case_id.startswith("C-ALLOW-"):
                raise UsageError(
                    f"--cases-from {args.cases_from!r}: Case_Id {entry.case_id!r} is not in the Catalogue"
                )
    return DrillOptions(
        project=project, out=out, timeout=timeout, catalogue=catalogue_dir, rules=rules,
        cases_from=cases_from, credential_env=tuple(dict.fromkeys(args.credential_env)),
    )


def _print_safely(text: str) -> None:
    """Write ``text`` to standard output, replacing characters the encoding cannot hold."""
    encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
    sys.stdout.write(text.encode(encoding, errors="replace").decode(encoding, errors="replace"))
    sys.stdout.flush()


def _run_drill_command(args: argparse.Namespace) -> int:
    options = _check_drill_args(args)
    result = run_drill(options)
    if result.exit_code == EXIT_USAGE:
        raise UsageError(result.message)
    if result.exit_code != EXIT_OK or result.record is None:
        print(result.message or "drill failed", file=sys.stderr)
        return EXIT_FAILURE
    text = render_map(result.record)
    map_path = options.out / MAP_NAME
    try:
        if not textutil.is_inside(map_path, options.out):
            raise OSError(f"output path {map_path} resolves outside {options.out}")
        textutil.atomic_write(map_path, text)
    except OSError as exc:
        print(f"output error: {exc}", file=sys.stderr)
        return EXIT_FAILURE
    _print_safely(text if text.endswith("\n") else text + "\n")
    _print_safely(
        f"out={options.out} rules={result.rule_count} rabbits={result.rabbit_count}"
        f" answers={result.answer_count}\n"
    )
    return EXIT_OK


def run(argv: Sequence[str]) -> int:
    """Parse ``argv`` and dispatch. Raises :class:`UsageError` for a refused command line."""
    parser = build_parser()
    args = parser.parse_args(list(argv))
    if args.command is None:
        raise UsageError(
            "a subcommand is required: " + ", ".join(SUBCOMMANDS), parser.format_usage()
        )
    if args.command == "drill":
        return _run_drill_command(args)
    if args.command == "compare":
        missing = [f"--{n}" for n in ("before", "after", "out") if getattr(args, n) is None]
        if missing:
            raise UsageError("the following arguments are required: " + ", ".join(missing))
        from guarddrill.compare import run_compare

        code, message = run_compare(args.before, args.after, args.out)
        if code == EXIT_USAGE:
            raise UsageError(message)
        if message:
            _print_safely(message + "\n")
        return code
    if args.command == "live":
        if args.out is None:
            raise UsageError("the following arguments are required: --out")
        from guarddrill.live import run_live  # imported late: only `live` may start kiro-cli

        return run_live(Path(args.out), bool(args.confirm_credits), args.kiro_cli)
    # The other subcommand bodies arrive with later tasks.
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
