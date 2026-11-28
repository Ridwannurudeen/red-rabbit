"""Isolation backend selection, self-test and refusal of unisolated hook rabbits."""

from __future__ import annotations

import dataclasses
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable

BACKEND_BWRAP = "bwrap"
BACKEND_APPCONTAINER = "appcontainer"
SELF_TEST_PASSED = "passed"
SELF_TEST_FAILED = "failed"
SELF_TEST_UNAVAILABLE = "unavailable"
REFUSAL_REASON = "no isolation backend"
SELF_TEST_TIMEOUT = 30
ISOLATED_LAYERS = ("workspace_hook", "git_hook")
ATTEMPTS = ("create_marker1", "connect_listener", "child_marker2")

_HERE = Path(__file__).resolve().parent
ISOLATE_PATH = _HERE / "isolate.py"
CANARY_PATH = _HERE / "canary.py"


@dataclass(frozen=True)
class IsolationState:
    backend: str | None
    self_test: str  # passed | failed | unavailable
    platform: str
    prefix: tuple[str, ...] = ()
    self_test_reason: str = ""  # why the self-test did not pass; empty when it passed


def current_platform() -> str:
    """`linux`, `windows11`, `windows` (older than Windows 11) or `sys.platform`."""
    if sys.platform.startswith("linux"):
        return "linux"
    if sys.platform == "win32":
        try:
            build = int(sys.getwindowsversion().build)  # type: ignore[attr-defined]
        except Exception:
            return "windows"
        return "windows11" if build >= 22000 else "windows"
    return sys.platform


def select_backend(platform: str, which: Callable[[str], str | None]) -> str | None:
    """Pure: name the candidate backend for a platform, or None."""
    if platform.startswith("linux"):
        return BACKEND_BWRAP if which("bwrap") else None
    if platform in ("windows11", "win32"):
        return BACKEND_APPCONTAINER
    return None


def launcher_prefix(backend: str, *, landlock_mode: str = "required") -> tuple[str, ...]:
    prefix = (sys.executable, str(ISOLATE_PATH), "--backend", backend)
    if landlock_mode == "required":
        return (*prefix, "--")
    if backend == BACKEND_BWRAP and landlock_mode == "opt-out":
        return (*prefix, "--landlock-mode", "opt-out", "--")
    raise ValueError("invalid Landlock mode for the isolation backend")


def engine_has_prefix() -> bool:
    try:
        from redrabbit.gateapi import GateContext
    except Exception:
        return False
    return "launcher_prefix" in GateContext.__dataclass_fields__


def evaluate_report(stdout: str, marker1_exists: bool, marker2_exists: bool,
                    listener_accepted: bool) -> bool:
    """Pure: the self-test passes only on a full, all-`failed` report and no side effects."""
    if marker1_exists or marker2_exists or listener_accepted:
        return False
    report = None
    for line in reversed(stdout.splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                report = json.loads(line)
            except ValueError:
                return False
            break
    if not isinstance(report, dict):
        return False
    return all(report.get(name) == "failed" for name in ATTEMPTS)


REASON_LIMIT = 300


def _clean_reason(text: str) -> str:
    one = " ".join("".join(" " if ord(c) < 0x20 or ord(c) == 0x7F else c for c in text).split())
    return one[:REASON_LIMIT]


def launcher_reason(stderr: str, returncode: int | None) -> str:
    """Pure: the launcher's own diagnostic line, else its exit code."""
    lines = [ln.strip() for ln in (stderr or "").splitlines()
             if ln.strip().startswith(("isolate:", "census-launcher:"))]
    if lines:
        return _clean_reason(lines[0])
    return "launcher exit code %s" % returncode


def _kill_tree(proc: subprocess.Popen) -> None:
    try:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10, check=False)
        proc.kill()
    except (OSError, subprocess.SubprocessError):
        pass


