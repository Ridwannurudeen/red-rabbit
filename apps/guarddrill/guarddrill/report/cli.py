"""``python -m guarddrill.report``: the Guard_Report_Command.

It takes every flag of ``python -m redrabbit.report`` and adds ``--guard`` (repeatable). There is
no flag that names a guard: the label of the n-th record is generated as ``Guard <n>``, and
``--guard-label`` is refused by the report command on both entry points (exit code 2, nothing
written).

The ``--guard`` values are parsed once, here, with ``parse_known_args``; every other argument goes
to ``redrabbit.report.cli.main`` unchanged. The Guard_Records are read when that command asks for
them, at step 3 of its check order (after the ``--drill`` and ``--harden`` files), through a closure
that owns the parsed values (design D20). The skeleton never sees a ``--guard`` string, and no
value is lost between the two commands. A record that cannot be read or decoded ends the run with
exit code 2 and nothing written.

Each Source_Record is read once as bytes. The Run_Id and the sha256 come from those bytes, and the
record is decoded from the same bytes, so the page and its hash cannot describe different files.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence

from guarddrill.record import RecordError, decode_record
from guarddrill.report.guardsite import GuardPairProvider
from guarddrill.report.provider import GuardProvider, default_label
from redrabbit.inputs import InputError
from redrabbit.report import cli as report_cli
from redrabbit.report.plan import Provider
from redrabbit.report.sources import read_source

PROG = "python -m guarddrill.report"


class _GuardParser(argparse.ArgumentParser):
    """Parses ``--guard`` only. An error is a usage error (exit code 2), never a traceback."""

    def error(self, message: str):  # type: ignore[override]
        self.exit(report_cli.EXIT_USAGE, f"{self.prog}: error: {message}\n")


def _guard_parser() -> argparse.ArgumentParser:
    parser = _GuardParser(prog=PROG, add_help=False, allow_abbrev=False)
    parser.add_argument("--guard", action="append", default=[], metavar="FILE")
    return parser


def _diagnostic(message: str) -> str:
    return "".join(ch if ch.isprintable() else ch.encode("unicode_escape").decode("ascii") for ch in message)


def load_providers(paths: Sequence[str]) -> tuple[Provider, ...]:
    """One ``GuardProvider`` per Guard_Record, in argument order, labelled ``Guard 1``, ``Guard 2``, ...

    Raises ``InputError`` (the command's refusal, exit code 2) that names the argument, the file
    and the path of the first faulty key.
    """
    providers: list[Provider] = []
    try:
        for n, path in enumerate(paths, start=1):
            source = read_source("guard", Path(path))
            try:
                record = decode_record(source.data.decode("utf-8"))
                providers.append(GuardProvider(source, record, default_label(n), n))
            except UnicodeDecodeError as exc:
                raise InputError(f"--guard {source.name}: $: cannot read as UTF-8: {exc}") from exc
            except RecordError as exc:
                raise InputError(f"--guard {source.name}: {exc.path}: {exc.message}") from exc
            except ValueError as exc:
                raise InputError(f"--guard {source.name}: $: {exc}") from exc
    except InputError as exc:
        raise InputError(_diagnostic(str(exc))) from exc
    return tuple(providers)


def load_pair(paths: Sequence[str]) -> tuple[Provider, ...]:
    """The one ``GuardPairProvider`` of a v2 site: the first ``--guard`` is the before run, the second the after run."""
    if len(paths) != 2:
        raise InputError("--site-v2 needs exactly two --guard records: the before run, then the after run")
    loaded = []
    try:
        for path in paths:
            source = read_source("guard", Path(path))
            try:
                loaded.append((source, decode_record(source.data.decode("utf-8"))))
            except UnicodeDecodeError as exc:
                raise InputError(f"--guard {source.name}: $: cannot read as UTF-8: {exc}") from exc
            except RecordError as exc:
                raise InputError(f"--guard {source.name}: {exc.path}: {exc.message}") from exc
            except ValueError as exc:
                raise InputError(f"--guard {source.name}: $: {exc}") from exc
    except InputError as exc:
        raise InputError(_diagnostic(str(exc))) from exc
    (before_source, before), (after_source, after) = loaded
    return (GuardPairProvider(before_source, before, after_source, after),)


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command and return its exit code (0, 1 or 2)."""
    args = list(sys.argv[1:] if argv is None else argv)
    if any(a in ("-h", "--help") for a in args):
        report_cli.build_parser(guard=True).print_help()
        return report_cli.EXIT_OK
    try:
        known, rest = _guard_parser().parse_known_args(args)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else report_cli.EXIT_USAGE
    paths = tuple(known.guard)

    v2 = "--site-v2" in rest

    def load() -> tuple[Provider, ...]:
        return load_pair(paths) if v2 else load_providers(paths)

    return report_cli.main(rest, providers=load)
