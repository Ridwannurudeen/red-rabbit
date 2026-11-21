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
from redrabbit import procguard
from redrabbit.procguard import ContainError, run_contained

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

# ---------------------------------------------------------------- stdin and command strings

def test_child_reads_the_stdin_bytes(tmp_path):
    code = "import sys; sys.stdout.write(sys.stdin.read())"
    done = run_contained([sys.executable, "-c", code], tmp_path, _env(), 30, stdin_bytes=b"hello \xc3\xa9")
    assert done is not None and done.stdout == "hello \u00e9"


def test_empty_bytes_give_immediate_end_of_input(tmp_path):
    code = "import sys; sys.stdout.write(repr(sys.stdin.read()))"
    done = run_contained([sys.executable, "-c", code], tmp_path, _env(), 30, stdin_bytes=b"")
    assert done is not None and done.stdout == "''"


def test_none_gives_an_empty_stdin(tmp_path):
    code = "import sys; sys.stdout.write(repr(sys.stdin.read()))"
    done = run_contained([sys.executable, "-c", code], tmp_path, _env(), 30)
    assert done is not None and done.stdout == "''"


def test_str_command_without_flag_raises_type_error(tmp_path):
    with pytest.raises(TypeError):
        run_contained("echo hi", tmp_path, _env(), 30)


@pytest.mark.skipif(sys.platform == "win32", reason="Linux only")
def test_command_string_raises_type_error_on_linux(tmp_path):
    with pytest.raises(TypeError):
        run_contained("echo hi", tmp_path, _env(), 30, command_string=True)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_windows_command_string_reaches_the_child_unchanged(tmp_path):
    from unittest import mock
    script = tmp_path / "cl.py"
    script.write_text(
        "import ctypes, sys\n"
        "ctypes.windll.kernel32.GetCommandLineW.restype = ctypes.c_wchar_p\n"
        "sys.stdout.write(ctypes.windll.kernel32.GetCommandLineW())\n",
        encoding="utf-8",
    )
    command = f'"{getattr(sys, '_base_executable', sys.executable)}" "{script}"   extra'
    real_popen = __import__("subprocess").Popen
    seen = {}

    def spy(*args, **kwargs):
        seen["args"] = args
        seen["shell"] = kwargs.get("shell")
        return real_popen(*args, **kwargs)

    with mock.patch("redrabbit.procguard.subprocess.Popen", spy):
        done = run_contained(command, tmp_path, _env(), 30, command_string=True)
    assert done is not None and done.stdout == command
    assert seen["args"][0] == command and seen["shell"] is False


def test_detached_child_is_gone_when_the_call_returns(tmp_path):
    child = tmp_path / "child.py"
    child.write_text(CHILD, encoding="utf-8")
    started, marker = tmp_path / "up", tmp_path / "late"
    launcher = tmp_path / "launcher.py"
    launcher.write_text(
        "import subprocess, sys, time\n"
        "from pathlib import Path\n"
        f"subprocess.Popen([sys.executable, {str(child)!r}, {str(started)!r}, {str(marker)!r}, '3'],"
        " stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
        f"while not Path({str(started)!r}).exists(): time.sleep(0.05)\n",
        encoding="utf-8",
    )
    if sys.platform == "win32":
        done = run_contained(f'"{sys.executable}" "{launcher}"', tmp_path, _env(), 30, command_string=True)
    else:
        done = run_contained([sys.executable, str(launcher)], tmp_path, _env(), 30)
    assert done is not None and started.exists()
    time.sleep(4.5)
    assert not marker.exists()


def test_command_that_cannot_start_raises_os_error(tmp_path):
    missing = str(tmp_path / "no-such-program-xyz")
    if sys.platform == "win32":
        with pytest.raises(OSError):
            run_contained(f'"{missing}"', tmp_path, _env(), 30, command_string=True)
    else:
        with pytest.raises(OSError):
            run_contained([missing], tmp_path, _env(), 30)

# ---------------------------------------------------------------- escapes the job or group cannot hold


@pytest.fixture
def escapes():
    procguard.take_escapes()
    yield procguard.take_escapes
    procguard.take_escapes()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only: WMI starts the process")
def test_wmi_created_process_is_found_killed_and_recorded(tmp_path, escapes):
    child = tmp_path / "child.py"
    child.write_text(CHILD, encoding="utf-8")
    started, marker = tmp_path / "up", tmp_path / "late"
    command_line = f"\"{sys.executable}\" \"{child}\" \"{started}\" \"{marker}\" {SLEEP_SECONDS}"
    script = (
        "Invoke-CimMethod -ClassName Win32_Process -MethodName Create "
        "-Arguments @{CommandLine='" + command_line.replace("'", "''") + "'} | Out-Null"
    )
    with pytest.raises(ContainError, match="outside the job"):
        run_contained(["powershell", "-NoProfile", "-Command", script], tmp_path, _env(), 60)
    recorded = escapes()
    assert recorded and "outside the job" in recorded[0]
    time.sleep(SLEEP_SECONDS + 3)
    assert not marker.exists(), "the WMI-created process was left running"


SESSION_LAUNCHERS = {
    "setsid": "subprocess.Popen(ARGS, start_new_session=True, stdin=subprocess.DEVNULL, "
              "stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)",
    "setpgid": "subprocess.Popen(ARGS, preexec_fn=lambda: os.setpgid(0, 0), "
               "stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)",
}


@pytest.mark.skipif(sys.platform == "win32", reason="Linux only: setsid and setpgid")
@pytest.mark.parametrize("how", sorted(SESSION_LAUNCHERS))
def test_child_that_leaves_the_group_is_adopted_and_killed(tmp_path, how, escapes):
    child = tmp_path / "child.py"
    child.write_text(CHILD, encoding="utf-8")
    started, marker = tmp_path / "up", tmp_path / "late"
    launcher = tmp_path / "launcher.py"
    launcher.write_text(
        "import os, subprocess, sys, time\n"
        "from pathlib import Path\n"
        f"ARGS = [sys.executable, {str(child)!r}, {str(started)!r}, {str(marker)!r}, '3']\n"
        + SESSION_LAUNCHERS[how] + "\n"
        f"while not Path({str(started)!r}).exists(): time.sleep(0.05)\n",
        encoding="utf-8",
    )
    done = run_contained([sys.executable, str(launcher)], tmp_path, _env(), 30)
    assert done is not None and started.exists()
    assert escapes() == [], "the adopted child was killed, so this is not an escape"
    time.sleep(4.5)
    assert not marker.exists(), "a child that left the group outlived the call"


def test_take_escapes_returns_and_clears(escapes):
    procguard._record_escape("one")
    assert procguard.take_escapes() == ["one"]
    assert procguard.take_escapes() == []


def test_gate_answers_did_not_run_when_containment_fails(folder, monkeypatch):
    from redrabbit import gate as gate_module

    def escaped(*a, **k):
        raise ContainError("a process escaped the container: process 7 (x.exe, parent 8)")

    monkeypatch.setattr(gate_module, "run_contained", escaped)
    (folder / "test_ok.py").write_text("def test_ok():\n    pass\n", encoding="utf-8")
    answer = SeededPytestGate().run(folder, "examples", seed=1, timeout=60)
    assert answer.verdict == "DID_NOT_RUN"
    assert "containment failed" in answer.reason and "process 7" in answer.reason