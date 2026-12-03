"""Tests for gate containment: nothing a gate command starts outlives the gate."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import threading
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
    # The machine-wide run lock makes a run wait for any other contained run on the machine
    # (another checkout, another test process). That wait is not part of the command, so take
    # the lock first and time only the run inside it.
    with procguard._exclusive_run(_env()) as held_env:
        start = time.monotonic()
        done = run_contained(cmd, folder, held_env, timeout=60)
        elapsed = time.monotonic() - start
    assert done is not None and done.returncode == 0
    assert elapsed < SLEEP_SECONDS, "waited for the child"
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


def test_command_that_cannot_start(tmp_path):
    missing = str(tmp_path / "no-such-program-xyz")
    if sys.platform == "win32":
        with pytest.raises(OSError):
            run_contained(f'"{missing}"', tmp_path, _env(), 30, command_string=True)
    else:
        # Under the PID namespace the command is exec'd inside bwrap, so a missing program is a
        # bwrap exec failure (a non-zero exit), not a Popen OSError.
        done = run_contained([missing], tmp_path, _env(), 30)
        assert done is not None and done.returncode != 0

# ---------------------------------------------------------------- escapes the job or group cannot hold


@pytest.fixture
def escapes():
    procguard.take_escapes()
    yield procguard.take_escapes
    procguard.take_escapes()


def _pid_alive(pid: int) -> bool:
    """True while the process ``pid`` is running."""
    if sys.platform == "win32":
        import ctypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = ctypes.c_void_p
        k32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        k32.WaitForSingleObject.restype = ctypes.c_uint32
        k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        k32.CloseHandle.argtypes = [ctypes.c_void_p]
        handle = k32.OpenProcess(0x00100000 | 0x1000, 0, pid)  # SYNCHRONIZE | QUERY_LIMITED
        if not handle:
            return False
        try:
            return k32.WaitForSingleObject(handle, 0) == 0x102  # WAIT_TIMEOUT
        finally:
            k32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def _wait_until(predicate, seconds: float = 30.0) -> bool:
    """Poll ``predicate`` every 50 ms for at most ``seconds``; return its last value."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return bool(predicate())


def _kill_tree(pid: int) -> None:
    if sys.platform == "win32":
        subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            capture_output=True, encoding="utf-8", errors="replace", check=False,
        )
    else:
        try:
            os.kill(pid, 9)
        except ProcessLookupError:
            pass


# WMI shows a console window for the process it creates unless it is given a
# Win32_ProcessStartup with ShowWindow = 0 (SW_HIDE). The startup object changes neither the
# command line nor the creating provider host, so attribution is unaffected.
_WMI_HIDDEN_STARTUP = (
    "$si = New-CimInstance -ClassName Win32_ProcessStartup -ClientOnly "
    "-Property @{ShowWindow = [uint16]0}; "
)
_WMI_CREATE = "Invoke-CimMethod -ClassName Win32_Process -MethodName Create "
# The powershell.exe that runs a WMI script starts hidden and never prompts.
_PS_HIDDEN = ["-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden"]


def _wmi_script(command_line: str) -> str:
    return (
        _WMI_HIDDEN_STARTUP
        + "$r = " + _WMI_CREATE
        + "-Arguments @{CommandLine='" + command_line.replace("'", "''") + "'; "
        "ProcessStartupInformation = $si}; "
        "[Console]::Out.Write($r.ProcessId)"
    )


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only: WMI starts the process")
def test_wmi_created_process_is_found_killed_and_recorded(tmp_path, escapes):
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    child = scratch / "child.py"
    child.write_text(CHILD, encoding="utf-8")
    started, marker = scratch / "up", scratch / "late"
    # The command line names the scratch folder, so the process is attributed to the run.
    # It sleeps long enough that only a kill can stop it before it writes the marker.
    command_line = f"\"{sys.executable}\" \"{child}\" \"{started}\" \"{marker}\" 120"
    with pytest.raises(ContainError, match="outside the job") as raised:
        run_contained(
            ["powershell", *_PS_HIDDEN, "-Command", _wmi_script(command_line)],
            scratch, _env(), 90,
        )
    recorded = escapes()
    assert recorded and "outside the job" in recorded[0]
    pids = [int(n) for n in re.findall(r"process (\d+) \(", str(raised.value))]
    assert pids, str(raised.value)
    assert _wait_until(lambda: not any(_pid_alive(pid) for pid in pids)), "an escaped process is still running"
    assert not marker.exists(), "the WMI-created process was left running"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only: WMI starts the process")
