"""Command line of the census: argument parsing, check order and the Isolation_Gate.

Check order (Requirement 2.3), first failure only: required arguments, the
Census_List, each ``--only`` value, the folder rules, then the gate. The first
four exit with code 2 and create nothing; a gate refusal exits with code 1.

The Label loop (``run_census``) creates one Terminal_Record per selected Label
before its clone, finalises it in ``finally`` and writes the Census_Record, the
Published_Folder and the notes in that order.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import platform as platform_mod
import re
import shutil
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from guarddrill import isolate, isolation
from guarddrill.linuxiso import landlock
from guarddrill.census import (
    CENSUS_GIT_OP_TIMEOUT_SECONDS,
    CENSUS_REPO_WALL_CLOCK_SECONDS,
    CENSUS_SCRATCH_QUOTA_BYTES,
    REPOSITORY_STATE_DRILLED,
    drive,
    gitenv,
    policy,
    publish,
    records,
    sandbox,
)
from guarddrill.census import notes as notes_mod
from guarddrill.census.clone import CloneDirs, delete_label_folders, delete_tree, real_cloner
from guarddrill.census.gitenv import Deadline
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
    allow_no_landlock: bool = False


@dataclass(frozen=True)
class GateResult:
    """Outcome of the Isolation_Gate. ``reason`` is empty when ``ok``."""

    ok: bool
    reason: str
    backend: str | None
    self_test: str
    platform: str
    self_test_reason: str = ""
    landlock_mode: str = "required"  # the mode the run uses (the policy carries it)
    landlock_abi: int = -1  # -1: not measured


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
    parser.add_argument("--allow-no-landlock", dest="allow_no_landlock", action="store_true",
                        default=False,
                        help="run on a kernel without Landlock (ignored where Landlock exists); "
                             "recorded in every output")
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
    return CensusArgs(list_path, work, out, tuple(ns.only), census_list, bool(ns.allow_no_landlock))


# ---------------------------------------------------------------- the gate


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[4]


def detect_landlock_abi() -> int:
    """The Landlock ABI of this host, or -1 where it cannot be measured (not Linux)."""
    if sys.platform != "linux":
        return -1
    return landlock.detect_abi()


def real_gate(
    args: CensusArgs,
    *,
    platform_fn: Callable[[], str] = isolation.current_platform,
    which: Callable[[str], str | None] = shutil.which,
    engine_prefix_fn: Callable[[], bool] = isolation.engine_has_prefix,
    scratch_fn: Callable[..., str | None] = sandbox.check_scratch_mount,
    build: Callable[..., list[str]] = isolate.build_bwrap_command,
    prefix_check: Callable[..., str | None] = sandbox.check_interpreter_prefix,
    self_test_fn: Callable[..., Any] = isolation.run_self_test,
    landlock_abi_fn: Callable[[], int] = lambda: detect_landlock_abi(),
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
    argv = build(str(cwd), ["true"])
    root = repo_root if repo_root is not None else _repo_root()
    protected = protected_fn(args.work, args.out, root, env_in)
    ancestors = sandbox.ancestor_only_locations(args.work, args.out, root, env_in)
    try:
        parsed = sandbox.parse_bwrap(argv)
    except sandbox.SandboxParseError as error:
        return refuse("cannot judge the bwrap argument list: %s" % error, backend)
    problem = sandbox.check_argv(
        parsed, args.work, protected, Path(tempdir_of(env_in)),
        child, env_in, trusted_import_root=import_root,
        scratch_roots=(cwd, tmp), ancestor_only=ancestors)
    if problem:
        return refuse(problem, backend)
    problem = prefix_check(protected)
    if problem:
        return refuse(problem, backend)
    try:
        abi = landlock_abi_fn()
    except landlock.LandlockError as error:
        return refuse("landlock could not be detected: %s" % error, backend)
    mode = "required"
    if abi < 0:
        mode = "required"  # not measured here: the launcher judges it on the run host
    elif abi == 0 and args.allow_no_landlock:
        mode = "opt-out"
    elif abi == 0:
        return refuse("landlock required but unavailable", backend)
    elif args.allow_no_landlock:
        print("isolate: --allow-no-landlock ignored, landlock is available (ABI %d)" % abi,
              file=sys.stderr)

    state = (self_test_fn(isolation.BACKEND_BWRAP, landlock_mode=mode)
             if mode == "opt-out" else self_test_fn(isolation.BACKEND_BWRAP))
    if state.self_test != isolation.SELF_TEST_PASSED:
        return GateResult(False, "the isolation self-test did not pass: %s"
                          % (state.self_test_reason or state.self_test),
                          backend, state.self_test, platform, state.self_test_reason, mode, abi)
    return GateResult(True, "", backend, state.self_test, platform, state.self_test_reason,
                      mode, abi)


def tempdir_of(environ: dict[str, str]) -> str:
    """The host temporary folder the census process would hand out."""
    import tempfile

    return environ.get("TMPDIR") or tempfile.gettempdir()


# ---------------------------------------------------------------- run


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _git_version(work: Path) -> str:
    """Version string of ``git``, or ``0`` when it cannot be read."""
    try:
        result = gitenv.run_bounded(
            ["git", "--version"], work, gitenv.git_env(work / "git-home", work / "git-tmp"),
            CENSUS_GIT_OP_TIMEOUT_SECONDS)
        found = re.search(r"[0-9]+(\.[0-9A-Za-z]+){0,5}", result.stdout or "")
        return found.group(0) if found else "0"
    except Exception:  # noqa: BLE001 - the version is informational only
        return "0"


def _constants() -> dict:
    import guarddrill.census as package

    return {k: v for k, v in vars(package).items()
            if k.startswith("CENSUS_") and isinstance(v, (int, str)) and not isinstance(v, bool)}


def _process_label(label: str, entry, tr, args: CensusArgs, cloner, runner, env,
                   import_root: Path, landlock_mode: str = "required") -> None:
    """Clone, prepare, pre-count, plan, drill and count one Label. Appends reasons to ``tr``."""
    work = args.work
    dirs = CloneDirs(
        clone=work / (label + "-clone"), hooks=work / (label + "-hooks"),
        cwd=work / (label + "-cwd"), home=work / (label + "-home"), tmp=work / (label + "-tmp"))
    cloned = cloner(entry, work, dirs)
    if not cloned.ok:
        for code in cloned.reasons or ("other",):
            tr.add_reason(code)
        return
    deadline = Deadline(CENSUS_REPO_WALL_CLOCK_SECONDS)
    prep = drive.prepare(dirs, entry, tr, env, deadline)
    if not prep.ok:
        return
    pre = drive.run_precount(dirs.clone, dirs.cwd, env, deadline)
    if not pre.ok:
        tr.add_reason(pre.reason or "discovery failed")
        return
    if not pre.rules:
        tr.add_reason("no guard found")
        return
    kept, capped = drive.plan_rule_selection(pre.rules)
    if not kept:
        tr.add_reason("case cap")
        return
    for rule_id in capped:
        tr.add_not_drilled({"rule_id": rule_id, "reason": "case cap"})
    if capped:
        tr.add_reason("case cap")
    folder = args.out / "private" / "records" / label
    folder.mkdir(parents=True, exist_ok=True)
    # Freeze the launch policy from the original census environment (real home, SSH
    # socket, credential folders), before any child HOME sanitation. The drill child
    # carries it to the Census launcher and self-test; it is never rebuilt from the
    # sanitised child HOME.
    pol = policy.build_policy(
        label, args.work, args.out, _repo_root(), dict(os.environ),
        host_tmp=tempdir_of(dict(os.environ)), import_root=import_root,
        landlock=landlock_mode)
    argv = drive.build_drill_argv(dirs.clone, folder, kept, capped, pol.to_json())
    child = runner(argv, dirs.cwd, env, deadline)
    outcome = drive.handle_drill_result(child, label, args.out, tr.copying_allowed)
    if not outcome.ok:
        tr.add_reason(outcome.reason or "other")
        return
    tr.set_counts(outcome.counts)


def _isolation_object(result) -> dict:
    """The ``isolation`` object of the Census_Record: backend, self-test, platform, Landlock."""
    out = {"backend": result.backend or "none", "self_test": result.self_test,
           "platform": result.platform}
    abi = getattr(result, "landlock_abi", -1)
    if abi >= 0:
        out["landlock"] = {"mode": getattr(result, "landlock_mode", "required"), "abi": abi}
    return out


def run_census(args: CensusArgs, *, cloner: Any = real_cloner, gate: IsolationGate = real_gate,
               runner: Any = drive.run_drill_child) -> int:
    """Run the gate, then the Label loop and the outputs. ``gate`` is keyword-only by design."""
    result = gate(args)
    if not result.ok:
        print("census: refused: %s" % result.reason, file=sys.stderr)
        return EXIT_REFUSED

    entries = args.census_list.entries
    labels = [label_for(i) for i in range(1, len(entries) + 1)]
    wanted = set(args.only)
    selected = [(lab, e) for lab, e in zip(labels, entries) if not wanted or lab in wanted]
    unselected = [lab for lab in labels if wanted and lab not in wanted]
    started = _utc_now()
    list_bytes = args.list_path.read_bytes()
    private = args.out / "private"
    try:
        args.work.mkdir(parents=True, exist_ok=True)
        private.mkdir(parents=True, exist_ok=True)
        salt = records.new_salt()
        records.write_salt(private, salt)
    except OSError as error:
        print("census: cannot prepare the output folders: %s" % error, file=sys.stderr)
        return EXIT_REFUSED

    import_root = gitenv.trusted_import_root()
    terminals: list[records.TerminalRecord] = []
    for label, entry in selected:
        tr = records.TerminalRecord.begin(label, entry, salt)
        terminals.append(tr)
        try:
            env = gitenv.child_env(args.work / (label + "-home"), args.work / (label + "-tmp"),
                                   import_root)
            _process_label(label, entry, tr, args, cloner, runner, env, import_root,
                           getattr(result, "landlock_mode", "required"))
        except Exception:  # noqa: BLE001 - one Label never stops the loop
            tr.add_reason("other")
        finally:
            try:
                if not tr.finalised:
                    tr.finalise()
            finally:
                delete_label_folders(args.work, label)
                shutil.rmtree(private / "records" / label, ignore_errors=True)

    if {t.label for t in terminals} != {lab for lab, _ in selected}:
        missing = sorted({lab for lab, _ in selected} ^ {t.label for t in terminals})
        print("census: Terminal_Records and selected Labels differ at %s" % missing[0],
              file=sys.stderr)
        return EXIT_REFUSED

    record = records.CensusRecord(
        version=records.RECORD_VERSION, started=started, ended=_utc_now(),
        platform=result.platform, python_version=platform_mod.python_version(),
        git_version=_git_version(args.work),
        isolation=_isolation_object(result),
        list_sha256=hashlib.sha256(list_bytes).hexdigest(), salt=salt, constants=_constants(),
        listed=len(entries), partial=bool(args.only), unselected=unselected, labels=terminals)
    record_path = args.out / "census-record.json"
    published = args.out / "published"
    notes_written = 0
    try:
        records.write_record(record_path, record)
        back = records.decode_record(record_path.read_bytes())
        publish.write_published(published, publish.build_view(back))
        notes = {t.label: notes_mod.note_text(t.label, t.url, t.sha, t.counts.facts)
                 for t in back.labels
                 if t.counts is not None and t.counts.destructive_let_through}
        notes_written = notes_mod.write_notes(private, notes)
    except (OSError, ValueError, TypeError) as error:
        print("census: cannot write the outputs: %s" % error, file=sys.stderr)
        return EXIT_REFUSED
    finally:
        _empty_folder(args.work)

    drilled = sum(1 for t in terminals if t.state == REPOSITORY_STATE_DRILLED)
    print("census: %d notes written" % notes_written)
    print("census: nothing was sent")
    print("census: drilled %d, DID NOT RUN %d, published %s"
          % (drilled, len(terminals) - drilled, published))
    return EXIT_OK


def _empty_folder(work: Path) -> None:
    """Leave the Work_Folder empty: remove every child, links unfollowed."""
    try:
        children = list(os.scandir(work))
    except OSError:
        return
    for child in children:
        path = Path(child.path)
        try:
            if child.is_symlink() or not child.is_dir(follow_symlinks=False):
                path.unlink()
            else:
                delete_tree(path)
        except OSError:
            pass


def main(argv: list[str]) -> int:
    try:
        args = parse_args(argv)
    except UsageError as error:
        print("census: %s" % error, file=sys.stderr)
        return EXIT_USAGE
    except SystemExit as exit_:  # --help
        return int(exit_.code or 0)
    return run_census(args)
