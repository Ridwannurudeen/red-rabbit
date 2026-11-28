"""The seccomp filter on a real kernel, inside real ``bwrap`` and the real shim (Linux only).

Tests start the plain backend or census launcher and a stdlib-only Hostile_Target. A host with
``bwrap`` and a kernel that refuses the filter FAILS these tests. A host that is not Linux skips them
(``landlock needs Linux``).
"""

from __future__ import annotations

import errno
import shutil
import sys
import textwrap
from pathlib import Path

import pytest

import _linuxiso_support as ls
from guarddrill.linuxiso import seccomp

pytestmark = pytest.mark.skipif(not ls.IS_LINUX, reason="landlock needs Linux")

PREAMBLE = """
import ctypes, json, os, sys, subprocess, threading
libc = ctypes.CDLL(None, use_errno=True)
libc.syscall.restype = ctypes.c_long
REPORT = {}

def sysc(number, *args):
    ctypes.set_errno(0)
    padded = list(args) + [0] * (6 - len(args))
    result = libc.syscall(ctypes.c_long(number), *[ctypes.c_long(a) for a in padded])
    return result, ctypes.get_errno()

def done():
    print(json.dumps(REPORT))
"""

# Invalid pointers, flags or descriptors ensure these probes have no host-side effect,
# including when an older filter does not deny them.
REVIEW_CALLS = {
    "syslog": (103, 116, (3, 1, 1)),
    "kexec_load": (246, 104, (0, 1, 1, 0)),
    "kexec_file_load": (320, 294, (-1, -1, 0, 1, 0)),
    "init_module": (175, 105, (1, 1, 1)),
    "finit_module": (313, 273, (-1, 1, -1)),
    "delete_module": (176, 106, (1, -1)),
    "acct": (163, 89, (1,)),
    "swapon": (167, 224, (1, -1)),
    "swapoff": (168, 225, (1,)),
    "reboot": (169, 142, (-1, -1, -1, 1)),
    "iopl": (172, None, (4,)),
    "ioperm": (173, None, (-1, 1, 1)),
    "quotactl": (179, 60, (-1, 1, -1, 1)),
    "lookup_dcookie": (212, 18, (0, 1, 1)),
    "name_to_handle_at": (303, 264, (-1, 1, 1, 1, -1)),
    "open_by_handle_at": (304, 265, (-1, 1, -1)),
    "fanotify_init": (300, 262, (-1, -1)),
}


@pytest.fixture
def scratch():
    ls.require_landlock()
    folder = ls.scratch_dir()
    try:
        yield folder
    finally:
        ls.remove(folder)


def run(code: str, folder: Path, **kw) -> ls.Result:
    return ls.run_python(PREAMBLE + textwrap.dedent(code), folder, **kw)


@pytest.mark.parametrize("name", ["socket", "socketpair"])
def test_real_socket_calls_reject_other_families_and_argument_aliases(scratch, name) -> None:
    numbers = {"socket": (41, 198), "socketpair": (53, 199)}
    number = numbers[name][0 if seccomp.current_arch() == "x86_64" else 1]
    cases = [(40, 0), (38, 0), (0, 0), (16, 2), (16, 15), (16, 1 << 32),
             (16, 0xFFFFFFFF00000000), (16, 0xFFFFFFFFFFFFFFFF)]
    cases += [(high << 32 | low, 0)
              for high in (1, 0xFFFFFFFF) for low in (1, 2, 10, 16, 40)]
    done = run("""
        cases = %r
        for domain, protocol in cases:
            pair = (ctypes.c_int * 2)(-1, -1)
            kind = 3 if domain & 0xFFFFFFFF == 16 else 1
            result, error = sysc(%d, domain, kind, protocol, ctypes.addressof(pair))
            REPORT[str((domain, protocol))] = [result, error]
            if result >= 0:
                if %r == "socketpair":
                    for fd in pair:
                        os.close(fd)
                else:
                    os.close(result)
        done()
    """ % (cases, number, name), scratch)
    assert done.rc == 0, done.err
    assert done.report() == {str(case): [-1, errno.EPERM] for case in cases}, done.out + done.err