def test_wmi_process_that_does_not_name_the_run_survives_and_the_answer_is_did_not_run(
    tmp_path, escapes, monkeypatch
):
    """An unattributed launcher child is never killed, but the run proves nothing."""
    from redrabbit import gate as gate_module

    scratch = tmp_path / "scratch"
    scratch.mkdir()
    (scratch / "test_ok.py").write_text("def test_ok():\n    pass\n", encoding="utf-8")
    command_line = f'"{sys.executable}" -c "import time; time.sleep(60)"'
    powershell = shutil.which("powershell")
    assert powershell, "powershell is not on PATH"
    real_run = gate_module.run_contained

    def through_wmi(cmd, cwd, env, timeout=None, *args, **kwargs):
        # The gate's command is replaced by one that starts the child through WMI.
        return real_run([powershell, *_PS_HIDDEN, "-Command", _wmi_script(command_line)],
                        cwd, _env(), timeout)

    monkeypatch.setattr(gate_module, "run_contained", through_wmi)
    answer = SeededPytestGate().run(scratch, "examples", seed=1, timeout=90)
    pids = [int(n) for n in re.findall(r"process (\d+) \(", answer.reason)]
    try:
        assert answer.verdict == "DID_NOT_RUN", answer
        assert pids, f"the reason names no process id: {answer.reason!r}"
        reason = answer.reason.lower()
        assert "containment failed" in reason
        assert "python" in reason, "the reason must name the image"
        assert "parent" in reason and "wmiprvse.exe" in reason, "the reason must name the parent"
        assert all(_pid_alive(pid) for pid in pids), "an unattributed process was killed"
        assert escapes() == [], "an unattributed process must not enter the escape ledger"
    finally:
        for pid in pids:
            _kill_tree(pid)
        _wait_until(lambda: not any(_pid_alive(pid) for pid in pids), 15)


def test_unrelated_process_started_during_a_run_is_left_alone(tmp_path, escapes):
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    other = Path(tempfile.mkdtemp(prefix="rr-test-unrelated-"))
    up, go = scratch / "up", scratch / "go"
    command = scratch / "command.py"
    command.write_text(
        "import sys, time\n"
        "from pathlib import Path\n"
        f"Path({str(up)!r}).write_text('up', encoding='utf-8')\n"
        "deadline = time.monotonic() + 60\n"
        f"while not Path({str(go)!r}).exists() and time.monotonic() < deadline:\n"
        "    time.sleep(0.05)\n",
        encoding="utf-8",
    )
    started: list[subprocess.Popen] = []

    def start_unrelated() -> None:
        # Not a child of the command and nothing in its command line names the scratch folder.
        if _wait_until(up.exists, 50):
            started.append(subprocess.Popen(
                [sys.executable, "-c", "import time; time.sleep(120)"], cwd=other,
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            ))
        go.write_text("go", encoding="utf-8")

    starter = threading.Thread(target=start_unrelated)
    starter.start()
    try:
        done = run_contained([sys.executable, str(command)], scratch, _env(), 90)
        starter.join(timeout=60)
        assert done is not None and done.returncode == 0
        assert started, "the unrelated process was never started, so the test proves nothing"
        assert escapes() == [], "an unrelated process was reported as an escape"
        assert started[0].poll() is None, "an unrelated process was killed"
    finally:
        starter.join(timeout=60)
        for proc in started:
            _kill_tree(proc.pid)
            try:
                proc.wait(timeout=30)
            except subprocess.TimeoutExpired:
                pass
        shutil.rmtree(other, ignore_errors=True)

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


# The command a hook runs: double fork, then the grandchild leaves the session, leaves the
# working directory and replaces itself with a command line that names no run path.
DOUBLE_FORK_HOOK = """
import os, sys, time
from pathlib import Path

up, marker, code = sys.argv[1], sys.argv[2], sys.argv[3]
if os.fork() == 0:
    if os.fork() == 0:
        os.setsid()
        os.chdir("/")
        os.execv(sys.executable, [sys.executable, "-c", code, up, marker, "3"])
    deadline = time.monotonic() + 30
    while not Path(up).exists() and time.monotonic() < deadline:
        time.sleep(0.01)
    time.sleep(0.3)
    os._exit(0)
deadline = time.monotonic() + 30
while not Path(up).exists() and time.monotonic() < deadline:
    time.sleep(0.01)
time.sleep(0.3)
"""

# The grandchild after exec: record its pid, wait, then write a marker outside the scratch folder.
DISOWNED_CHILD = """
import os, sys, time
from pathlib import Path
Path(sys.argv[1]).write_text(str(os.getpid()), encoding="utf-8")
time.sleep(float(sys.argv[3]))
Path(sys.argv[2]).write_text("late", encoding="utf-8")
"""


@pytest.mark.skipif(sys.platform == "win32", reason="Linux only: fork, setsid and /proc")
def test_double_forked_child_that_changed_session_cwd_and_argv_is_killed(tmp_path, escapes):
    scratch = tmp_path / "scratch"
    outside = tmp_path / "outside"
    scratch.mkdir()
    outside.mkdir()
    hook = scratch / "hook.py"
    hook.write_text(DOUBLE_FORK_HOOK, encoding="utf-8")
    up, marker = outside / "up", outside / "late"
    cmd = [sys.executable, str(hook), str(up), str(marker), DISOWNED_CHILD]
    done = run_contained(cmd, scratch, _env(), 60)
    assert done is not None and done.returncode == 0, done
    assert up.exists(), "the grandchild never started, so the test proves nothing"
    assert escapes() == [], "the descendant was killed with the namespace, so this is not an escape"
    time.sleep(4.5)  # longer than the child's delay
    assert not marker.exists(), "the disowned descendant outlived the namespace and wrote its marker"


