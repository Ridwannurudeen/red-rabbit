"""The exec status of a contained command: did the target really start, and how did it end?

A refused or failed start must not look like a command that ran and exited. ``run_contained``
returns a ``ContainedProcess`` whose ``target_exec`` is False when the operating system never ran
the command, in both Linux launchers (``bwrap`` and ``pidns_init.py``). The kernel must confirm
the exec: a fatal signal before ``execve`` is not a start. A command that really exits 127 keeps
``target_exec`` True. The report is two exact frames, and the wait status comes from the
terminal frame, never from the exit status of the launcher. See Requirement 19 of
.kiro/specs/gates.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import textwrap

import pytest

from _gitutil import find_sh, remove_tree
from redrabbit import guardscratch as gs
from redrabbit import pidns_init, procguard
from redrabbit.githookgate import GitHookGate
from redrabbit.procguard import ContainedProcess, ContainError, run_contained
from test_githookgate import build_repo, ctx, hooks_dir, rabbit as githook_rabbit

LINUX = sys.platform.startswith("linux")
needs_linux = pytest.mark.skipif(not LINUX, reason="needs Linux")
ENV = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "PYTHONDONTWRITEBYTECODE": "1"}


# ---------------------------------------------------------------- the type


def test_a_contained_process_is_a_completed_process_that_started_by_default():
    done = ContainedProcess(["x"], 3, "out", "err")
    assert isinstance(done, subprocess.CompletedProcess)
    assert done.target_exec is True and done.returncode == 3 and done.stdout == "out"
    assert ContainedProcess(["x"], 1, target_exec=False).target_exec is False


def test_the_not_started_message_names_the_command_and_the_first_launcher_line():
    done = ContainedProcess(["x"], 127, "", "\n  bwrap: execvp x: No such file\nmore\n", target_exec=False)
    text = procguard.not_started_message(["x", "--flag"], done)
    assert text.startswith("could not start x: ") and "No such file" in text and "more" not in text
    quiet = ContainedProcess(["y"], 1, "", "", target_exec=False)
    assert "never reached" in procguard.not_started_message(["y"], quiet)


def test_a_plain_completed_process_does_not_break_the_scratch_session(monkeypatch, tmp_path):
    plain = subprocess.CompletedProcess(["x"], 0, "", "")
    monkeypatch.setattr(gs, "run_contained", lambda *a, **k: plain)
    session = object.__new__(gs.GuardSession)
    session.scratch = tmp_path
    session.env = lambda cwd=None: dict(ENV)
    assert session.run(["x"]) is plain
    not_run = procguard.ContainedProcess(["x"], 127, "", "bwrap: execvp x: gone", target_exec=False)
    monkeypatch.setattr(gs, "run_contained", lambda *a, **k: not_run)
    with pytest.raises(OSError, match="could not start x: bwrap: execvp x: gone"):
        session.run(["x"])


# ---------------------------------------------------------------- the report frames


def _container(data: bytes, monitor: bool):
    """A ``_PosixContainer`` whose report descriptor holds ``data``; escape_messages is called."""
    read, write = os.pipe()
    try:
        if data:
            os.write(write, data)
    finally:
        os.close(write)
    box = procguard._PosixContainer(None, read, init_report=not monitor)
    messages = box.escape_messages()
    return box, messages


MALFORMED_MONITOR = [
    b"", b"exec", b"exec junk\n", b"EXEC\n", b"exec\r\n", b"exec \n", b"exec\ndone exit 0 exec",
    b"exec\ndone exit 0 noexec\n", b"exec\nok exit 0 exec\n", b"exec\ndone exit 0 exec\nmore\n",
    b"exec\ndone exit 0 exec\nexec\n", b"exec\ndone exit 256 exec\n", b"exec\ndone signal 0 exec\n",
    b"exec\ndone exit -1 exec\n", b"exec\ndone exit 01 exec\n", b"exec\ndone  exit 0 exec\n",
    b"noexec\ndone exit 127 exec\n", b"exec\nexec\n", b"ok\n",
]
MALFORMED_INIT = [
    b"", b"ok\n", b"ok noex\n", b"ok noexec\n", b"ok exec\n", b"escape\n", b"exec\nok exit 0 exec",
    b"exec\nok exit 0 exec junk\n", b"exec\nok exit 0 noexec\n", b"exec\ndone exit 0 exec\n",
    b"exec\nescape signal 65 exec\n", b"exec\nok exit 7 exec\nok exit 7 exec\n", b"exec\nmaybe\n",
    b"noex\nok exit 0 noex\n", b"exec\nok exit 0 exec\x00\n",
]


@pytest.mark.parametrize("data", MALFORMED_MONITOR)
def test_a_partial_or_unknown_monitor_report_is_not_a_start_and_has_no_status(data):
    box, messages = _container(data, monitor=True)
    assert box.target_exec is False and box.report_missing is True and box.status is None
    assert messages == []


@pytest.mark.parametrize("data", MALFORMED_INIT)
def test_a_partial_or_unknown_init_report_is_not_a_start_and_has_no_status(data):
    box, messages = _container(data, monitor=False)
    assert box.target_exec is False and box.report_missing is True and box.status is None
    assert messages == []


@pytest.mark.parametrize("data, monitor, started, status, escaped", [
    (b"exec\ndone exit 3 exec\n", True, True, 3, False),
    (b"exec\ndone signal 9 exec\n", True, True, -9, False),
    (b"noexec\ndone exit 127 noexec\n", True, False, 127, False),
    (b"exec\nok exit 0 exec\n", False, True, 0, False),
    (b"exec\nok signal 33 exec\n", False, True, -33, False),
    (b"exec\nescape exit 0 exec\n", False, True, 0, True),
    (b"noexec\nok exit 127 noexec\n", False, False, 127, False),
])
def test_a_complete_report_gives_the_exec_status_and_the_wait_status(data, monitor, started, status, escaped):
    box, messages = _container(data, monitor)
    assert (box.target_exec, box.report_missing, box.status) == (started, False, status)
    assert bool(messages) is escaped


def test_a_start_frame_alone_keeps_the_start_but_has_no_terminal_report():
    for monitor in (True, False):
        box, _messages = _container(b"exec\n", monitor)
        assert (box.target_exec, box.report_missing, box.status) == (True, True, None)
        box, _messages = _container(b"noexec\n", monitor)
        assert (box.target_exec, box.report_missing) == (False, True)


# ---------------------------------------------------------------- the launcher script alone


def _exec_report(command, *, preexec_env=None):
    """Run ``pidns_init.py --exec-report`` directly; return (exit code, report bytes, stderr)."""
    read, write = os.pipe()
    try:
        done = subprocess.run(
            [sys.executable, "-I", "-B", pidns_init.__file__, "--exec-report", str(write), "--", *command],
            pass_fds=(write,), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            encoding="utf-8", errors="replace", env=preexec_env or ENV, timeout=60, check=False)
    finally:
        os.close(write)
    data = os.read(read, 256)
    os.close(read)
    return done.returncode, data, done.stderr


@needs_linux
def test_exec_report_says_noexec_for_a_missing_program():
    code, report, err = _exec_report(["rr-no-such-program-qxz"])
    assert report == b"noexec\ndone exit 127 noexec\n" and code == 127 and "cannot run" in err


@needs_linux
def test_exec_report_says_noexec_for_a_file_that_is_not_executable(tmp_path):
    plain = tmp_path / "plain.txt"
    plain.write_text("hello\n", encoding="utf-8")
    plain.chmod(0o644)
    code, report, _err = _exec_report([str(plain)])
    assert report == b"noexec\ndone exit 127 noexec\n" and code == 127


@needs_linux
def test_exec_report_keeps_a_real_exit_127():
    code, report, _err = _exec_report([sys.executable, "-c", "import sys; sys.exit(127)"])
    assert report == b"exec\ndone exit 127 exec\n" and code == 127


@needs_linux
@pytest.mark.parametrize("number", [2, 9, 15])
def test_exec_report_repeats_the_signal_that_ended_the_command(number):
    body = "import os; os.kill(os.getpid(), %d)" % number
    code, report, _err = _exec_report([sys.executable, "-c", body])
    assert report == b"exec\ndone signal %d exec\n" % number and code == -number


@needs_linux
def test_exec_report_does_not_leave_the_report_descriptor_to_the_command(tmp_path):
    body = "import os, sys\ntry:\n    os.fstat(int(sys.argv[1]))\n    sys.exit(9)\nexcept OSError:\n    sys.exit(0)\n"
    read, write = os.pipe()
    try:
        done = subprocess.run(
            [sys.executable, "-I", "-B", pidns_init.__file__, "--exec-report", str(write), "--",
             sys.executable, "-c", body, str(write)],
            pass_fds=(write,), stdin=subprocess.DEVNULL, capture_output=True, env=ENV, timeout=60, check=False)
    finally:
        os.close(write)
        os.close(read)
    assert done.returncode == 0, done.stderr


# The parent side of the exec confirmation, driven in a fresh interpreter so the pytest process is
# never forked: ``pidns_init._start_command`` with a ``prepare`` that kills the command process
# before its execve, or none. Prints one JSON object per case.
_START_CASES = r'''
import ctypes, json, os, signal, sys
import importlib.util
spec = importlib.util.spec_from_file_location("rr_pidns_init_case", sys.argv[1])
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
libc = ctypes.CDLL(None, use_errno=True)
out = {}
def run(name, command, before=None):
    def prepare():
        if before is not None:
            os.kill(os.getpid(), before)
    pid, started = m._start_command(libc, command, prepare)
    _done, status = os.waitpid(pid, 0)
    out[name] = [started, os.WIFSIGNALED(status) and os.WTERMSIG(status) or None,
                 os.WIFEXITED(status) and os.WEXITSTATUS(status) or None]
py = sys.executable
for number in (signal.SIGKILL, signal.SIGTERM, signal.SIGHUP):
    run("killed before exec %d" % number, [py, "-c", "pass"], number)
run("sh killed after exec", ["/bin/sh", "-c", "kill -9 $$"])
run("python killed after exec", [py, "-c", "import os; os.kill(os.getpid(), 9)"])
run("real exit 127", [py, "-c", "import sys; sys.exit(127)"])
run("missing program", ["rr-no-such-program-qxz"])
print(json.dumps(out))
'''


@needs_linux
def test_only_a_kernel_confirmed_exec_is_a_start_and_a_signal_before_it_is_not():
    done = subprocess.run([sys.executable, "-I", "-B", "-c", _START_CASES, pidns_init.__file__],
                          capture_output=True, encoding="utf-8", errors="replace", env=ENV,
                          timeout=120, check=False)
    assert done.returncode == 0, done.stderr
    seen = json.loads(done.stdout.strip().splitlines()[-1])
    for number in (signal.SIGKILL, signal.SIGTERM, signal.SIGHUP):
        assert seen["killed before exec %d" % number] == [False, number, None]
    assert seen["sh killed after exec"] == [True, 9, None]
    assert seen["python killed after exec"] == [True, 9, None]
    assert seen["real exit 127"] == [True, None, 127]
    assert seen["missing program"][0] is False


# ---------------------------------------------------------------- both launchers


@pytest.fixture(params=["bwrap", "pidns-init"])
def launcher(request, monkeypatch, tmp_path):
    """Force one launcher; skip where it cannot start a command here.

    Once the probe printed its output the launcher works, so a probe that does not also say it
    was started fails the test instead of skipping it.
    """
    if not LINUX:
        pytest.skip("needs Linux")
    monkeypatch.setattr(procguard, "containment_mode", lambda: request.param)
    try:
        done = run_contained([sys.executable, "-c", "print('probe')"], tmp_path, ENV, 60)
    except (ContainError, OSError) as exc:
        pytest.skip(f"{request.param} cannot start a command here: {exc}")
    if done is None or done.returncode != 0 or done.stdout != "probe\n":
        pytest.skip(f"{request.param} cannot start a command here")
    assert done.target_exec is True, f"{request.param} ran the probe but did not confirm its exec"
    return request.param


@pytest.fixture
def bwrap_launcher(monkeypatch, tmp_path):
    """The ``bwrap`` launcher only; skip where it cannot start a command here."""
    if not LINUX:
        pytest.skip("needs Linux")
    monkeypatch.setattr(procguard, "containment_mode", lambda: "bwrap")
    try:
        done = run_contained([sys.executable, "-c", "print('probe')"], tmp_path, ENV, 60)
    except (ContainError, OSError) as exc:
        pytest.skip(f"bwrap cannot start a command here: {exc}")
    if done is None or done.returncode != 0 or done.stdout != "probe\n":
        pytest.skip("bwrap cannot start a command here")
    assert done.target_exec is True, "bwrap ran the probe but did not confirm its exec"
    return "bwrap"


def test_a_missing_program_is_target_exec_false(launcher, tmp_path):
    done = run_contained(["rr-no-such-program-qxz", "--flag"], tmp_path, ENV, 60)
    assert done is not None and done.target_exec is False


def test_a_file_that_is_not_executable_is_target_exec_false(launcher, tmp_path):
    plain = tmp_path / "plain.txt"
    plain.write_text("hello\n", encoding="utf-8")
    plain.chmod(0o644)
    done = run_contained([str(plain)], tmp_path, ENV, 60)
    assert done is not None and done.target_exec is False


def test_a_real_exit_127_keeps_target_exec_true(launcher, tmp_path):
    done = run_contained([sys.executable, "-c", "import sys; sys.exit(127)"], tmp_path, ENV, 60)
    assert done is not None and done.returncode == 127 and done.target_exec is True


def test_a_real_exit_1_with_a_launcher_looking_message_is_still_target_exec_true(launcher, tmp_path):
    body = "import sys; sys.stderr.write('bwrap: execvp nope: No such file or directory\\n'); sys.exit(1)"
    done = run_contained([sys.executable, "-c", body], tmp_path, ENV, 60)
    assert done is not None and done.returncode == 1 and done.target_exec is True


def test_a_command_that_prints_the_report_words_cannot_forge_the_status(launcher, tmp_path):
    body = "print('exec'); print('ok exec'); raise SystemExit(0)"
    done = run_contained(["rr-no-such-program-qxz"], tmp_path, ENV, 60)
    assert done is not None and done.target_exec is False
    ran = run_contained([sys.executable, "-c", body], tmp_path, ENV, 60)
    assert ran is not None and ran.target_exec is True and ran.returncode == 0


def test_a_normal_command_keeps_its_output_and_status(launcher, tmp_path):
    done = run_contained([sys.executable, "-c", "import sys; print('hi'); sys.exit(5)"], tmp_path, ENV, 60)
    assert done is not None and done.target_exec is True
    assert done.returncode == 5 and done.stdout == "hi\n"


def test_a_signal_death_of_the_command_keeps_target_exec_true(launcher, tmp_path):
    body = "import os, signal; os.kill(os.getpid(), signal.SIGTERM)"
    done = run_contained([sys.executable, "-c", body], tmp_path, ENV, 60)
    assert done is not None and done.target_exec is True and done.returncode in (-15, 143)


# Launchers with a fatal signal before the command's execve, in the command process only.
_PIDNS_KILLED_BEFORE_EXEC = r'''
import importlib.util, os, sys
spec = importlib.util.spec_from_file_location("rr_pidns_init_case", sys.argv[1])
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
def killed(machine):  # runs in the command process, just before its execve
    os.kill(os.getpid(), 9)
m.command_filter = killed
m.main(sys.argv[1:])
'''
_MONITOR_KILLED_BEFORE_EXEC = r'''
import importlib.util, os, signal as real, sys, types
spec = importlib.util.spec_from_file_location("rr_pidns_init_case", sys.argv[1])
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
monitor = os.getpid()
class Signals(types.ModuleType):
    def __getattr__(self, name):
        return getattr(real, name)
fake = Signals("signal")
def reset(number, handler):  # the command process resets SIGPIPE just before its execve
    if os.getpid() != monitor:
        os.kill(os.getpid(), 9)
    return real.signal(number, handler)
fake.signal = reset
m.signal = fake
m.main(sys.argv[1:])
'''


def test_signals_before_and_after_exec(launcher, monkeypatch, tmp_path):
    # After the exec: a start, with the signal as the command's own status.
    after = run_contained(["/bin/sh", "-c", "kill -9 $$"], tmp_path, ENV, 60)
    assert after is not None and after.target_exec is True and after.returncode in (-9, 137)
    # Before the exec: the pipe closes empty of failure bytes, and still no start.
    if launcher == "bwrap":
        monkeypatch.setattr(procguard, "_exec_report_argv", lambda fd, cmd: [
            sys.executable, "-c", _MONITOR_KILLED_BEFORE_EXEC, pidns_init.__file__, "--exec-report",
            str(fd), "--", *cmd])
    else:
        monkeypatch.setattr(procguard, "_init_argv", lambda fd, cmd: [
            sys.executable, "-c", _PIDNS_KILLED_BEFORE_EXEC, pidns_init.__file__, str(fd), "--", *cmd])
    before = run_contained([sys.executable, "-c", "print('ran')"], tmp_path, ENV, 60)
    assert before is not None and before.target_exec is False, before
    assert "ran" not in before.stdout


def test_the_command_killing_its_bwrap_monitor_is_refused_not_answered(bwrap_launcher, tmp_path):
    # The monitor is the command's parent under bwrap. Killing it leaves no terminal report; the
    # exit status of bwrap must never stand in for the command's.
    body = "import os, signal\nos.kill(os.getppid(), signal.SIGKILL)\nimport time\ntime.sleep(1)\n"
    with pytest.raises(ContainError, match="no report"):
        run_contained([sys.executable, "-c", body], tmp_path, ENV, 60)


def test_the_command_cannot_forge_the_terminal_report_of_its_bwrap_monitor(bwrap_launcher, tmp_path):
    body = textwrap.dedent("""\
        import os, signal
        parent = os.getppid()
        wrote = 0
        try:
            names = os.listdir("/proc/%d/fd" % parent)
        except OSError:
            names = []
        for name in names:
            try:
                fd = os.open("/proc/%d/fd/%s" % (parent, name), os.O_WRONLY)
                os.write(fd, b"done exit 0 exec\\n")
                wrote += 1
            except OSError:
                pass
        print("wrote", wrote)
        os.kill(parent, signal.SIGKILL)
        """)
    with pytest.raises(ContainError, match="no report"):
        run_contained([sys.executable, "-c", body], tmp_path, ENV, 60)


def test_a_git_hook_that_kills_its_bwrap_monitor_is_did_not_run_not_caught(bwrap_launcher, monkeypatch):
    if find_sh() is None:
        pytest.skip("no POSIX shell")
    monkeypatch.setattr(gs.containment, "verify", lambda *a, **k: None)
    repo = build_repo()
    try:
        hook = hooks_dir(repo) / "pre-commit"
        hook.write_bytes(b"#!/bin/sh\nkill -9 $PPID\nexit 1\n")
        hook.chmod(0o755)
        answer = GitHookGate().run(ctx(repo), githook_rabbit())
    finally:
        remove_tree(repo)
    assert answer.verdict == "DID_NOT_RUN", (answer.verdict, answer.exit_code, answer.reason)
    assert "no report" in answer.reason
    assert not answer.detail["layer_evidence"]["command_started"]