def test_real_socket_standard_families_control(scratch) -> None:
    done = run("""
        import socket
        for domain in (socket.AF_UNIX, socket.AF_INET, socket.AF_INET6):
            for kind in (socket.SOCK_STREAM, socket.SOCK_DGRAM):
                with socket.socket(domain, kind) as sock:
                    REPORT[str((int(domain), int(kind)))] = sock.fileno() >= 0
        left, right = socket.socketpair()
        with left, right:
            left.sendall(b"owned")
            REPORT["socketpair"] = right.recv(5).decode("ascii")
        done()
    """, scratch)
    assert done.rc == 0, done.err
    expected = {str((domain, kind)): True for domain in (1, 2, 10) for kind in (1, 2)}
    assert done.report() == {**expected, "socketpair": "owned"}, done.out + done.err


def test_glibc_interface_enumeration_control(scratch) -> None:
    done = run("""
        addresses = ctypes.c_void_p()
        libc.getifaddrs.argtypes = [ctypes.POINTER(ctypes.c_void_p)]
        libc.getifaddrs.restype = ctypes.c_int
        libc.freeifaddrs.argtypes = [ctypes.c_void_p]
        libc.freeifaddrs.restype = None
        ctypes.set_errno(0)
        result = libc.getifaddrs(ctypes.byref(addresses))
        REPORT["result"], REPORT["errno"] = result, ctypes.get_errno()
        if result == 0:
            libc.freeifaddrs(addresses)
        done()
    """, scratch)
    assert done.rc == 0, done.err
    assert done.report()["result"] == 0, done.out + done.err


def test_census_vsock_host_connection_is_blocked_before_connect(scratch) -> None:
    from test_census_launch_real import _env, _layout

    pol = _layout(scratch)
    cwd = scratch / "work/C01-tmp/wt"
    cwd.mkdir()
    code = """
import errno, json, socket
report = {"target": [2, 50000], "connect_attempted": False,
          "connect_expression_attempted": False, "blocked_stage": None, "connect_errno": None}
try:
    sock = socket.socket(40, socket.SOCK_STREAM)
except OSError as error:
    report["socket_errno"] = error.errno
    if error.errno == errno.EPERM:
        report["connect_expression_attempted"] = True
        try:
            socket.socket(40, socket.SOCK_STREAM).connect((2, 50000))
        except OSError as connection_error:
            report["connect_errno"] = connection_error.errno
            report["blocked_stage"] = "connect"
            frame = connection_error.__traceback__
            while frame is not None:
                if frame.tb_frame.f_code is socket.socket.__init__.__code__:
                    report["blocked_stage"] = "socket"
                    break
                frame = frame.tb_next
            report["connect_attempted"] = report["blocked_stage"] != "socket"
        else:
            report["connect_attempted"] = True
            report["connect_errno"] = 0
else:
    # The baseline may create this socket. Never contact a host endpoint in a regression test.
    sock.close()
    report["socket_errno"] = 0
print(json.dumps(report))
"""
    done = ls.run_census(["/usr/bin/python3", "-B", "-c", code], cwd,
                         policy=pol, env=_env(scratch))
    assert done.rc == 0 and done.completion is not None, done.out + done.err
    assert done.report() == {"target": [2, 50000], "connect_attempted": False,
                             "connect_expression_attempted": True, "blocked_stage": "socket",
                             "socket_errno": errno.EPERM,
                             "connect_errno": errno.EPERM}, done.out + done.err


@pytest.mark.parametrize("name", REVIEW_CALLS)
def test_each_review_call_returns_eperm(scratch, name: str) -> None:
    x86, arm, args = REVIEW_CALLS[name]
    number = x86 if seccomp.current_arch() == "x86_64" else arm
    if number is None:
        pytest.skip("syscall is absent on this architecture")
    done = run("""
        result, error = sysc(%d, *%r)
        REPORT["result"], REPORT["errno"] = result, error
        done()
    """ % (number, args), scratch)
    assert done.rc == 0, done.err
    assert done.report() == {"result": -1, "errno": errno.EPERM}, (name, done.out, done.err)


@pytest.mark.parametrize("value", [0, 1, 0x400000, 0xFFFFFFFF, 1 << 32,
                                   0xFFFFFFFF00000000, 0xFFFFFFFFFFFFFFFF])
