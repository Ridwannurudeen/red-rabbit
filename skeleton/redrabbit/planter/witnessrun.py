"""Run witness files with pytest inside a stripped worktree.

The worktree is stripped before anything is written (Requirement 5.13). The folder
``.rr-witness/`` then holds the witness files, a planter-owned ``pytest.ini`` and a
planter-owned ``conftest.py``; pytest is pinned to that folder so the project's own
configuration never applies. A ``ContainError`` or ``StripError`` propagates to the caller.

Each run also keeps the context it ran in (``WitnessRun.runner``: the process, the arguments with
the interpreter path and the junit path left out, the configuration, the fixed seeds) and the
failure evidence of its failing cases (``WitnessRun.failures``: case id, failure or error, phase,
first line of the message). A witness run is always a pytest run, so the code under test runs with
pytest loaded; the record says so, and no result of it alone shows what the code does without pytest.
"""

from __future__ import annotations

import os
import re
import shutil
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple

from redrabbit.gate import _import_roots
from redrabbit.gateenv import build_gate_env, pin_cwd
from redrabbit.planter.strip import strip_tree
from redrabbit.procguard import require_started, run_contained
from redrabbit.report.redact import redact
from redrabbit.worktree import _remove_tree

__all__ = ["WITNESS_DIR", "FailureNote", "WitnessRun", "run_witnesses", "run_witnesses_together"]

WITNESS_DIR = ".rr-witness"
EXCERPT_CHARS = 2000

_PYTEST_INI = "[pytest]\nxfail_strict = true\n"
_CONFTEST = (
    '"""Planter-owned: a Hypothesis profile for witnesses."""\n'
    "try:\n"
    "    from hypothesis import HealthCheck, settings\n"
    "except Exception:\n"
    "    pass\n"
    "else:\n"
    '    settings.register_profile(\n'
    '        "rr-witness", deadline=None, database=None,\n'
    "        suppress_health_check=[HealthCheck.too_slow],\n"
    "    )\n"
    '    settings.load_profile("rr-witness")\n'
)
_DESELECTED = re.compile(r"(\d+) deselected")


MESSAGE_CHARS = 300


class FailureNote(NamedTuple):
    """The evidence of one failing case of a junit file."""

    test_id: str
    kind: str  # "failure" or "error"
    phase: str  # "call", "setup", "teardown", "collection" or "unknown"
    message: str


@dataclass(frozen=True)
class WitnessRun:
    exit_code: int | None  # None on timeout
    selected: int
    executed: int
    skipped: int
    deselected: int
    failing_test_ids: tuple[str, ...]
    timed_out: bool
    duration_seconds: float
    stdout_excerpt: str
    runner: tuple[tuple[str, object], ...] = field(default=())  # the run context, key order fixed
    failures: tuple[FailureNote, ...] = field(default=())


def parse_deselected(output: str) -> int:
    """The number in ``N deselected`` of pytest's summary line (0 when there is none)."""
    found = _DESELECTED.findall(output or "")
    return int(found[-1]) if found else 0


def _case_id(classname: str, name: str) -> str:
    parts = [p for p in classname.split(".") if p] if classname else []
    if not parts:
        return name
    return "::".join([parts[0] + ".py", *parts[1:], name])


def read_junit(junit: Path) -> tuple[int, int, list[str]]:
    """``(executed, skipped, failing ids)`` from a junit file; skipped cases are counted directly."""
    try:
        root = ET.parse(junit).getroot()
    except (ET.ParseError, OSError):
        return 0, 0, []
    executed = skipped = 0
    failing: list[str] = []
    for case in root.iter("testcase"):
        if case.find("skipped") is not None:
            skipped += 1
            continue
        bad = case.find("failure") is not None or case.find("error") is not None
        executed += 1
        if bad:
            failing.append(_case_id(case.get("classname") or "", case.get("name") or ""))
    return executed, skipped, failing


def _phase(case: ET.Element, element: ET.Element, test_id: str) -> str:
    message = (element.get("message") or "") + (element.text or "")[:200]
    if element.tag == "failure":
        return "call"
    if "failed on setup" in message:
        return "setup"
    if "failed on teardown" in message:
        return "teardown"
    if not (case.get("classname") or ""):
        return "collection"
    return "unknown"


def read_failures(junit: Path) -> list[FailureNote]:
    """The failure evidence of every failing, non-skipped case of a junit file."""
    try:
        root = ET.parse(junit).getroot()
    except (ET.ParseError, OSError):
        return []
    notes: list[FailureNote] = []
    for case in root.iter("testcase"):
        if case.find("skipped") is not None:
            continue
        element = case.find("failure")
        if element is None:
            element = case.find("error")
        if element is None:
            continue
        test_id = _case_id(case.get("classname") or "", case.get("name") or "")
        first = ((element.get("message") or "").strip().splitlines() or [""])[0]
        notes.append(FailureNote(test_id, element.tag, _phase(case, element, test_id), redact(first)[:MESSAGE_CHARS]))
    return notes


