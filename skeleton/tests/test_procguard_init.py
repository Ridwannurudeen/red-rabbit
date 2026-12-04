"""The second PID-namespace mode of ``procguard`` (``pidns_init.py``).

Pure tests run anywhere: the choice of mode, the facts about the outer sandbox, the argv and the
command's seccomp program. The tests that start the script need Linux with user namespaces
and skip without them. The hostile cases (``CLONE_PARENT``, signals to the engine and the guest)
run inside the real ``isolate.py`` backend in
``apps/guarddrill/tests/test_containment_pidns.py``.
"""

from __future__ import annotations

import os
import platform
import signal
import struct
import subprocess
import sys
from pathlib import Path

import pytest

from redrabbit import pidns_init, procguard

LINUX = sys.platform.startswith("linux")
SCRIPT = Path(pidns_init.__file__)
EPERM, ENOSYS = pidns_init.RET_ERRNO | 1, pidns_init.RET_ERRNO | 38
ALLOW, KILL = pidns_init.RET_ALLOW, pidns_init.RET_KILL_PROCESS


@pytest.fixture(autouse=True)
def _fresh_probes():
    procguard._reset_pidns_probe()
    yield
    procguard._reset_pidns_probe()


GOOD = {
    "/proc/self/status": "Name:\tpython\nNoNewPrivs:\t1\nSeccomp:\t2\n",
    "/proc/net/dev": "Inter-|   Receive\n face |bytes\n    lo: 0 0 0\n",
}


def _fake(monkeypatch, files):
    def read(path):
        if path not in files:
            raise FileNotFoundError(path)
        return files[path]
    monkeypatch.setattr(procguard, "_read_proc", read)


def test_the_facts_of_an_outer_sandbox_hold(monkeypatch):
    _fake(monkeypatch, GOOD)
    assert procguard._outer_sandbox_problems() == []


@pytest.mark.parametrize("path,text,fragment", [
    ("/proc/self/status", "NoNewPrivs:\t0\nSeccomp:\t2\n", "NoNewPrivs"),
    ("/proc/self/status", "NoNewPrivs:\t1\nSeccomp:\t0\n", "seccomp"),
    ("/proc/self/status", "Name:\tpython\n", "NoNewPrivs"),
    ("/proc/net/dev", "h\nh\n    lo: 0\n  eth0: 0\n", "network interface"),
    ("/proc/net/dev", "h\nh\n", "network interface"),
])
def test_each_failing_fact_is_named(monkeypatch, path, text, fragment):
    _fake(monkeypatch, {**GOOD, path: text})
    problems = procguard._outer_sandbox_problems()
    assert problems and any(fragment in p for p in problems), problems


def test_an_unreadable_fact_is_a_problem(monkeypatch):
    _fake(monkeypatch, {"/proc/net/dev": GOOD["/proc/net/dev"]})
    assert any("unreadable" in p for p in procguard._outer_sandbox_problems())


def test_bwrap_is_preferred(monkeypatch):
    monkeypatch.setattr(procguard, "_pidns_available", lambda: True)
    monkeypatch.setattr(procguard, "_init_available", lambda: pytest.fail("not asked"))
    assert procguard.containment_mode() == "bwrap"


def test_the_init_script_is_second(monkeypatch):
    monkeypatch.setattr(procguard, "_pidns_available", lambda: False)
    monkeypatch.setattr(procguard, "_init_available", lambda: True)
    assert procguard.containment_mode() == "pidns-init"


def test_neither_mode_refuses(monkeypatch):
    monkeypatch.setattr(procguard, "_pidns_available", lambda: False)
    monkeypatch.setattr(procguard, "_init_available", lambda: False)
    assert procguard.containment_mode() is None


@pytest.mark.skipif(not LINUX, reason="POSIX start")
def test_a_refused_mode_is_did_not_run(monkeypatch, tmp_path):
    monkeypatch.setattr(procguard, "containment_mode", lambda: None)
    with pytest.raises(procguard.ContainError, match="pid namespace unavailable"):
        procguard.run_contained([sys.executable, "-c", ""], tmp_path, {"PATH": "/usr/bin:/bin"}, 10)