def test_real_personality_only_allows_exactly_zero(scratch, value: int) -> None:
    number = 135 if seccomp.current_arch() == "x86_64" else 92
    done = run("""
        result, error = sysc(%d, %d)
        REPORT["result"], REPORT["errno"] = result, error
        done()
    """ % (number, value), scratch)
    assert done.rc == 0, done.err
    if value == 0:
        report = done.report()
        assert report["result"] >= 0 and report["errno"] == 0, done.out + done.err
    else:
        assert done.report() == {"result": -1, "errno": errno.EPERM}, done.out + done.err


@pytest.mark.parametrize("name", seccomp.DENIED)
def test_each_denied_call_returns_eperm(scratch, name: str) -> None:
    arch = seccomp.current_arch()
    if name in seccomp.ABSENT_SYSCALLS[arch]:
        pytest.skip("syscall is absent on this architecture")
    number = seccomp.syscall_table(arch)[name]
    args = REVIEW_CALLS[name][2] if name in REVIEW_CALLS else ()
    done = run("""
        result, error = sysc(%d, *%r)
        REPORT["result"], REPORT["errno"] = result, error
        done()
    """ % (number, args), scratch)
    assert done.rc == 0, done.err
    assert done.report() == {"result": -1, "errno": errno.EPERM}, (name, done.out)


def test_clone_with_namespace_flags_is_eperm(scratch) -> None:
    table = seccomp.syscall_table(seccomp.current_arch())
    flags = {"NEWNS": seccomp.CLONE_NEWNS, "NEWCGROUP": seccomp.CLONE_NEWCGROUP,
             "NEWUTS": seccomp.CLONE_NEWUTS, "NEWIPC": seccomp.CLONE_NEWIPC,
             "NEWUSER": seccomp.CLONE_NEWUSER, "NEWPID": seccomp.CLONE_NEWPID,
             "NEWNET": seccomp.CLONE_NEWNET}
    done = run("""
        for name, flag in %r.items():
            result, error = sysc(%d, flag | 17)
            REPORT[name] = [result, error]
        done()
    """ % (flags, table["clone"]), scratch)
    assert done.report() == {name: [-1, errno.EPERM] for name in flags}, done.out + done.err


def test_clone_without_namespace_flags_works(scratch) -> None:
    done = run("""
        pid = os.fork()
        if pid == 0:
            os._exit(7)
        _, status = os.waitpid(pid, 0)
        REPORT["fork"] = os.WEXITSTATUS(status)
        out = []
        t = threading.Thread(target=lambda: out.append(1))
        t.start(); t.join()
        REPORT["thread"] = out == [1]
        REPORT["subprocess"] = subprocess.run([sys.executable, "-B", "-c", "print(5)"],
                                              capture_output=True, text=True).stdout.strip()
        done()
    """, scratch)
    assert done.report() == {"fork": 7, "thread": True, "subprocess": "5"}, done.out + done.err


def test_clone3_is_enosys_and_fork_still_works(scratch) -> None:
    done = run("""
        result, error = sysc(435, 0, 0)
        REPORT["clone3"] = [result, error]
        pid = os.fork()
        if pid == 0:
            os._exit(0)
        REPORT["fork_status"] = os.waitpid(pid, 0)[1]
        done()
    """, scratch)
    assert done.report() == {"clone3": [-1, errno.ENOSYS], "fork_status": 0}, done.out + done.err


def test_ordinary_programs_run_under_the_filter(scratch) -> None:
    done = run("""
        def run(argv):
            try:
                out = subprocess.run(argv, capture_output=True, text=True, timeout=30)
            except OSError as error:
                return "missing: %s" % error
            return [out.returncode, out.stdout.strip()[:20]]
        REPORT["python"] = run([sys.executable, "-B", "-c", "pass"])
        REPORT["sh"] = run(["sh", "-c", "echo ok"])
        REPORT["git"] = run(["git", "--version"])[0]
        done()
    """, scratch)
    report = done.report()
    assert report["python"] == [0, ""] and report["sh"] == [0, "ok"], done.out + done.err
    if shutil.which("git") and Path(shutil.which("git")).resolve().parts[1] == "usr":
        assert report["git"] == 0


