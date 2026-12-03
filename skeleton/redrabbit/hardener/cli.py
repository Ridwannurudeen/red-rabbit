"""The ``harden`` command line (design "The CLI flow and exit codes").

``run_harden(argv)`` parses its own arguments (prog ``redrabbit harden``) and works through the steps of
Requirement 1.15 in order: a fault in step n is reported before step n+1 runs. ``prepare`` is steps 1 to 7 and
creates nothing. The credits gate, the capability check and the containment check follow, then
``pipeline.run`` with the planter's breeder and the real boundary.

Exit codes: 0 the run completed with a passed headcount (any mix of CLOSED and NOT CLOSED) or there was no
hole; 1 a missing capability, a ``ContainmentError``, a removal or headcount failure, a changed repository, a
stopped run or an unexpected error; 2 every input fault and a missing ``--confirm-credits``.

Honesty rules of this module (they do not rely on how strict the record loader of the day is):

* A CLOSED promise is kept only when the whole run is clean: not stopped, headcount ``passed``, no escape, no
  error, no unexpected exception. Otherwise every CLOSED entry is turned into NOT CLOSED before the record is
  written, and no diff file is written for it.
* The record is written, then read again through ``hardenrecord.load_file``. The table, the ``git apply``
  lines and the counts are printed from that loaded record only. A record the loader rejects is never printed
  as CLOSED, and the exit code is 1.
* A run that closed no promise says so and prints no ``git apply`` line.

There is no ``--apply`` option (Requirement 17.3): applying a test is the user's decision.
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import os
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from redrabbit import containment, drillcmd, guardscratch, rendercmd
from redrabbit import _guard
from redrabbit.hardener import caps, hardenrecord, holes, isolation, output, pipeline, planterbridge
from redrabbit.hardener.hardenrecord import HardenRecord
from redrabbit.hardener.pipeline import HardenPlan
from redrabbit.inputs import InputError, SpecInfo, read_requirements, resolve_repo
from redrabbit.replay import _resolve_commit

__all__ = [
    "CLOSED_TEXT", "CREDITS_LINE", "DEFAULT_KIRO_CLI", "NO_HOLES_LINE", "plan_text", "prepare", "promise_table",
    "run_harden",
]

DEFAULT_KIRO_CLI = ("kiro-cli",)
CREDITS_LINE = ("harden starts kiro-cli and costs credits. Nothing was started. "
                "Run it again with --confirm-credits to confirm.")
NO_HOLES_LINE = "no holes: nothing to harden"
CLOSED_TEXT = "CLOSED (machine-proved, person sign-off pending)"
NOT_SELECTED_TEXT = "NOT RUN  not selected"
TESTS_FOLDERS = ("tests", "test")
FRESH_MIN, FRESH_MAX, FRESH_DEFAULT = 1, 5, 1
_REASON_CHARS = 300


class _ArgumentError(Exception):
    """A fault in the arguments themselves (argparse). Exit code 2."""


class _Parser(argparse.ArgumentParser):
    def error(self, message: str):  # noqa: D401 - argparse hook
        raise _ArgumentError(message)


def _build_parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="redrabbit harden", allow_abbrev=False,
                     description="prove and propose tests that close the holes of a drill")
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--spec", type=Path, required=True)
    parser.add_argument("--record", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--confirm-credits", action="store_true")
    parser.add_argument("--promise", action="append", default=None)
    parser.add_argument("--fresh", default=None, help="integer from 1 to 5 (default 1)")
    parser.add_argument("--planter-out", type=Path, default=None)
    parser.add_argument("--kiro-cli", nargs="*", default=None)
    return parser


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------


def _write(stream: Any, text: str) -> None:
    try:
        stream.write(text + "\n")
    except UnicodeEncodeError:
        enc = getattr(stream, "encoding", None) or "ascii"
        stream.write(text.encode(enc, "replace").decode(enc) + "\n")
    try:
        stream.flush()
    except (OSError, ValueError):
        pass


def _say(text: str) -> None:
    _write(sys.stdout, text)


def _err(text: str) -> None:
    _write(sys.stderr, text)


def _line(text: object, n: int = _REASON_CHARS) -> str:
    """One printable line, cut at ``n`` characters."""
    flat = " ".join(str(text).split())
    return flat if len(flat) <= n else flat[: n - 3] + "..."


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _norm(path: Path | str) -> str:
    return os.path.normcase(os.path.realpath(str(path)))


def _absolute(path: Path | str) -> Path:
    return Path(os.path.abspath(os.fspath(path)))


# ---------------------------------------------------------------------------
# steps 1 to 7
# ---------------------------------------------------------------------------


def _check_fresh(text: str | None) -> int:
    if text is None:
        return FRESH_DEFAULT
    if text.isascii() and text.isdigit() and FRESH_MIN <= int(text) <= FRESH_MAX:
        return int(text)
    raise InputError(f"--fresh must be an integer from {FRESH_MIN} to {FRESH_MAX}, got {text!r}")


def _read_bytes(path: Path) -> bytes:
    try:
        with open(path, "rb") as handle:
            return handle.read()
    except OSError as exc:
        raise InputError(f"{path}: cannot read record: {exc}") from exc


def _load_record(path: Path) -> tuple[Any, str, dict[str, str]]:
    """The Drill_Record, the sha256 of the Record_File bytes and the raw ``not_tested`` mapping (step 2)."""
    first = _read_bytes(path)
    digest = hashlib.sha256(first).hexdigest()
    record = rendercmd.load_record(path)
    try:
        raw = json.loads(first.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise InputError(f"{path}: not a JSON drill record: {exc}") from exc
    not_tested: Any = raw.get("not_tested", {}) if isinstance(raw, dict) else {}
    if not isinstance(not_tested, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in not_tested.items()):
        raise InputError(f"{path}: key 'not_tested' must map strings to strings")
    if hashlib.sha256(_read_bytes(path)).hexdigest() != digest:
        raise InputError(f"{path}: changed while reading")
    return record, digest, dict(not_tested)


def _check_commit(repo: Path, base_commit: str) -> None:
    try:
        resolved = _resolve_commit(repo, base_commit)
    except (ValueError, OSError):
        raise InputError(f"base commit {base_commit} is not a commit of the repo {repo}") from None
    if resolved != base_commit:
        raise InputError(f"base commit {base_commit} is not a commit of the repo {repo}")

def _tests_path(repo: Path, base_commit: str) -> str:
    """The top-level ``tests``, else ``test``, folder of the Base_Commit (step 7)."""
    try:
        proc = _guard.run_git(["ls-tree", "-d", "--name-only", "-z", base_commit], str(repo), binary=True)
        names = set(proc.stdout.decode("utf-8", errors="replace").split("\0")) if proc.returncode == 0 else set()
    except OSError:
        names = set()
    for name in TESTS_FOLDERS:
        if name in names:
            return name
    raise InputError(f"repo {repo}: base commit {base_commit[:12]} has no top-level folder named "
                     f"{TESTS_FOLDERS[0]!r} or {TESTS_FOLDERS[1]!r}")


def _check_promises(record: Any, spec: SpecInfo, not_tested: Mapping[str, str], named: Sequence[str]):
    seen: set[str] = set()
    for pid in named:
        if pid in seen:
            raise InputError(f"--promise {pid!r} is named twice")
        seen.add(pid)
    selection = holes.select_holes(record, not_tested, list(spec.criteria))
    hole_ids = [h.promise.id for h in selection.holes]
    for pid in named:
        if pid not in hole_ids:
            status = selection.status.get(pid)
            reason = status.reason if status is not None and status.reason else holes.REASON_NOT_IN_SPEC
            raise InputError(f"--promise {pid!r} is not a hole ({reason}); the holes are: "
                             f"{', '.join(hole_ids) if hole_ids else 'none'}")
    selected, unselected = holes.partition(selection, list(named))
    return selection, selected, unselected


def _check_out(out: Path, repo: Path, planter_out: Path) -> None:
    """Requirement 3.5 and 3.6, before the credits gate. Looks only; creates nothing."""
    if os.path.lexists(out):
        if os.path.islink(out) or not os.path.isdir(out):
            raise InputError(f"out folder {out} exists and is not a plain folder; "
                             "give a new or empty folder")
        if any(True for _ in os.scandir(out)):
            raise InputError(f"out folder {out} is not empty; give a new or empty folder")
    real_out = _norm(out)
    for label, other in (("repo", repo), ("planter output", planter_out)):
        if guardscratch.path_within(_norm(other), real_out):
            raise InputError(f"out folder {out} equals or lies inside the {label} {other}; "
                             "give a folder outside both")


def prepare(args: argparse.Namespace) -> HardenPlan:
    """Steps 1 to 7 of Requirement 1.15, in order. Creates nothing, starts nothing."""
    fresh = _check_fresh(getattr(args, "fresh", None))
    kiro = getattr(args, "kiro_cli", None)
    kiro_cli = DEFAULT_KIRO_CLI if kiro is None else drillcmd.check_kiro_cli(kiro)
    record_path = _absolute(args.record)
    record, record_sha, not_tested = _load_record(record_path)
    repo, _head = resolve_repo(args.repo)
    _check_commit(repo, record.base_commit)
    spec = read_requirements(repo, record.base_commit, args.spec)
    if spec.sha256 != record.spec_hash:
        raise InputError(f"the spec hash of {str(args.spec)!r} at commit {record.base_commit[:12]} is "
                         f"{spec.sha256}, but the drill record holds {record.spec_hash}")
    selection, selected, unselected = _check_promises(record, spec, not_tested, list(args.promise or ()))
    planter_out = _absolute(args.planter_out) if args.planter_out is not None else record_path.parent
    out = _absolute(args.out)
    _check_out(out, repo, planter_out)
    if selected:
        tests_path: str | None = _tests_path(repo, record.base_commit)
    else:  # no hole: nothing runs, the folder name is only recorded when it can be found
        try:
            tests_path = _tests_path(repo, record.base_commit)
        except InputError:
            tests_path = None
    return HardenPlan(
        repo=repo, record_path=record_path, record=record, record_sha256=record_sha, spec=spec,
        spec_folder=Path(args.spec), selection=selection, selected=tuple(selected),
        unselected=tuple(unselected), tests_path=tests_path, fresh=fresh, planter_out=planter_out, out=out,
        kiro_cli=tuple(kiro_cli), confirm=bool(getattr(args, "confirm_credits", False)))


def plan_text(plan: HardenPlan) -> str:
    """The credit plan, without the credits line. Pure."""
    ids = [h.promise.id for h in plan.selected]
    lines = [
        f"repo: {plan.repo}",
        f"base commit: {plan.base_commit[:12]}",
        f"spec folder: {Path(plan.spec_folder).as_posix()}",
        f"record file: {plan.record_path}",
        f"selected holes: {' '.join(ids) if ids else 'none'}",
    ]
    if plan.unselected:
        lines.append(f"not selected: {' '.join(h.promise.id for h in plan.unselected)}")
    lines += [
        f"tests path: {plan.tests_path}",
        f"fresh candidates per hole: {plan.fresh}",
        f"planter output: {plan.planter_out}",
        f"kiro-cli: {' '.join(plan.kiro_cli)}",
        f"at most {2 * len(ids)} Kiro sessions",
        "2 Credit_Readings (separate from the sessions)",
    ]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# the table
# ---------------------------------------------------------------------------


def _diff_text(entry: Any, out: Path | None) -> str:
    rel = _get(entry, "diff_path")
    if not rel:
        return ""
    return str(out / rel) if out is not None else str(rel)


def promise_table(record: Any, out: Path | None = None) -> str:
    """One line per Hole of the input record, read from a loaded Harden_Record only.

    A selected CLOSED entry reads ``CLOSED (machine-proved, person sign-off pending)`` (presentation only;
    the stored state is ``CLOSED``). A selected NOT CLOSED entry reads ``NOT CLOSED`` with its failing proof.
    An unselected entry reads ``NOT RUN  not selected``.
    """
    lines: list[str] = []
    for entry in _get(record, "promises", ()):
        pid = _get(entry, "promise_id")
        state = _get(entry, "state")
        if not _get(entry, "selected"):
            lines.append(f"{pid}  {NOT_SELECTED_TEXT}")
            continue
        diff = _diff_text(entry, out)
        if state == "CLOSED":
            lines.append(f"{pid}  {CLOSED_TEXT}" + (f"  {diff}" if diff else ""))
        else:
            text = f"{pid}  NOT CLOSED  failing proof: {_get(entry, 'failing_proof')}"
            reason = _get(entry, "reason")
            if reason:
                text += f"  ({_line(reason)})"
            if diff:
                text += f"  {diff}"
            lines.append(text)
    return "\n".join(lines) + ("\n" if lines else "")


def _counts(record: Any) -> tuple[int, int, int]:
    closed = not_closed = not_run = 0
    for entry in _get(record, "promises", ()):
        if not _get(entry, "selected"):
            not_run += 1
        elif _get(entry, "state") == "CLOSED":
            closed += 1
        else:
            not_closed += 1
    return closed, not_closed, not_run


def _final_line(record: Any, out: Path) -> str:
    closed, not_closed, not_run = _counts(record)
    sessions = _get(_get(record, "sessions_started"), "total", 0)
    return (f"out folder: {out}  CLOSED: {closed}  NOT CLOSED: {not_closed}  NOT RUN: {not_run}  "
            f"Kiro sessions started: {sessions}")


# ---------------------------------------------------------------------------
# the run
# ---------------------------------------------------------------------------


def _unclean_reason(outcome: Any) -> str:
    """Why no CLOSED promise of this outcome may stand, or ``""`` for a clean run.

    Read from the outcome itself, not from the loader: the loader of the day may be looser.
    """
    record = outcome.record
    if record.stopped:
        return f"run stopped: {record.stopped}"
    if outcome.exception is not None:
        return f"unexpected error: {type(outcome.exception).__name__}"
    if outcome.errors:
        return "errors during the run"
    if record.escapes:
        return "an escaped process was recorded"
    result = (record.headcount or {}).get("result") if isinstance(record.headcount, dict) else None
    if record.promises and any(p.selected for p in record.promises) and result != "passed":
        return f"headcount {result}"
    if outcome.exit_code != 0:
        return "the pipeline reported a failure"
    return ""


def _demote(entry: Any, reason: str) -> Any:
    """A CLOSED selected entry that may not stand: NOT CLOSED, no diff, as ``pipeline`` does for a stopped run."""
    if not entry.selected:
        return entry
    if entry.state == "CLOSED":
        entry = dataclasses.replace(entry, state="NOT CLOSED", failing_proof="hardener session",
                                    reason=_line(reason))
    return dataclasses.replace(entry, diff_path=None, diff=None)


def _vet(outcome: Any) -> tuple[HardenRecord, dict[str, bytes], str]:
    """The record to write, the diffs that may be written and the reason the run is not clean (or ``""``)."""
    reason = _unclean_reason(outcome)
    record = outcome.record
    if not reason:
        return record, dict(outcome.diffs), ""
    promises = [_demote(p, reason) for p in record.promises]
    return dataclasses.replace(record, promises=promises), {}, reason


def _print_plan_and_gate(plan: HardenPlan) -> int:
    _say(plan_text(plan).rstrip("\n"))
    _say(CREDITS_LINE)
    return 2


def _execute(plan: HardenPlan) -> int:
    out = plan.out
    boundary = isolation.OsBoundary(repo=plan.repo, record_file=plan.record_path,
                                    planter_out=plan.planter_out, out_folder=out)
    try:
        outcome = pipeline.run(plan, breeder=planterbridge.PlanterBreeder(plan), boundary=boundary)
    except containment.ContainmentError as exc:
        _err(f"error: {exc}")
        return 1
    except Exception as exc:  # noqa: BLE001 - nothing was recorded; say so
        _err(f"error: unexpected {type(exc).__name__}: {_line(exc)}; no record was written and no promise was closed")
        return 1
    return _report(plan, outcome)


def _report(plan: HardenPlan, outcome: Any) -> int:
    out = plan.out
    record, diffs, unclean = _vet(outcome)
    for message in outcome.errors:
        _err(f"error: {_line(message, 2000)}")
    if outcome.exception is not None:
        _err(f"error: unexpected {type(outcome.exception).__name__}: {_line(outcome.exception)}")
    try:
        output.write_out_folder(out, record, diffs)
    except (OSError, ValueError, hardenrecord.RecordError) as exc:
        _err(f"error: the record could not be written: {_line(exc, 2000)}; no promise is reported as closed")
        return 1
    path = out / output.RECORD_NAME
    try:
        loaded = hardenrecord.load_file(path)
    except hardenrecord.RecordError as exc:
        _err(f"error: the record at {path} was rejected by the loader: {_line(exc, 2000)}; "
             "no promise is reported as closed")
        return 1
    _say(promise_table(loaded, out).rstrip("\n"))
    closed, _not_closed, _not_run = _counts(loaded)
    code = 0
    if unclean:
        _err(f"error: the run did not finish cleanly ({unclean}); no promise was closed and no diff was kept. "
             f"Record: {path}")
        code = 1
    elif _get(loaded, "stopped") or _get(_get(loaded, "headcount"), "result") == "failed":
        code = 1
    if closed:
        for text in output.apply_lines(loaded, plan.repo, out):
            _say(text)
    elif plan.selected:
        _say("no promise was closed; there is nothing to apply")
    _say(_final_line(loaded, out))
    return code


def run_harden(argv: Sequence[str]) -> int:
    """The ``harden`` command. Returns the exit code."""
    try:
        args = _build_parser().parse_args(list(argv))
    except _ArgumentError as exc:
        _err(f"redrabbit harden: error: {exc}")
        return 2
    except SystemExit as exc:  # --help
        return exc.code if isinstance(exc.code, int) else 0
    try:
        plan = prepare(args)
    except InputError as exc:
        _err(f"error: {exc}")
        return 2
    except Exception as exc:  # noqa: BLE001
        _err(f"error: unexpected {type(exc).__name__}: {_line(exc)}")
        return 1
    if not plan.selection.holes:
        return _no_holes(plan)
    if not plan.confirm:
        return _print_plan_and_gate(plan)
    missing = caps.check()
    if missing:
        for name in missing:
            _err(f"missing capability: {name}")
        _err(caps.MISSING_SENTENCE)
        return 1
    try:
        containment.verify(plan.repo)
    except containment.ContainmentError as exc:
        _err(f"error: {exc}")
        return 1
    return _execute(plan)


def _no_holes(plan: HardenPlan) -> int:
    """Step 6b: nothing to do. Writes an empty-promises record, starts nothing, needs no credits flag."""
    _say(NO_HOLES_LINE)
    try:
        outcome = pipeline.run(plan, breeder=None, boundary=None)
        output.write_out_folder(plan.out, outcome.record, {})
        hardenrecord.load_file(plan.out / output.RECORD_NAME)
    except Exception as exc:  # noqa: BLE001
        _err(f"error: the empty record could not be written: {type(exc).__name__}: {_line(exc, 2000)}")
        return 1
    return 0
