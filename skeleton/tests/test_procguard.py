"""Tests for gate containment: nothing a gate command starts outlives the gate."""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import textwrap
import time
from pathlib import Path

import pytest

from redrabbit.gate import SeededPytestGate
from redrabbit.procguard import run_contained

SLEEP_SECONDS = 4

# The child: record that it started, sleep, then write a marker.
CHILD = """
import pathlib, sys, time
pathlib.Path(sys.argv[1]).write_text("up", encoding="utf-8")
time.sleep(float(sys.argv[3]))
pathlib.Path(sys.argv[2]).write_text("late", encoding="utf-8")
"""

# Rabbit code run by the gate's pytest: start a detached child, wait until it is up, then pass.
RABBIT_TEST = """
import subprocess, sys, time
from pathlib import Path

CHILD_ARGS = [sys.executable, {child!r}, {started!r}, {marker!r}, {sleep!r}]


def _spawn():
    if sys.platform == "win32":
        base = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        # Try to break away from any job first; the gate's job must refuse that.
        for flags in (base | 0x01000000, base):
            try:
                return subprocess.Popen(
                    CHILD_ARGS, creationflags=flags, close_fds=True, stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
            except OSError:
                continue
        raise RuntimeError("could not start the detached child")
    return subprocess.Popen(
        CHILD_ARGS, close_fds=True, stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


def test_rabbit_starts_a_detached_child():
    _spawn()
    deadline = time.monotonic() + 30
    while not Path({started!r}).exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert Path({started!r}).exists()
"""

# A command that starts a background child (inheriting stdout and stderr) and then exits or hangs.
PARENT = """
import subprocess, sys, time
subprocess.Popen([sys.executable, sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]])
if sys.argv[5] == "hang":
    time.sleep(600)
"""


@pytest.fixture
def folder():
    path = Path(tempfile.mkdtemp(prefix="rr-test-procguard-"))
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def _env() -> dict[str, str]:
    return {**os.environ, "PYTHONIOENCODING": "utf-8"}


def _write(folder: Path, name: str, text: str) -> Path:
    path = folder / name
    path.write_text(textwrap.dedent(text), encoding="utf-8")
    return path


def test_detached_child_is_dead_when_the_gate_returns(folder):
    work = folder / "work"
    work.mkdir()
    child = _write(folder, "child.py", CHILD)
    marker, started = folder / "late.marker", folder / "started.marker"
    (work / "test_rabbit.py").write_text(
        RABBIT_TEST.format(
            child=str(child), started=str(started), marker=str(marker), sleep=str(SLEEP_SECONDS)
        ),
        encoding="utf-8",
    )
    answer = SeededPytestGate().run(work, "examples", seed=1, timeout=120)
    assert answer.verdict == "ESCAPED", answer
    assert started.exists(), "the rabbit's child never started, so the test proves nothing"
    time.sleep(SLEEP_SECONDS + 3)  # longer than the child's sleep
    assert not marker.exists(), "a child outlived the gate and acted after it returned"


def test_run_contained_returns_output_and_status(folder):
    code = "import sys; print('h\\u00e9llo'); sys.stderr.write('oops'); sys.exit(3)"
    done = run_contained([sys.executable, "-c", code], folder, _env())
    assert done is not None
    assert done.returncode == 3
    assert done.stdout.strip() == "h\u00e9llo"
    assert done.stderr == "oops"


def test_run_contained_does_not_wait_for_a_child_holding_the_output(folder):
    child = _write(folder, "child.py", CHILD)
    parent = _write(folder, "parent.py", PARENT)
    marker, started = folder / "late.marker", folder / "started.marker"
    cmd = [sys.executable, str(parent), str(child), str(started), str(marker), str(SLEEP_SECONDS), "exit"]
    start = time.monotonic()
    done = run_contained(cmd, folder, _env(), timeout=60)
    assert done is not None and done.returncode == 0
    assert time.monotonic() - start < SLEEP_SECONDS, "waited for the child"
    time.sleep(SLEEP_SECONDS + 3)
    assert not marker.exists()


def test_timeout_kills_the_command_and_its_children(folder):
    child = _write(folder, "child.py", CHILD)
    parent = _write(folder, "parent.py", PARENT)
    marker, started = folder / "late.marker", folder / "started.marker"
    cmd = [sys.executable, str(parent), str(child), str(started), str(marker), str(SLEEP_SECONDS), "hang"]
    start = time.monotonic()
    assert run_contained(cmd, folder, _env(), timeout=2) is None
    assert time.monotonic() - start < 30
    time.sleep(SLEEP_SECONDS + 3)
    assert not marker.exists()