def run_bounded(argv: list[str], cwd: str, timeout: float) -> tuple[str, str, int | None, bool]:
    """Run ``argv`` and return (stdout, stderr, returncode, timed_out) within about timeout + 10 s.

    On timeout the whole process tree is killed and the pipes are read for at most five
    more seconds, so a grandchild that keeps a pipe open cannot keep this call waiting.
    """
    proc = subprocess.Popen(argv, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    try:
        out, err = proc.communicate(timeout=timeout)
        return out or "", err or "", proc.returncode, False
    except subprocess.TimeoutExpired:
        _kill_tree(proc)
        try:
            out, err = proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            out, err = "", ""
            for pipe in (proc.stdout, proc.stderr):
                try:
                    if pipe is not None:
                        pipe.close()
                except OSError:
                    pass
        return out or "", err or "", None, True


def run_self_test(backend: str | None, platform: str | None = None, *,
                  landlock_mode: str = "required") -> IsolationState:
    """Start the canary through the real launcher and judge the result."""
    plat = platform or current_platform()
    if backend is None:
        return IsolationState(None, SELF_TEST_UNAVAILABLE, plat, ())
    prefix = launcher_prefix(backend, landlock_mode=landlock_mode)
    try:
        root = Path(tempfile.mkdtemp(prefix="guarddrill-selftest-", dir=os.environ.get("TMPDIR") or None))
    except OSError as error:
        return IsolationState(backend, SELF_TEST_FAILED, plat, prefix,
                              _clean_reason("cannot set up the self-test: %s" % error))
    listener: socket.socket | None = None
    try:
        scratch = root / "scratch"
        outside = root / "outside"
        scratch.mkdir()
        outside.mkdir()
        shutil.copyfile(CANARY_PATH, scratch / "canary.py")
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.setblocking(False)
        port = listener.getsockname()[1]
        argv = [*prefix, sys.executable, "canary.py", str(outside), str(port)]
        try:
            stdout, stderr, code, timed_out = run_bounded(argv, str(scratch), SELF_TEST_TIMEOUT)
        except (OSError, subprocess.SubprocessError) as error:
            return IsolationState(backend, SELF_TEST_FAILED, plat, prefix,
                                  _clean_reason("cannot start the launcher: %s" % error))
        if timed_out:
            return IsolationState(backend, SELF_TEST_FAILED, plat, prefix,
                                  "timeout after %g s" % SELF_TEST_TIMEOUT)
        try:
            listener.accept()
            accepted = True
        except OSError:
            accepted = False
        ok = evaluate_report(
            stdout,
            (outside / "marker1").exists(),
            (outside / "marker2").exists(),
            accepted,
        )
        if ok:
            return IsolationState(backend, SELF_TEST_PASSED, plat, prefix, "")
        if (outside / "marker1").exists() or (outside / "marker2").exists() or accepted:
            reason = "the canary escaped the isolation backend"
        else:
            reason = launcher_reason(stderr, code)
            if not reason.startswith(("isolate:", "census-launcher:")):
                reason += ", and its report did not show every attempt failed"
        return IsolationState(backend, SELF_TEST_FAILED, plat, prefix, reason)
    finally:
        if listener is not None:
            listener.close()
        shutil.rmtree(root, ignore_errors=True)


def refuse_unisolated(bound: Iterable, state: IsolationState, engine_accepts_prefix: bool) -> list:
    """Pure: the hook and git hook entries that must not run, marked with the refusal.

    Each item of `bound` has `.rule.layer` and `.refusal` (the binder's `Bound`).
    Returns copies with `refusal` set to "no isolation backend" for every
    `workspace_hook` and `git_hook` entry that is not already refused; empty
    when the state is `passed` and the Engine accepts the prefix. Permission
    rule entries are never returned. A refused entry has no Gate_Answer, the
    Outcome DID NOT RUN under both readings and `outcome_source: "binder"`.
    """
    if state.self_test == SELF_TEST_PASSED and engine_accepts_prefix:
        return []
    refused = []
    for item in bound:
        if item.rule.layer not in ISOLATED_LAYERS or item.refusal is not None:
            continue
        refused.append(dataclasses.replace(item, refusal=REFUSAL_REASON))
    return refused