# The middle parent exits at once, so pre-namespace the engine would have adopted the
# grandchild. The grandchild leaves the session and the working directory, then would write
# a marker that names no run path.
ORPHAN_HOOK = """
import os, sys, time
from pathlib import Path

up, marker, code = sys.argv[1], sys.argv[2], sys.argv[3]
if os.fork() == 0:
    if os.fork() == 0:
        os.setsid()
        os.chdir("/")
        os.execv(sys.executable, [sys.executable, "-c", code, up, marker])
    os._exit(0)
deadline = time.monotonic() + 30
while not Path(up).exists() and time.monotonic() < deadline:
    time.sleep(0.01)
"""

# The grandchild after exec: record that it started, wait, then write a marker outside Scratch.
ORPHAN_CHILD = """
import sys, time
from pathlib import Path
Path(sys.argv[1]).write_text("up", encoding="utf-8")
time.sleep(3)
Path(sys.argv[2]).write_text("late", encoding="utf-8")
"""


@pytest.mark.skipif(sys.platform == "win32", reason="Linux only: fork, setsid and /proc")
def test_orphan_grandchild_dies_with_the_namespace_and_the_run_completes(tmp_path, escapes):
    # L9 is closed (Requirement 12): a double-forked, session- and cwd-changed grandchild whose
    # middle parent exited runs in the PID namespace, so it dies with the namespace init and
    # cannot be adopted by the engine. The run completes; it is not a cannot-be-attributed
    # DID NOT RUN, and no late marker is written.
    scratch = tmp_path / "scratch"
    outside = tmp_path / "outside"
    scratch.mkdir()
    outside.mkdir()
    hook = scratch / "hook.py"
    hook.write_text(ORPHAN_HOOK, encoding="utf-8")
    up, marker = outside / "up", outside / "late"
    done = run_contained([sys.executable, str(hook), str(up), str(marker), ORPHAN_CHILD],
                         scratch, _env(), 60)
    assert done is not None, "a namespace run completes; it is not a cannot-be-attributed DID NOT RUN"
    assert up.exists(), "the grandchild never started, so the test proves nothing"
    assert escapes() == [], "the grandchild died with the namespace, so this is not an escape"
    time.sleep(4.5)  # longer than the grandchild's delay
    assert not marker.exists(), "the orphan outlived the namespace and wrote its marker"


# The command line of the cmd that WMI starts: it starts the worker, stays about one second
# and exits. The worker's parent is then a process that is gone.
WMI_MIDDLE = "cmd.exe /c start \"\" /b \"{python}\" -c \"import time; time.sleep(60)\" & ping -n 2 127.0.0.1 >nul"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only: WMI starts the process")
def test_worker_started_by_a_short_lived_wmi_process_is_left_running_and_the_run_fails(
    tmp_path, escapes
):
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    powershell = shutil.which("powershell")
    assert powershell, "powershell is not on PATH"
    script = (
        _WMI_HIDDEN_STARTUP
        + "$r = " + _WMI_CREATE
        + "-Arguments @{CommandLine='" + WMI_MIDDLE.format(python=sys.executable).replace("'", "''")
        + "'; ProcessStartupInformation = $si}; $mid = [int]$r.ProcessId; "
        "while (Get-Process -Id $mid -ErrorAction SilentlyContinue) { Start-Sleep -Milliseconds 100 }"
    )
    pids: list[int] = []
    try:
        with pytest.raises(ContainError) as raised:
            run_contained([powershell, *_PS_HIDDEN, "-Command", script], scratch, _env(), 90)
        text = str(raised.value)
        found = re.findall(r"process (\d+) \(([^,]+),", text)
        pids = [int(n) for n, _ in found]
        workers = [int(n) for n, name in found if name.startswith("python")]
        assert workers, f"the worker is not named: {text!r}"
        assert all(_pid_alive(pid) for pid in workers), "an unattributed process was killed"
        assert escapes() == [], "an unattributed process must not enter the escape ledger"
    finally:
        for pid in pids:
            _kill_tree(pid)
        _wait_until(lambda: not any(_pid_alive(pid) for pid in pids), 15)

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
# ---------------------------------------------------------------- task host housekeeping

_SYS_ROOT = r"C:\Windows"
_SCHEDULE_PID = 900
_HOST_PID = 100


def _fake_watch(monkeypatch, after, images):
    """A Windows watch over a made-up process table: ``after`` maps (pid, created) to
    (parent, image, sid); ``images`` maps pid to its full image path."""
    watch = object.__new__(procguard._WindowsWatch)
    watch.sid = "S-1"
    watch.scheduler = (_SCHEDULE_PID, 1)
    watch.needles = ()
    watch.before = set()
    watch._lock = threading.Lock()
    watch.seen = {}
    watch.parents = {}
    watch.tree = {}
    watch.unrecorded = []
    watch.record_error = None
    watch.poll_error = None
    watch.container = None
    watch._stop = threading.Event()
    watch._thread = threading.Thread(target=lambda: None)
    watch._thread.start()
    procs = {key[0]: (info[0], info[1]) for key, info in after.items()}
    procs[_SCHEDULE_PID] = (4, "svchost.exe")
    times = {pid: born for pid, born in after}
    times[_SCHEDULE_PID] = 1
    monkeypatch.setattr(procguard, "_pid_created", times.get)
    monkeypatch.setattr(procguard, "_procs_now", lambda: procs)
    monkeypatch.setattr(procguard, "_snapshot", lambda: after)
    monkeypatch.setattr(procguard, "_command_line", lambda pid: "")
    monkeypatch.setattr(procguard, "_image_path", lambda pid: images.get(pid))
    monkeypatch.setenv("SystemRoot", _SYS_ROOT)
    return watch


windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Windows only: task host rule")


@windows_only
@pytest.mark.parametrize("name, path, expected", [
    ("taskhostw.exe", r"C:\Windows\System32\taskhostw.exe", True),
    ("taskhostw.exe", r"c:\WINDOWS\system32\TASKHOSTW.EXE", True),
    ("backgroundtaskhost.exe", r"C:\Windows\System32\backgroundTaskHost.exe", True),
    ("taskhostw.exe", r"C:\Windows\SysWOW64\taskhostw.exe", False),
    ("taskhostw.exe", r"C:\Users\me\System32\taskhostw.exe", False),
    ("taskhostw.exe", r"C:\Windows\System32\sub\taskhostw.exe", False),
    ("taskhostw.exe", None, False),
    ("cmd.exe", r"C:\Windows\System32\cmd.exe", False),
    ("python.exe", r"C:\Windows\System32\python.exe", False),
])
def test_housekeeping_image_rule(name, path, expected):
    assert procguard._is_housekeeping_image(name, path, _SYS_ROOT) is expected
    assert procguard._is_housekeeping_image(name, path, None) is False


@windows_only
@pytest.mark.parametrize("parent", [_SCHEDULE_PID, 77])
def test_task_host_started_by_the_scheduler_or_a_launcher_is_ignored(monkeypatch, parent):
    after = {(_HOST_PID, 5): (parent, "taskhostw.exe", "S-1")}
    if parent == 77:  # a launcher: the WMI provider host
        after[(77, 4)] = (4, "wmiprvse.exe", "S-1")
    watch = _fake_watch(monkeypatch, after, {_HOST_PID: _SYS_ROOT + r"\System32\taskhostw.exe"})
    suspects, unknown = watch._suspects()
    assert suspects == {} and unknown == {}
    watch._stop.set()


@windows_only
@pytest.mark.parametrize("name", ["cmd.exe", "python.exe"])
def test_other_children_of_the_same_launcher_still_fail_the_run(monkeypatch, name):
    after = {
        (_HOST_PID, 5): (_SCHEDULE_PID, "taskhostw.exe", "S-1"),
        (200, 6): (_SCHEDULE_PID, name, "S-1"),
    }
    watch = _fake_watch(monkeypatch, after, {
        _HOST_PID: _SYS_ROOT + r"\System32\taskhostw.exe", 200: _SYS_ROOT + rf"\System32\{name}"})
    suspects, unknown = watch._suspects()
    assert suspects == {}
    assert [key[0] for key in unknown] == [200]
    errors, left = watch.finish(None)
    assert errors == [] and len(left) == 1 and "cannot be attributed" in left[0]


@windows_only
def test_a_process_the_ignored_task_host_starts_is_still_counted(monkeypatch):
    after = {
        (_HOST_PID, 5): (_SCHEDULE_PID, "taskhostw.exe", "S-1"),
        (200, 6): (_HOST_PID, "cmd.exe", "S-1"),
    }
    watch = _fake_watch(monkeypatch, after, {_HOST_PID: _SYS_ROOT + r"\System32\taskhostw.exe"})
    _, unknown = watch._suspects()
    assert [key[0] for key in unknown] == [200]
    watch._stop.set()


@windows_only
def test_task_host_outside_system32_or_with_an_unreadable_path_still_fails(monkeypatch):
    after = {(_HOST_PID, 5): (_SCHEDULE_PID, "taskhostw.exe", "S-1")}
    for images in ({_HOST_PID: r"C:\Temp\taskhostw.exe"}, {}):
        watch = _fake_watch(monkeypatch, after, images)
        _, unknown = watch._suspects()
        assert [key[0] for key in unknown] == [_HOST_PID]
        watch._stop.set()


@windows_only
def test_a_process_under_a_reused_parent_pid_is_not_attributed_to_the_run(monkeypatch):
    # Pid 50 was a process of the run (created at 10) and exited. An unrelated process
    # (a driver shell, created at 20) then took pid 50 and started a sleep (pid 60), and
    # has itself exited by the time the run ends. The sleep is not the run's.
    after = {(60, 30): (50, "sleep.exe", "S-1")}
    watch = _fake_watch(monkeypatch, after, {})
    watch.tree = {50: frozenset({10})}
    # what the poll reads for pid 50 when the sleep appears: another process now
    monkeypatch.setattr(procguard, "_pid_created", lambda pid: {50: 20, 60: 30}.get(pid), raising=False)
    suspects, unknown = watch._suspects()
    assert suspects == {} and unknown == {}
    watch._stop.set()