def test_no_mode_runs_the_command_in_the_engines_namespace():
    # The only starts are bwrap with --unshare-pid and the init script: the source has no third.
    text = Path(procguard.__file__).read_text(encoding="utf-8")
    assert "sandbox mode" not in text.lower()
    assert text.count("def _start_posix") == 1
    body = text[text.index("def _start_posix"):text.index("# ---------------------------------------------------------------- Linux watch")]
    assert "namespaced = _pidns_argv(cmd, cwd)" in body and "namespaced = _init_argv(" in body
    assert "namespaced = list(cmd)" not in body


def test_the_init_argv_names_the_report_descriptor_and_the_command():
    argv = procguard._init_argv(7, ["git", "status"])
    assert argv[:3] == [sys.executable, "-I", "-B"]
    assert argv[3:] == [str(SCRIPT), "7", "--", "git", "status"]


def test_the_probe_is_not_run_off_a_sandbox(monkeypatch):
    monkeypatch.setattr(procguard, "_outer_sandbox_problems", lambda: ["no seccomp filter"])
    monkeypatch.setattr(procguard.subprocess, "run", lambda *a, **k: pytest.fail("probe started"))
    assert procguard._init_available() is False


# ---------------------------------------------------------------- the command's filter

NR = {"x86_64": {"unshare": 272, "setns": 308, "mount": 165, "umount2": 166, "pivot_root": 155,
                 "chroot": 161, "clone": 56, "read": 0, "execve": 59},
      "aarch64": {"unshare": 97, "setns": 268, "mount": 40, "umount2": 39, "pivot_root": 41,
                  "chroot": 51, "clone": 220, "read": 63, "execve": 221}}
ARCH_VALUE = {"x86_64": 0xC000003E, "aarch64": 0xC00000B7}


def _run_filter(program: bytes, arch_value: int, nr: int, arg0: int = 0) -> int:
    ins = [struct.unpack("=HBBI", program[i:i + 8]) for i in range(0, len(program), 8)]
    data = {0: nr, 4: arch_value, 16: arg0 & 0xFFFFFFFF}
    acc, pc = 0, 0
    while True:
        code, jt, jf, k = ins[pc]
        pc += 1
        if code == 0x20:
            acc = data[k]
        elif code == 0x15:
            pc += jt if acc == k else jf
        elif code == 0x45:
            pc += jt if acc & k else jf
        elif code == 0x35:
            pc += jt if acc >= k else jf
        elif code == 0x06:
            return k
        else:
            raise AssertionError(hex(code))


@pytest.mark.parametrize("arch", ["x86_64", "aarch64"])
def test_the_commands_filter_denies_every_namespace_call(arch):
    program = pidns_init.command_filter(arch)
    assert len(program) // 8 < 4096
    for name in ("unshare", "setns", "mount", "umount2", "pivot_root", "chroot"):
        for arg in (0, 0x30000000, 0x10000000, 0x20000000, 0x00020000):
            assert _run_filter(program, ARCH_VALUE[arch], NR[arch][name], arg) == EPERM, (name, arg)
    assert _run_filter(program, ARCH_VALUE[arch], 435) == ENOSYS


@pytest.mark.parametrize("arch", ["x86_64", "aarch64"])
def test_the_commands_filter_denies_clone_with_any_namespace_flag(arch):
    program = pidns_init.command_filter(arch)
    for flag in (0x00020000, 0x02000000, 0x04000000, 0x08000000, 0x10000000, 0x20000000,
                 0x40000000, 0x30000000, 0x7E020000):
        assert _run_filter(program, ARCH_VALUE[arch], NR[arch]["clone"], flag | 17) == EPERM, flag
    for plain in (17, 0x8000 | 17, 0x00003D0F):  # fork, CLONE_PARENT (still in the namespace), thread
        assert _run_filter(program, ARCH_VALUE[arch], NR[arch]["clone"], plain) == ALLOW, plain


