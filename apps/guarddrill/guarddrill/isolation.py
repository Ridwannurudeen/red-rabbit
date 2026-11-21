"""Isolation backend selection, self-test and refusal of unisolated hook rabbits."""

from __future__ import annotations

import dataclasses
import json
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


def launcher_prefix(backend: str) -> tuple[str, ...]:
    return (sys.executable, str(ISOLATE_PATH), "--backend", backend, "--")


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


def run_self_test(backend: str | None, platform: str | None = None) -> IsolationState:
    """Start the canary through the real launcher and judge the result."""
    plat = platform or current_platform()
    if backend is None:
        return IsolationState(None, SELF_TEST_UNAVAILABLE, plat, ())
    prefix = launcher_prefix(backend)
    root = Path(tempfile.mkdtemp(prefix="guarddrill-selftest-"))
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
            done = subprocess.run(
                argv, cwd=str(scratch), capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=SELF_TEST_TIMEOUT,
                check=False, stdin=subprocess.DEVNULL,
            )
            stdout = done.stdout or ""
        except (OSError, subprocess.SubprocessError):
            return IsolationState(backend, SELF_TEST_FAILED, plat, prefix)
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
        return IsolationState(backend, SELF_TEST_PASSED if ok else SELF_TEST_FAILED, plat, prefix)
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