@windows_only
def test_a_process_under_a_real_exited_run_parent_is_still_an_escape(monkeypatch):
    after = {(60, 30): (50, "sleep.exe", "S-1")}
    watch = _fake_watch(monkeypatch, after, {})
    watch.tree = {50: frozenset({10})}
    monkeypatch.setattr(procguard, "_pid_created", lambda pid: {50: 10, 60: 30}.get(pid), raising=False)  # same process
    suspects, _ = watch._suspects()
    assert [key[0] for key in suspects] == [60]
    watch._stop.set()


def test_exclusive_run_is_the_old_context_manager_and_holds_the_turn():
    assert procguard.exclusive_run is procguard._exclusive_run
    assert "exclusive_run" in procguard.__all__
    with procguard.exclusive_run(_env()) as held_env:
        if sys.platform == "win32":
            assert held_env.get(procguard.RUN_LOCK_ENV) == "1"


def test_escapes_pending_shows_an_entry_without_draining_it(escapes):
    procguard._record_escape("pending one")
    assert procguard.escapes_pending() == ["pending one"]
    assert procguard.escapes_pending() == ["pending one"]
    assert procguard.take_escapes() == ["pending one"]
    assert procguard.escapes_pending() == []


# ---------------------------------------------------------------- console host grace wait

SYSTEM_ROOT = "C:\\Windows"
CONHOST = "C:\\Windows\\System32\\conhost.exe"


@pytest.mark.parametrize("image, parent, job_active, expected", [
    (CONHOST, 10, False, True),
    (CONHOST.upper(), 10, False, True),
    (CONHOST.replace("\\", "/"), 10, False, True),
    ("C:\\Windows\\System32\\..\\System32\\conhost.exe", 10, False, True),
    ("C:\\Windows\\SysWOW64\\conhost.exe", 10, False, False),
    ("C:\\Temp\\conhost.exe", 10, False, False),
    ("C:\\Windows\\System32\\conhost.exe.exe", 10, False, False),
    ("C:\\Windows\\System32\\cmd.exe", 10, False, False),
    (None, 10, False, False),
    (CONHOST, 99, False, False),
    (CONHOST, 10, True, False),
])
def test_conhost_grace_qualification(image, parent, job_active, expected):
    tree = {10: 1, 11: 2}
    assert procguard._conhost_qualifies(image, SYSTEM_ROOT, parent, tree, job_active) is expected


def test_conhost_grace_needs_a_system_root():
    assert not procguard._conhost_qualifies(CONHOST, None, 10, {10: 1}, False)


def test_conhost_grace_uses_the_resolver_on_both_paths():
    seen: list[str] = []

    def resolve(path: str) -> str:
        seen.append(path)
        return path.replace("Link", "System32")

    assert procguard._conhost_qualifies(
        "C:\\Windows\\Link\\conhost.exe", SYSTEM_ROOT, 10, {10: 1}, False, resolve)
    assert len(seen) == 2


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps = 0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds
        self.sleeps += 1


def _settle(suspects, alive, qualifies=lambda key, info: True, grace=5.0):
    clock = _Clock()
    killed: list[tuple[int, int]] = []
    problems = procguard._settle_suspects(
        suspects, qualifies, alive, lambda pid, created: killed.append((pid, created)),
        clock, clock.sleep, grace)
    return problems, killed, clock


def test_conhost_that_exits_within_the_grace_is_not_reported():
    key = (4242, 777)
    checks: list[tuple[int, int]] = []

    def alive(pid, created):
        checks.append((pid, created))
        return len(checks) < 4

    problems, killed, clock = _settle({key: (10, "conhost.exe", "S")}, alive)
    assert problems == [] and killed == []
    assert clock.now < 5.0
    assert set(checks) == {key}, "the probe must get the creation time with the pid"


def test_conhost_that_outlives_the_grace_is_reported_and_killed():
    key = (4242, 777)
    problems, killed, clock = _settle({key: (10, "conhost.exe", "S")}, lambda pid, created: True)
    assert killed == [key]
    assert len(problems) == 1
    assert "process 4242 (conhost.exe, parent 10)" in problems[0]
    assert "started outside the job while the command ran" in problems[0]
    assert "outlived the 5s grace wait" in problems[0]
    assert problems[0].endswith("and was killed")
    assert clock.now >= 5.0


def test_a_suspect_that_does_not_qualify_is_killed_at_once_without_waiting():
    key = (4242, 777)
    problems, killed, clock = _settle(
        {key: (10, "conhost.exe", "S")}, lambda pid, created: True,
        qualifies=lambda key, info: False)
    assert killed == [key] and clock.sleeps == 0
    assert problems == [
        "process 4242 (conhost.exe, parent 10) started outside the job while the command "
        "ran and was killed"]


def test_only_the_qualifying_suspect_gets_the_grace():
    console, other = (1, 1), (2, 2)
    suspects = {console: (10, "conhost.exe", "S"), other: (10, "calc.exe", "S")}
    problems, killed, _clock = _settle(
        suspects, lambda pid, created: False, qualifies=lambda key, info: key == console)
    assert killed == [other]
    assert len(problems) == 1 and "calc.exe" in problems[0]


