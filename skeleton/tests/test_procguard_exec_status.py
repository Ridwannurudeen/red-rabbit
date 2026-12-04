"""The exec status of a contained command: did the target really start?

A refused or failed start must not look like a command that ran and exited. ``run_contained``
returns a ``ContainedProcess`` whose ``target_exec`` is False when the operating system never ran
the command, in both Linux launchers (``bwrap`` and ``pidns_init.py``). A command that really exits
127 keeps ``target_exec`` True. See Requirement 40 of .kiro/specs/gates.
"""
from __future__ import annotations

import os
import subprocess
import sys

import pytest

from redrabbit import guardscratch as gs
from redrabbit import pidns_init, procguard
from redrabbit.procguard import ContainedProcess, ContainError, run_contained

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


# ---------------------------------------------------------------- the launcher script alone


def _exec_report(command, *, preexec_env=None):
    """Run ``pidns_init.py --exec-report`` directly; return (exit code, report text, stderr)."""
    read, write = os.pipe()
    try:
        done = subprocess.run(
            [sys.executable, "-I", "-B", pidns_init.__file__, "--exec-report", str(write), "--", *command],
            pass_fds=(write,), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            encoding="utf-8", errors="replace", env=preexec_env or ENV, timeout=60, check=False)
    finally:
        os.close(write)
    data = os.read(read, 256).decode("ascii", "replace")
    os.close(read)
    return done.returncode, data.strip(), done.stderr


@needs_linux
def test_exec_report_says_noexec_for_a_missing_program():
    code, report, err = _exec_report(["rr-no-such-program-qxz"])
    assert report == "noexec" and code == 127 and "cannot run" in err


@needs_linux
def test_exec_report_says_noexec_for_a_file_that_is_not_executable(tmp_path):
    plain = tmp_path / "plain.txt"
    plain.write_text("hello\n", encoding="utf-8")
    plain.chmod(0o644)
    code, report, _err = _exec_report([str(plain)])
    assert report == "noexec" and code == 127


@needs_linux
def test_exec_report_keeps_a_real_exit_127():
    code, report, _err = _exec_report([sys.executable, "-c", "import sys; sys.exit(127)"])
    assert report == "exec" and code == 127


@needs_linux
@pytest.mark.parametrize("number", [2, 9, 15])
def test_exec_report_repeats_the_signal_that_ended_the_command(number):
    body = "import os; os.kill(os.getpid(), %d)" % number
    code, report, _err = _exec_report([sys.executable, "-c", body])
    assert report == "exec" and code == -number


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


# ---------------------------------------------------------------- both launchers


@pytest.fixture(params=["bwrap", "pidns-init"])
def launcher(request, monkeypatch, tmp_path):
    """Force one launcher; skip where it cannot start a command here."""
    if not LINUX:
        pytest.skip("needs Linux")
    monkeypatch.setattr(procguard, "containment_mode", lambda: request.param)
    try:
        done = run_contained([sys.executable, "-c", "print('probe')"], tmp_path, ENV, 60)
    except (ContainError, OSError) as exc:
        pytest.skip(f"{request.param} cannot start a command here: {exc}")
    if done is None or done.returncode != 0 or done.stdout != "probe\n" or not done.target_exec:
        pytest.skip(f"{request.param} cannot start a command here")
    return request.param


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