@pytest.mark.parametrize("arch", ["x86_64", "aarch64"])
def test_the_commands_filter_allows_ordinary_calls_and_kills_a_foreign_arch(arch):
    program = pidns_init.command_filter(arch)
    for name in ("read", "execve"):
        assert _run_filter(program, ARCH_VALUE[arch], NR[arch][name]) == ALLOW
    other = "aarch64" if arch == "x86_64" else "x86_64"
    assert _run_filter(program, ARCH_VALUE[other], 0) == KILL


def test_the_commands_filter_denies_x32_numbers():
    program = pidns_init.command_filter("x86_64")
    assert _run_filter(program, ARCH_VALUE["x86_64"], 0x40000000 | 0) == EPERM


def test_an_unknown_architecture_is_refused():
    with pytest.raises(ValueError):
        pidns_init.command_filter("riscv64")


def test_the_script_imports_only_the_standard_library():
    import ast
    tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
    names = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    names |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    assert names <= {"__future__", "ctypes", "errno", "os", "platform", "signal", "struct", "sys"}, names


# ---------------------------------------------------------------- the script, started for real

def _can_make_the_namespace() -> bool:
    if not LINUX or platform.machine() not in ("x86_64", "aarch64"):
        return False
    try:
        done = subprocess.run(
            [sys.executable, "-c",
             "import ctypes,os,sys\n"
             "pid=os.fork()\n"
             "if pid==0: os._exit(0 if ctypes.CDLL(None).unshare(0x30000000)==0 else 1)\n"
             "sys.exit(os.waitpid(pid,0)[1]>>8)\n"],
            stdin=subprocess.DEVNULL, capture_output=True, timeout=30, check=False)
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


def _start(code: str):
    read, write = os.pipe()
    try:
        done = subprocess.run(
            [sys.executable, "-I", "-B", str(SCRIPT), str(write), "--", sys.executable, "-c", code],
            pass_fds=(write,), stdin=subprocess.DEVNULL, capture_output=True,
            encoding="utf-8", errors="replace", timeout=60, check=False)
        os.close(write)
        report = os.read(read, 256).decode("ascii", "replace").strip()
    finally:
        os.close(read)
    return done, report


needs_userns = pytest.mark.skipif(not _can_make_the_namespace(),
                                  reason="needs Linux with user namespaces")


@needs_userns
def test_the_command_is_process_2_with_the_init_as_its_parent_and_no_capability():
    done, report = _start(
        "import os; print(os.getpid(), os.getppid());"
        "print([l for l in open('/proc/self/status') if l.startswith('CapEff')][0].split()[1])")
    assert done.returncode == 0, done
    assert done.stdout.split() == ["2", "1", "0000000000000000"], done
    assert report == "exec\nok exit 0 exec"


@needs_userns
def test_the_exit_status_and_the_signal_of_the_command_are_relayed():
    done, report = _start("import sys; sys.exit(7)")
    assert (done.returncode, report) == (7, "exec\nok exit 7 exec")
    done, report = _start("import os, signal; os.kill(os.getpid(), signal.SIGTERM)")
    assert (done.returncode, report) == (-signal.SIGTERM, "exec\nok signal 15 exec")


@needs_userns
def test_a_process_left_alive_when_the_command_ends_is_reported_and_killed():
    done, report = _start(
        "import os, time\n"
        "if os.fork() == 0:\n"
        "    time.sleep(30)\n"
        "    os._exit(0)\n")
    assert done.returncode == 0, done
    assert report == "exec\nescape exit 0 exec"


@needs_userns
def test_a_command_that_cannot_start_exits_127():
    read, write = os.pipe()
    try:
        done = subprocess.run(
            [sys.executable, "-I", "-B", str(SCRIPT), str(write), "--", "/nonexistent/rr-command"],
            pass_fds=(write,), stdin=subprocess.DEVNULL, capture_output=True,
            encoding="utf-8", errors="replace", timeout=60, check=False)
    finally:
        os.close(write)
        os.close(read)
    assert done.returncode == 127, done