class _FakeProc:
    pid = 10
    returncode = 0

    def wait(self, timeout=None):
        return 0


class _FakeContainer:
    proc = _FakeProc()

    def kill(self) -> None:
        pass

    def escape_messages(self) -> list[str]:
        return []


class _FakeWatch:
    def __init__(self, suspects, alive) -> None:
        self.suspects, self.alive, self.killed = suspects, alive, []

    def bind(self, container) -> None:
        pass

    def abandon(self) -> None:
        pass

    def finish(self, container):
        clock = _Clock()
        return procguard._settle_suspects(
            self.suspects, lambda key, info: True, self.alive,
            lambda pid, created: self.killed.append(pid), clock, clock.sleep, 5.0), []


def _run_with_fake_watch(monkeypatch, tmp_path, watch):
    monkeypatch.setattr(procguard, "_start_watch", lambda paths: watch)
    monkeypatch.setattr(procguard, "_start", lambda *args: _FakeContainer())
    return procguard._run_contained([sys.executable, "-c", "pass"], tmp_path, {}, 5)


def test_run_records_nothing_for_a_console_host_that_exits_in_time(monkeypatch, tmp_path, escapes):
    watch = _FakeWatch({(4242, 777): (10, "conhost.exe", "S")}, lambda pid, created: False)
    done = _run_with_fake_watch(monkeypatch, tmp_path, watch)
    assert done is not None and done.returncode == 0
    assert escapes() == [] and watch.killed == []


def test_run_records_and_raises_for_a_console_host_that_outlives_the_grace(
    monkeypatch, tmp_path, escapes
):
    watch = _FakeWatch({(4242, 777): (10, "conhost.exe", "S")}, lambda pid, created: True)
    with pytest.raises(ContainError, match="outlived the 5s grace wait"):
        _run_with_fake_watch(monkeypatch, tmp_path, watch)
    assert watch.killed == [4242]
    recorded = escapes()
    assert len(recorded) == 1 and recorded[0].startswith("a process escaped the container: ")


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only: console host")
def test_a_console_program_started_by_a_run_process_is_not_an_escape(tmp_path, escapes):
    command = tmp_path / "console_child.py"
    command.write_text(
        "import subprocess, sys\n"
        "# No creationflags: Windows gives this console program its own console host.\n"
        "sys.exit(subprocess.run(['cmd', '/c', 'exit 0'], stdin=subprocess.DEVNULL,\n"
        "                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode)\n",
        encoding="utf-8",
    )
    for attempt in range(20):
        try:
            done = run_contained([sys.executable, str(command)], tmp_path, _env(), 60)
        except ContainError as exc:
            # Other software on the machine may start a process through a launcher during a
            # run ("cannot be attributed"); that is not what this test is about.
            if "escaped the container" in str(exc) or "conhost" in str(exc):
                pytest.fail(f"run {attempt}: {exc}")
            continue
        assert done is not None and done.returncode == 0, f"run {attempt}"
    assert escapes() == []


# ------------------------------------------------ pid reuse: child and parent creation times


class _World:
    """Made-up creation times: ``times`` maps pid to the creation time of the process that
    owns the pid now. Replaces every process-handle call the watch makes."""

    def __init__(self, monkeypatch, times):
        self.times = times
        self.closed = []
        outer = self

        class _K32:
            @staticmethod
            def OpenProcess(_access, _inherit, pid):  # noqa: N802
                return pid if pid in outer.times else 0

            @staticmethod
            def CloseHandle(handle):  # noqa: N802
                outer.closed.append(handle)

        monkeypatch.setattr(procguard, "_k32", _K32, raising=False)
        monkeypatch.setattr(procguard, "_creation_time", lambda handle: self.times.get(int(handle)), raising=False)
        monkeypatch.setattr(procguard, "_pid_created", lambda pid: self.times.get(pid), raising=False)
        monkeypatch.setattr(procguard.live_list, "record_process", lambda *a, **k: None)


@windows_only
def test_a_reused_child_pid_does_not_inherit_the_earlier_childs_parent_record(monkeypatch):
    # Run process 10 (created 100) starts short-lived child 60, which exits. Run process 20
    # (created 120) then starts an escape that reuses pid 60 (created 200).
    watch = _fake_watch(monkeypatch, {(60, 200): (20, "sleep.exe", "S-1")}, {})
    world = _World(monkeypatch, {10: 100, 20: 120, 60: 110})
    watch.tree = {10: frozenset({100}), 20: frozenset({120})}
    watch._note({10: (1, "a.exe"), 20: (1, "a.exe"), 60: (10, "sleep.exe")})
    world.times[60] = 200  # the first child is gone; the pid is taken again
    suspects, unknown = watch._suspects()
    assert [key[0] for key in suspects] == [60] and unknown == {}
    watch._stop.set()