def runner_context(cmd: Sequence[str], junit: Path, env: Mapping[str, str] | None = None) -> tuple[tuple[str, object], ...]:
    """A safe description of how a witness run was started: no local path, and of the environment
    only the hash seed that the planter sets.

    The seeds and the cache provider are read from the command and the environment of the run, so
    the description cannot drift from what ran.
    """
    shown = ["python" if i == 0 else a for i, a in enumerate(cmd)]
    shown = [("--junitxml=<junit>" if a.startswith("--junitxml=") else a) for a in shown]
    seed = next((a.split("=", 1)[1] for a in cmd if a.startswith("--hypothesis-seed=")), None)
    no_cache = any(a == "no:cacheprovider" and cmd[i - 1] == "-p" for i, a in enumerate(cmd) if i)
    return (
        ("process", "pytest"),
        ("pytest_loaded", True),
        ("argv", tuple(shown)),
        ("config", f"{WITNESS_DIR}/pytest.ini"),
        ("rootdir", WITNESS_DIR),
        ("hash_seed", (env or {}).get("PYTHONHASHSEED", "not set")),
        ("hypothesis_seed", seed if seed is not None else "not set"),
        ("cache_provider", not no_cache),
        ("note", "the code under test runs inside this pytest process; the result says nothing about "
                 "its behaviour outside pytest"),
    )


def _write(path: Path, text: str) -> None:
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)


def _prepare(worktree: Path, files: Mapping[str, str]) -> None:
    strip_tree(worktree)
    folder = worktree / WITNESS_DIR
    _remove_tree(folder)
    folder.mkdir(parents=True)
    _write(folder / "pytest.ini", _PYTEST_INI)
    _write(folder / "conftest.py", _CONFTEST)
    for name, source in files.items():
        if name != os.path.basename(name) or name in ("", ".", "..") or name.startswith("."):
            raise ValueError(f"not a plain witness file name: {name!r}")
        _write(folder / name, source)


def _pytest_once(worktree: Path, names: Sequence[str], timeout: float) -> WitnessRun:
    scratch = Path(tempfile.mkdtemp(prefix="rr-witness-run-"))
    try:
        junit = scratch / "w.xml"
        env = build_gate_env(os.environ, scratch)
        pin_cwd(env, worktree)
        env["PYTHONPATH"] = os.pathsep.join(str(p) for p in _import_roots(worktree.resolve()))
        env["PYTHONHASHSEED"] = "0"
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        cmd = [
            sys.executable, "-m", "pytest",
            "-c", f"{WITNESS_DIR}/pytest.ini", "--rootdir", WITNESS_DIR, "--confcutdir", WITNESS_DIR,
            "-p", "no:cacheprovider", "-q", "-rfEsxX", "--hypothesis-seed=0",
            f"--junitxml={junit}",
            *[f"{WITNESS_DIR}/{n}" for n in names],
        ]
        start = time.monotonic()
        # A witness whose pytest never started is did-not-run (ContainError), never an exit code
        # that proof grading could read as "bug is not real".
        proc = require_started(cmd, run_contained(cmd, worktree, env, timeout))
        duration = time.monotonic() - start
        runner = runner_context(cmd, junit, env)
        if proc is None:
            return WitnessRun(None, 0, 0, 0, 0, (), True, duration, "", runner)
        output = (proc.stdout or "") + (proc.stderr or "")
        executed, skipped, failing = read_junit(junit)
        failures = tuple(read_failures(junit))
        deselected = parse_deselected(output)
        return WitnessRun(
            exit_code=proc.returncode,
            selected=executed + skipped + deselected,
            executed=executed,
            skipped=skipped,
            deselected=deselected,
            failing_test_ids=tuple(failing),
            timed_out=False,
            duration_seconds=duration,
            stdout_excerpt=output[-EXCERPT_CHARS:],
            runner=runner,
            failures=failures,
        )
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def run_witnesses(
    worktree: Path, files: Mapping[str, str], run: Sequence[str], timeout: float
) -> dict[str, WitnessRun]:
    """Strip the worktree, place ``files`` in ``.rr-witness/`` and run each name of ``run`` alone."""
    worktree = Path(worktree)
    _prepare(worktree, files)
    results: dict[str, WitnessRun] = {}
    for name in run:
        if name not in files:
            raise KeyError(name)
        results[name] = _pytest_once(worktree, [name], timeout)
    return results


def run_witnesses_together(worktree: Path, files: Mapping[str, str], timeout: float) -> WitnessRun:
    """Strip the worktree and run every file of ``files`` in one pytest run."""
    worktree = Path(worktree)
    _prepare(worktree, files)
    return _pytest_once(worktree, list(files), timeout)
