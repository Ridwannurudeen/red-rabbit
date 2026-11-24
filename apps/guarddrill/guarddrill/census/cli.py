"""Command line of the census: argument parsing, check order and the Isolation_Gate.

Check order (Requirement 2.3), first failure only: required arguments, the
Census_List, each ``--only`` value, the folder rules, then the gate. The first
four exit with code 2 and create nothing; a gate refusal exits with code 1.

The Label loop, records and outputs belong to task 4.6. ``run_census`` runs the
gate and then stops with a clear message until that task lands.
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from guarddrill import isolate, isolation
from guarddrill.census import CENSUS_SCRATCH_QUOTA_BYTES, gitenv, sandbox
from guarddrill.census.listfile import CensusList, ListError, label_for, parse_list

EXIT_OK = 0
EXIT_REFUSED = 1
EXIT_USAGE = 2

PROBE_LABEL = "C01"  # the gate probes the sandbox with the folders a first Label would use


@dataclass(frozen=True)
class CensusArgs:
    list_path: Path
    work: Path
    out: Path
    only: tuple[str, ...]
    census_list: CensusList | None = None


@dataclass(frozen=True)
class GateResult:
    """Outcome of the Isolation_Gate. ``reason`` is empty when ``ok``."""

    ok: bool
    reason: str
    backend: str | None
    self_test: str
    platform: str
    self_test_reason: str = ""


IsolationGate = Callable[[CensusArgs], GateResult]


class UsageError(Exception):
    """A check of criterion 3 (1 to 4) failed. Exit code 2."""


class _Parser(argparse.ArgumentParser):
    def error(self, message: str):  # type: ignore[override]
        raise UsageError(message)


def build_parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="python -m guarddrill.census", add_help=True, allow_abbrev=False)
    parser.add_argument("--list", dest="list_path", required=True, help="the Census_List (JSON)")
    parser.add_argument("--work", required=True, help="empty Scratch_Mount folder")
    parser.add_argument("--out", required=True, help="Private_Folder for the outputs")
    parser.add_argument("--only", action="append", default=[], metavar="LABEL",
                        help="drill only this Label (repeatable)")
    return parser


# ---------------------------------------------------------------- folder rules


def _resolve(text: str) -> Path:
    return Path(os.path.abspath(os.path.expanduser(text)))


def _in_git_tree(path: Path) -> bool:
    for parent in (path, *path.parents):
        try:
            if os.path.lexists(parent / ".git"):
                return True
        except OSError:
            continue
    return False


def _nested(a: Path, b: Path) -> bool:
    a_n, b_n = Path(os.path.normcase(a)), Path(os.path.normcase(b))
    return a_n == b_n or a_n.is_relative_to(b_n) or b_n.is_relative_to(a_n)


def check_folders(work: Path, out: Path) -> str | None:
    """Folder rules of Requirement 2.4. Returns a message naming the argument, or None."""
    for name, path in (("--work", work), ("--out", out)):
        if _in_git_tree(path):
            return "%s lies inside a git working tree" % name
        if any(part.lower() == "onedrive" for part in path.parts):
            return "%s has a path component named OneDrive" % name
        if path.exists() and not path.is_dir():
            return "%s is an existing file" % name
    if _nested(work, out):
        return "--out and --work are equal or nested"
    try:
        if work.is_dir() and any(True for _ in os.scandir(work)):
            return "--work exists and is not empty"
    except OSError:
        return "--work cannot be listed"
    return None


def parse_args(argv: Sequence[str]) -> CensusArgs:
    """Checks 1 to 4 of Requirement 2.3 in order. Raises UsageError on the first failure."""
    ns = build_parser().parse_args(list(argv))
    list_path = _resolve(ns.list_path)
    try:
        data = list_path.read_bytes()
    except OSError as error:
        raise UsageError("--list cannot be read: %s" % error.strerror) from None
    try:
        census_list = parse_list(data)
    except ListError as error:
        raise UsageError("--list: %s" % error) from None
    labels = {label_for(i) for i in range(1, len(census_list.entries) + 1)}
    for value in ns.only:
        if value not in labels:
            raise UsageError("--only %s is not a Label of the list" % value)
    work, out = _resolve(ns.work), _resolve(ns.out)
    problem = check_folders(work, out)
    if problem:
        raise UsageError(problem)
    return CensusArgs(list_path, work, out, tuple(ns.only), census_list)


# ---------------------------------------------------------------- the gate


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[4]


def real_gate(
    args: CensusArgs,
    *,
    platform_fn: Callable[[], str] = isolation.current_platform,
    which: Callable[[str], str | None] = shutil.which,
    engine_prefix_fn: Callable[[], bool] = isolation.engine_has_prefix,
    scratch_fn: Callable[..., str | None] = sandbox.check_scratch_mount,
    build: Callable[..., list[str]] = isolate.build_bwrap_command,
    prefix_check: Callable[..., str | None] = sandbox.check_interpreter_prefix,
    self_test_fn: Callable[[str | None], Any] = isolation.run_self_test,
    protected_fn: Callable[..., list[Path]] = sandbox.protected_locations,
    environ: dict[str, str] | None = None,
    repo_root: Path | None = None,
) -> GateResult:
    """Run the checks of Requirement 3 in order and return the first refusal.

    Creates nothing. The self-test runs last and runs now.
    """
    platform = platform_fn()
    env_in = dict(os.environ if environ is None else environ)

    def refuse(reason: str, backend: str | None = None, self_test: str = "unavailable",
               detail: str = "") -> GateResult:
        return GateResult(False, reason, backend, self_test, platform, detail)

    if platform != "linux":
        return refuse("platform %s is not linux; a Windows backend has not passed its "
                      "self-test" % platform)
    backend = isolation.select_backend(platform, which)
    if backend != isolation.BACKEND_BWRAP:
        return refuse(isolation.REFUSAL_REASON)
    if not engine_prefix_fn():
        return refuse("the Engine does not accept a launcher prefix, so it would refuse "
                      "every hook rabbit", backend)
    problem = scratch_fn(args.work, args.out, CENSUS_SCRATCH_QUOTA_BYTES)
    if problem:
        return refuse(problem, backend)

    label = PROBE_LABEL
    cwd = args.work / (label + "-cwd")
    tmp = args.work / (label + "-tmp")
    home = args.work / (label + "-home")
    import_root = gitenv.trusted_import_root()
    child = gitenv.child_env(home, tmp, import_root)
    probe_tmp = str(tmp)
    exists = lambda p: True if str(p) == probe_tmp else os.path.exists(p)  # noqa: E731
    argv = build(str(cwd), ["true"], probe_tmp, exists=exists)
    root = repo_root if repo_root is not None else _repo_root()
    protected = protected_fn(args.work, args.out, root, env_in)
    try:
        parsed = sandbox.parse_bwrap(argv)
    except sandbox.SandboxParseError as error:
        return refuse("cannot judge the bwrap argument list: %s" % error, backend)
    problem = sandbox.check_argv(
        parsed, args.work, protected, Path(tempdir_of(env_in)),
        child, env_in, trusted_import_root=import_root)
    if problem:
        return refuse(problem, backend)
    problem = prefix_check(protected)
    if problem:
        return refuse(problem, backend)

    state = self_test_fn(isolation.BACKEND_BWRAP)
    if state.self_test != isolation.SELF_TEST_PASSED:
        return GateResult(False, "the isolation self-test did not pass: %s"
                          % (state.self_test_reason or state.self_test),
                          backend, state.self_test, platform, state.self_test_reason)
    return GateResult(True, "", backend, state.self_test, platform, state.self_test_reason)


def tempdir_of(environ: dict[str, str]) -> str:
    """The host temporary folder the census process would hand out."""
    import tempfile

    return environ.get("TMPDIR") or tempfile.gettempdir()


# ---------------------------------------------------------------- run


def run_census(args: CensusArgs, *, cloner: Any = None, gate: IsolationGate = real_gate,
               runner: Any = None) -> int:
    """Run the gate, then (task 4.6) the Label loop. ``gate`` is keyword-only by design."""
    result = gate(args)
    if not result.ok:
        print("census: refused: %s" % result.reason, file=sys.stderr)
        return EXIT_REFUSED
    print("census: the Label loop is not implemented yet (task 4.6)", file=sys.stderr)
    return EXIT_REFUSED


def main(argv: list[str]) -> int:
    try:
        args = parse_args(argv)
    except UsageError as error:
        print("census: %s" % error, file=sys.stderr)
        return EXIT_USAGE
    except SystemExit as exit_:  # --help
        return int(exit_.code or 0)
    return run_census(args)