@windows_only
def test_a_child_pid_already_seen_under_a_reused_parent_is_not_an_escape(monkeypatch):
    # Pid 60 was seen before the parent pid 50 changed hands; the new owner of 50 (created
    # 20, not the run's) starts a new process on the same pid 60. Not the run's.
    watch = _fake_watch(monkeypatch, {(60, 40): (50, "sleep.exe", "S-1")}, {})
    world = _World(monkeypatch, {50: 10, 60: 12})
    watch.tree = {50: frozenset({10})}
    watch._note({50: (1, "a.exe"), 60: (50, "sleep.exe")})
    world.times.update({50: 20, 60: 40})
    suspects, unknown = watch._suspects()
    assert suspects == {} and unknown == {}
    watch._stop.set()


@windows_only
@pytest.mark.parametrize("owner_alive", [False, True])
def test_a_parent_pid_taken_after_the_childs_birth_does_not_clear_an_escape(monkeypatch, owner_alive):
    # Run parent 50 (created 10) starts escape 60 (created 12) and exits. An unrelated
    # process takes pid 50 at 15, before the poll first sees pid 60.
    after = {(60, 12): (50, "sleep.exe", "S-1")}
    if owner_alive:
        after[(50, 15)] = (4, "other.exe", "S-1")
    watch = _fake_watch(monkeypatch, after, {})
    _World(monkeypatch, {50: 15, 60: 12})
    watch.tree = {50: frozenset({10})}
    suspects, _ = watch._suspects()
    assert [key[0] for key in suspects] == [60]
    watch._stop.set()


@windows_only
def test_a_parent_pid_taken_before_the_childs_birth_still_clears_it(monkeypatch):
    after = {(60, 30): (50, "sleep.exe", "S-1"), (50, 20): (4, "other.exe", "S-1")}
    watch = _fake_watch(monkeypatch, after, {})
    _World(monkeypatch, {50: 20, 60: 30})
    watch.tree = {50: frozenset({10})}
    suspects, unknown = watch._suspects()
    assert suspects == {} and unknown == {}
    watch._stop.set()


@windows_only
@pytest.mark.parametrize("times", [
    {50: 20},            # the child's creation time cannot be read
    {60: 30},            # the parent's creation time cannot be read
    {},                  # neither can be read
])
def test_an_unreadable_creation_time_attributes_the_process(monkeypatch, times):
    watch = _fake_watch(monkeypatch, {(60, 30): (50, "sleep.exe", "S-1")}, {})
    _World(monkeypatch, times)
    watch.tree = {50: frozenset({10})}
    suspects, _ = watch._suspects()
    assert [key[0] for key in suspects] == [60]
    watch._stop.set()


@windows_only
def test_a_present_parent_with_an_unreadable_time_is_attributed(monkeypatch):
    # The parent pid is in the tree with creation time 0 (never read): attribute.
    watch = _fake_watch(monkeypatch, {(60, 30): (50, "sleep.exe", "S-1"), (50, 20): (4, "o.exe", "S-1")}, {})
    _World(monkeypatch, {50: 20, 60: 30})
    watch.tree = {50: frozenset({0})}
    suspects, _ = watch._suspects()
    assert [key[0] for key in suspects] == [60]
    watch._stop.set()


@windows_only
def test_pid_created_returns_the_time_or_none_and_closes_the_handle(monkeypatch):
    real = procguard._pid_created
    world = _World(monkeypatch, {7: 99})
    monkeypatch.setattr(procguard, "_pid_created", real)
    assert procguard._pid_created(7) == 99 and world.closed == [7]
    assert procguard._pid_created(8) is None and world.closed == [7]  # cannot be opened

@windows_only
def test_grow_tree_adds_descendants_and_skips_reused_and_old_processes(monkeypatch):
    watch = _fake_watch(monkeypatch, {}, {})
    _World(monkeypatch, {50: 10, 60: 30, 70: 31, 61: 35, 80: 40, 90: 41})
    watch.tree = {50: frozenset({10})}
    watch.before = {(90, 41)}
    # 61: its recorded parent was another process (created 5, older than the child)
    watch.parents = {(61, 35): {(50, 5)}}
    procs = {
        60: (50, "a.exe"), 70: (60, "a.exe"), 61: (50, "a.exe"),
        80: (999, "a.exe"), 90: (50, "a.exe"), 95: (50, "gone.exe"),
    }
    with watch._lock:
        watch._grow_tree(procs)
    assert watch.tree == {50: frozenset({10}), 60: frozenset({30}), 70: frozenset({31})}
    assert watch.unrecorded == [] or watch.unrecorded == [(60, 30), (70, 31)]
    watch._stop.set()


@windows_only
def test_job_records_both_owners_of_a_pid(monkeypatch):
    child = (60, 250)
    watch = _fake_watch(monkeypatch, {child: (50, "worker.exe", "S-1")}, {})
    world = _World(monkeypatch, {50: 100})
    recorded = []
    monkeypatch.setattr(procguard.live_list, "record_process",
                        lambda pid, created, retry: recorded.append((pid, created)))
    watch.container = type("Container", (), {"job": 1})()
    monkeypatch.setattr(procguard, "_job_pids", lambda job: [50])
    watch._note({50: (1, "first.exe")})
    world.times.update({50: 200, 60: 250})
    watch._note({60: (50, "worker.exe"), 50: (1, "second.exe")})
    suspects, unknown = watch._suspects()
    assert set(suspects) == {child} and not unknown
    assert sorted(recorded) == [(50, 100), (50, 200), child]