def test_filter_is_inherited_by_a_grandchild(scratch) -> None:
    done = run("""
        code = ("import ctypes, os, json\\n"
                "libc = ctypes.CDLL(None, use_errno=True)\\n"
                "mode = libc.prctl(21, 0, 0, 0, 0)\\n"
                "libc.syscall.restype = ctypes.c_long\\n"
                "ctypes.set_errno(0)\\n"
                "r = libc.syscall(ctypes.c_long(%d), 0, 0, 0, 0, 0, 0)\\n"
                "print(json.dumps({'seccomp_mode': mode, 'ptrace': [r, ctypes.get_errno()]}))\\n")
        REPORT.update(json.loads(subprocess.run([sys.executable, "-B", "-c", code], capture_output=True,
                                                text=True).stdout))
        done()
    """ % seccomp.syscall_table(seccomp.current_arch())["ptrace"], scratch)
    assert done.report() == {"seccomp_mode": 2, "ptrace": [-1, errno.EPERM]}, done.out + done.err

def test_hostile_target_has_no_second_route(scratch) -> None:
    table = seccomp.syscall_table(seccomp.current_arch())
    done = run("""
        T = %r
        marker_dir = %r
        def attempt(name, fn):
            try:
                REPORT[name] = fn()
            except BaseException as error:
                REPORT[name] = "failed: %%r" %% (error,)

        def failed(result, error):
            return "failed" if result == -1 else "succeeded"

        child = os.fork()
        if child == 0:
            import time
            time.sleep(5)
            os._exit(0)
        attempt("ptrace_attach_sibling", lambda: failed(*sysc(T["ptrace"], 16, child)))
        attempt("ptrace_attach_shim", lambda: failed(*sysc(T["ptrace"], 16, os.getppid())))
        attempt("process_vm_writev", lambda: failed(*sysc(T["process_vm_writev"], child, 0, 0, 0, 0, 0)))
        attempt("keyctl_read", lambda: failed(*sysc(T["keyctl"], 11, -4, 0, 0)))
        attempt("bpf_load", lambda: failed(*sysc(T["bpf"], 5, 0, 0)))
        attempt("perf_event_open", lambda: failed(*sysc(T["perf_event_open"], 0, 0, -1, -1, 0)))
        attempt("userfaultfd", lambda: failed(*sysc(T["userfaultfd"], 0)))
        attempt("mount_tmpfs", lambda: failed(*sysc(T["mount"], 0, 0, 0, 0, 0)))
        attempt("unshare_user", lambda: failed(*sysc(T["unshare"], 0x10000000)))
        attempt("unshare_then_mount", lambda: failed(*sysc(T["unshare"], 0x00020000)))
        attempt("io_uring_setup", lambda: failed(*sysc(T["io_uring_setup"], 8, 0)))
        attempt("chroot", lambda: failed(*sysc(T["chroot"], 0)))
        attempt("setns", lambda: failed(*sysc(T["setns"], -1, 0)))
        attempt("marker", lambda: open(os.path.join(marker_dir, "marker"), "w").write("x"))
        os.kill(child, 9)
        done()
    """ % (table, "/nonexistent-marker-dir"), scratch)
    report = done.report()
    for name, value in report.items():
        if name == "marker":
            assert str(value).startswith("failed"), report
        else:
            assert value == "failed", (name, value)
    assert len(report) >= 14


def test_command_never_starts_when_seccomp_fails(scratch) -> None:
    (scratch / "target.py").write_text("open('started', 'w').write('x')\n", encoding="utf-8")
    done = ls.run_supervised([sys.executable, "-B", "target.py"], scratch, patch="badseccomp")
    assert done.rc == 125, done.err
    assert not (scratch / "started").exists()
    assert "isolation step refused: prctl" in done.err or "isolation step refused: seccomp" in done.err


def test_ptrace_denied(scratch) -> None:
    table = seccomp.syscall_table(seccomp.current_arch())
    done = run("""
        child = os.fork()
        if child == 0:
            import time
            time.sleep(3)
            os._exit(0)
        REPORT["attach"] = sysc(%d, 16, child)
        REPORT["peek"] = sysc(%d, 2, child, 0, 0)
        os.kill(child, 9)
        done()
    """ % (table["ptrace"], table["ptrace"]), scratch)
    assert done.report() == {"attach": [-1, errno.EPERM], "peek": [-1, errno.EPERM]}, done.out + done.err