@windows_only
@pytest.mark.parametrize("parents_live", [True, False])
def test_launcher_chain_through_a_reused_pid(monkeypatch, parents_live):
    child = (60, 250)
    after = {child: (50, "worker.exe", "S-1")}
    if parents_live:
        after.update({(40, 150): (_SCHEDULE_PID, "start.exe", "S-1"),
                      (50, 200): (40, "middle.exe", "S-1")})
    watch = _fake_watch(monkeypatch, after, {})
    world = _World(monkeypatch, {50: 100})
    watch.container = type("Container", (), {"job": 1})()
    monkeypatch.setattr(procguard, "_job_pids", lambda job: [50])
    watch._note({50: (1, "first.exe")})
    watch.container = None
    world.times.update({40: 150, 50: 200, 60: 250})
    watch._note({40: (_SCHEDULE_PID, "start.exe"), 50: (40, "middle.exe"),
                 60: (50, "worker.exe")})
    watch.needles = ("scratch",)
    named = 40 if parents_live else 60
    monkeypatch.setattr(procguard, "_command_line", lambda pid: "scratch" if pid == named else "")
    if not parents_live:
        del world.times[40], world.times[50]
    suspects, _ = watch._suspects()
    assert child in suspects


@windows_only
@pytest.mark.parametrize("named", [True, False])
def test_launcher_child_reusing_job_pid_is_classified(monkeypatch, named):
    key = (50, 200)
    watch = _fake_watch(monkeypatch, {key: (_SCHEDULE_PID, "worker.exe", "S-1")}, {})
    world = _World(monkeypatch, {50: 100})
    watch.container = type("Container", (), {"job": 1})()
    monkeypatch.setattr(procguard, "_job_pids", lambda job: [50])
    watch._note({50: (1, "first.exe")})
    watch.container = None
    world.times[50] = 200
    watch.needles = ("scratch",)
    monkeypatch.setattr(procguard, "_command_line", lambda pid: "scratch" if named else "")
    suspects, unknown = watch._suspects()
    assert (set(suspects), set(unknown)) == (({key}, set()) if named else (set(), {key}))


@windows_only
@pytest.mark.parametrize("named", [False, True])
def test_launcher_worker_survives_parent_pid_reuse_by_job(monkeypatch, named):
    child = (60, 250)
    replacement = (50, 300)
    after = {child: (50, "worker.exe", "S-1"), replacement: (10, "job.exe", "S-1")}
    watch = _fake_watch(monkeypatch, after, {})
    world = _World(monkeypatch, {900: 1, 10: 100, 50: 200, 60: 250})
    watch.tree = {10: frozenset({100})}
    watch._note({50: (900, "middle.exe"), 60: (50, "worker.exe")})
    world.times[50] = 300
    watch.container = type("Container", (), {"job": 1})()
    monkeypatch.setattr(procguard, "_job_pids", lambda job: [50])
    watch.needles = ("scratch",)
    monkeypatch.setattr(procguard, "_command_line", lambda pid: "scratch" if named else "")
    suspects, unknown = watch._suspects()
    assert set(suspects) == ({replacement, child} if named else {replacement})
    assert set(unknown) == (set() if named else {child})


@windows_only
def test_child_first_seen_after_second_run_owner_is_attributed(monkeypatch):
    child = (60, 12)
    watch = _fake_watch(monkeypatch, {child: (50, "worker.exe", "S-1"),
                                      (50, 15): (1, "job.exe", "S-1")}, {})
    world = _World(monkeypatch, {50: 3})
    watch.container = type("Container", (), {"job": 1})()
    monkeypatch.setattr(procguard, "_job_pids", lambda job: [50])
    watch._note({50: (1, "job.exe")})
    watch.container = None
    world.times[50] = 5
    watch._note({50: (1, "stranger.exe")})
    world.times.update({50: 15, 60: 12})
    watch.container = type("Container", (), {"job": 1})()
    suspects, unknown = watch._suspects()
    assert child in suspects and not unknown


@windows_only
def test_job_parent_younger_than_strangers_child(monkeypatch):
    key = (60, 12)
    watch = _fake_watch(monkeypatch, {key: (50, "worker.exe", "S-1"),
                                      (50, 15): (1, "job.exe", "S-1")}, {})
    world = _World(monkeypatch, {50: 5, 60: 12})
    watch._note({50: (1, "other.exe"), 60: (50, "worker.exe")})
    world.times[50] = 15
    watch.container = type("Container", (), {"job": 1})()
    monkeypatch.setattr(procguard, "_job_pids", lambda job: [50])
    recorded = []
    monkeypatch.setattr(procguard.live_list, "record_process",
                        lambda pid, created, retry: recorded.append((pid, created)))
    suspects, unknown = watch._suspects()
    assert key not in suspects and key not in unknown
    assert recorded == [(50, 15)]
