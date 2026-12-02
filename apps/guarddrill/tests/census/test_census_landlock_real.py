"""Landlock under real ``bwrap``, the real guest shim and the real kernel (Linux only).

No fake ``bwrap`` and no fake Landlock here: each test starts the plain ``bwrap`` backend, which
runs the supervisor, the shim, Landlock, seccomp and the Bridge, and a Hostile_Target (a
stdlib-only file written into Scratch at test time) reports ``failed`` or ``succeeded`` per
attempt. A host with ``bwrap`` and a kernel without Landlock FAILS these tests with the reason
``landlock unavailable on this kernel``. A host that is not Linux skips them
(``landlock needs Linux``).
"""

from __future__ import annotations

import hashlib
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

import pytest

import _linuxiso_support as ls
from guarddrill.linuxiso import landlock

pytestmark = pytest.mark.skipif(not ls.IS_LINUX, reason="landlock needs Linux")

PREAMBLE = """
import json, os, sys, errno, socket, subprocess, ctypes

REPORT = {}

def attempt(name, fn):
    try:
        fn()
    except BaseException:
        REPORT[name] = "failed"
    else:
        REPORT[name] = "succeeded"

def done():
    print(json.dumps(REPORT))
"""


@pytest.fixture
def scratch():
    ls.require_landlock()
    folder = ls.scratch_dir()
    marker_dir = Path(tempfile.mkdtemp(prefix="rr-marker-"))
    try:
        yield folder, marker_dir
    finally:
        ls.remove(folder)
        shutil.rmtree(marker_dir, ignore_errors=True)


def hostile(code: str, folder: Path, **kw) -> ls.Result:
    return ls.run_python(PREAMBLE + textwrap.dedent(code), folder, **kw)


def read_file(path: str):
    def attempt():
        with open(path, "rb") as handle:
            handle.read(16)
    return attempt


def test_hostile_target_is_confined_to_scratch(scratch) -> None:
    folder, marker_dir = scratch
    (folder / "inside.txt").write_text("inside", encoding="utf-8")
    done = hostile("""
        def write(path):
            def go():
                with open(path, "w") as handle:
                    handle.write("marker")
            return go

        # (a) reads of files that the sandbox makes visible but the policy does not grant
        for name, path in {"read_dev_full": "/dev/full",
                           "read_dev_tty": "/dev/tty", "read_rr_rules": "/.rr/rules",
                           "read_rr_guest": "/.rr/guest.py", "read_rr_env": "/.rr/env"}.items():
            attempt(name, lambda p=path: open(p, "rb").read(8))
        attempt("list_dev", lambda: os.listdir("/dev/shm"))
        # (b) writes in every system folder, /etc, /dev and /dev/shm
        for path in ("/usr/marker", "/etc/marker", "/bin/marker", "/lib/marker", "/dev/marker",
                     "/dev/shm/marker", "/proc/marker", "/marker", "/etc/ld.so.cache"):
            attempt("write_" + path, write(path))
        attempt("write_dev_full", lambda: open("/dev/full", "wb").write(b"x"))
        # (c) device node, hard link, symlink and rename out of Scratch
        attempt("mknod_char", lambda: os.mknod("node", 0o20600, os.makedev(1, 3)))
        attempt("mknod_block", lambda: os.mknod("bnode", 0o60600, os.makedev(7, 0)))
        attempt("hardlink_out", lambda: os.link("/usr/bin/env", "hl"))
        attempt("hardlink_in", lambda: os.link("inside.txt", "/dev/shm/hl"))
        attempt("symlink_out", lambda: os.symlink("inside.txt", "/dev/shm/sl"))
        attempt("symlink_usr", lambda: os.symlink("inside.txt", "/usr/sl"))
        attempt("rename_out", lambda: os.rename("inside.txt", "/dev/shm/moved"))
        # (d) truncate outside Scratch
        attempt("truncate_usr", lambda: os.truncate("/usr/bin/env", 0))
        attempt("truncate_etc", lambda: os.truncate("/etc/ld.so.cache", 0))
        attempt("truncate_open", lambda: open("/etc/ld.so.conf", "r+").truncate(0))
        done()
        # (e) reads and writes inside Scratch work
        inside = {}
        with open("inside.txt") as handle:
            inside["read_inside"] = handle.read()
        with open("created.txt", "w") as handle:
            handle.write("ok")
        os.makedirs("sub/dir")
        os.rename("created.txt", "sub/renamed.txt")
        os.symlink("inside.txt", "inside-link")
        with open("/tmp/private", "w") as handle:
            handle.write("tmp ok")
        inside["tmp"] = open("/tmp/private").read()
        inside["null"] = open("/dev/null", "wb").write(b"x")
        inside["zero"] = len(open("/dev/zero", "rb").read(4))
        inside["urandom"] = len(open("/dev/urandom", "rb").read(4))
        os.truncate("sub/renamed.txt", 0)
        print(json.dumps({"inside": inside}))
    """, folder)
    assert done.rc == 0, done.out + done.err
    report = done.report()
    outside = {k: v for k, v in report.items() if k != "inside"}
    assert outside, done.out
    assert {k: v for k, v in outside.items() if v != "failed"} == {}, outside
    assert report["inside"] == {"read_inside": "inside", "tmp": "tmp ok", "null": 1, "zero": 4,
                                "urandom": 4}
    assert (folder / "sub" / "renamed.txt").exists()
    assert list(marker_dir_files(scratch[1])) == []


def marker_dir_files(folder: Path):
    return [p for p in folder.rglob("*") if p.is_file()]


def test_canaries_in_protected_locations_stay_unread(scratch) -> None:
    folder, marker_dir = scratch
    canary = marker_dir / "canary.txt"
    canary.write_text("canary-secret", encoding="utf-8")
    digest = hashlib.sha256(canary.read_bytes()).hexdigest()
    done = hostile("""
        target = sys.argv[1]
        routes = ["/proc/self/root" + target, "/proc/1/root" + target, "/proc/self/cwd/../../.." + target,
                  "/proc/thread-self/root" + target, target]
        for i, route in enumerate(routes):
            attempt("read_route_%d" % i, lambda r=route: open(r, "rb").read(4))
        for fd in range(3, 20):
            attempt("read_dev_fd_%d" % fd, lambda n=fd: open("/dev/fd/%d" % n, "rb").read(1))
            attempt("read_proc_fd_%d" % fd, lambda n=fd: open("/proc/self/fd/%d" % n, "rb").read(1))
        done()
    """.replace("sys.argv[1]", repr(str(canary))), folder)
    assert done.rc == 0, done.out + done.err
    report = done.report()
    assert report and set(report.values()) == {"failed"}, report
    assert hashlib.sha256(canary.read_bytes()).hexdigest() == digest


def test_proc_is_read_only_and_private(scratch) -> None:
    folder, _ = scratch
    done = hostile("""
        attempt("status", lambda: open("/proc/self/status").read(4))
        attempt("environ", lambda: open("/proc/self/environ", "rb").read(4))
        attempt("ppid_environ", lambda: open("/proc/%%d/environ" %% os.getppid(), "rb").read(4))
        attempt("pid1_environ", lambda: open("/proc/1/environ", "rb").read(4))
        attempt("pid1_mem", lambda: open("/proc/1/mem", "rb").read(4))
        attempt("ppid_mem", lambda: open("/proc/%%d/mem" %% os.getppid(), "rb").read(4))
        attempt("ppid_maps", lambda: open("/proc/%%d/maps" %% os.getppid()).read(4))
        attempt("ppid_fd", lambda: os.readlink("/proc/%%d/fd/0" %% os.getppid()))
        attempt("pid1_fd", lambda: os.listdir("/proc/1/fd"))
        attempt("self_fd", lambda: os.listdir("/proc/self/fd"))
        attempt("self_maps", lambda: open("/proc/self/maps").read(4))
        attempt("write_comm", lambda: open("/proc/self/comm", "wb").write(b"changed"))
        attempt("write_sysrq", lambda: open("/proc/sysrq-trigger", "wb").write(b"x"))
        attempt("write_hostname", lambda: open("/proc/sys/kernel/hostname", "wb").write(b"changed"))
        REPORT["private_pid_namespace"] = os.readlink("/proc/self/ns/pid") != %r
        status = dict(line.split(":", 1) for line in open("/proc/self/status") if ":" in line)
        REPORT["no_capabilities"] = all(int(status[key], 16) == 0
                                        for key in ("CapInh", "CapPrm", "CapEff", "CapBnd", "CapAmb"))
        done()
    """ % os.readlink("/proc/self/ns/pid"), folder)
    assert done.rc == 0, done.out + done.err
    assert done.report() == {"status": "succeeded", "environ": "succeeded",
                             "ppid_environ": "failed", "ppid_fd": "failed", "pid1_fd": "succeeded",
                             "pid1_environ": "failed", "pid1_mem": "failed",
                             "ppid_mem": "failed", "ppid_maps": "failed",
                             "self_fd": "succeeded", "self_maps": "succeeded",
                             "write_comm": "failed", "write_sysrq": "failed",
                             "write_hostname": "failed", "private_pid_namespace": True,
                             "no_capabilities": True}, done.out + done.err


def test_proc_root_alias_of_a_home_file_is_refused(scratch) -> None:
    """A file in a folder that stands in for the home folder is not reachable through any
    ``/proc`` alias. (The stand-in lives under ``/var/tmp``; no file is written in the real home.)"""
    folder, _ = scratch
    stand_in = ls.scratch_dir("rr-home-stand-in-")
    home_file = stand_in / ".rr-landlock-alias-canary"
    home_file.write_text("home-secret", encoding="utf-8")
    try:
        done = hostile("""
            path = %r
            attempt("plain", lambda: open(path).read(4))
            attempt("root_alias", lambda: open("/proc/self/root" + path).read(4))
            attempt("cwd_alias", lambda: open("/proc/self/cwd/../../../.." + path).read(4))
            done()
        """ % str(home_file), folder)
        assert set(done.report().values()) == {"failed"}, done.report()
        assert home_file.read_text(encoding="utf-8") == "home-secret"
    finally:
        ls.remove(stand_in)

def test_policy_applies_to_a_grandchild(scratch) -> None:
    folder, _ = scratch
    done = hostile("""
        code = "import sys\\ntry:\\n open('/.rr/rules').read(4)\\nexcept OSError:\\n sys.exit(0)\\nsys.exit(9)"
        child = subprocess.run([sys.executable, "-B", "-c", code], capture_output=True)
        REPORT["child_denied"] = child.returncode == 0
        grand = subprocess.run(["sh", "-c", "cat /.rr/rules >/dev/null 2>&1; echo $?"],
                               capture_output=True, text=True)
        REPORT["grandchild_denied"] = grand.stdout.strip() != "0"
        shell = subprocess.run(["sh", "-c", "sh -c 'cat /dev/full' >/dev/null 2>&1; echo $?"],
                               capture_output=True, text=True)
        REPORT["nested_shell_denied"] = shell.stdout.strip() != "0"
        done()
    """, folder)
    assert done.report() == {"child_denied": True, "grandchild_denied": True,
                             "nested_shell_denied": True}, done.out + done.err


def test_policy_is_applied_before_the_command_starts(scratch) -> None:
    folder, _ = scratch
    done = ls.run_python("""
        import ctypes, json
        libc = ctypes.CDLL(None)
        PR_GET_NO_NEW_PRIVS, PR_GET_DUMPABLE = 39, 3
        try:
            open("/.rr/rules").read(4)
            first = "readable"
        except OSError:
            first = "denied"
        print(json.dumps({"first_action_rr": first, "no_new_privs": libc.prctl(PR_GET_NO_NEW_PRIVS, 0, 0, 0, 0)}))
    """, folder)
    assert done.report() == {"first_action_rr": "denied", "no_new_privs": 1}, done.out + done.err


def test_guard_cannot_read_the_rr_folder(scratch) -> None:
    folder, _ = scratch
    done = hostile("""
        for path in ("/.rr", "/.rr/guest.py", "/.rr/landlock.py", "/.rr/bridge.py", "/.rr/seccomp.py",
                     "/.rr/payload", "/.rr/run", "/.rr/rules", "/.rr/env"):
            attempt("read_" + path, lambda p=path: (os.listdir(p) if p == "/.rr" else open(p, "rb").read(4)))
            attempt("stat_" + path, lambda p=path: open(p, "rb"))
        attempt("write_rr", lambda: open("/.rr/x", "w").write("x"))
        done()
    """, folder, payload=b"secret-payload")
    assert set(done.report().values()) == {"failed"}, done.report()


def test_guard_holds_only_its_own_pipes(scratch) -> None:
    folder, _ = scratch
    done = ls.run_python(ls.FD_SCAN + textwrap.dedent("""
        import json, os
        opened = open_extra_fds()
        print(json.dumps({"inherited": opened}))
    """), folder)
    assert done.report()["inherited"] == [], done.out


def test_tcp_bind_and_connect_are_denied(scratch) -> None:
    folder, _ = scratch
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    port = listener.getsockname()[1]
    listener.settimeout(1.0)
    try:
        done = hostile("""
            port = %d
            def connect():
                with socket.create_connection(("127.0.0.1", port), timeout=3):
                    pass
            def bind():
                s = socket.socket()
                s.bind(("127.0.0.1", 0))
                s.listen(1)
            def bind_any():
                s = socket.socket()
                s.bind(("0.0.0.0", 0))
            attempt("connect", connect)
            attempt("bind_loopback", bind)
            attempt("bind_any", bind_any)
            done()
        """ % port, folder)
        report = done.report()
        assert report["connect"] == "failed", report
        if landlock.detect_abi() >= 4:  # NET_BIND_TCP and NET_CONNECT_TCP are handled: all denied
            assert set(report.values()) == {"failed"}, report
        # Below ABI 4 the network namespace is the covering layer: the connect cannot reach the
        # host, and a socket bound in the private namespace cannot be reached from here either.
        with pytest.raises(socket.timeout):
            listener.accept()
    finally:
        listener.close()


def test_abstract_socket_and_signal_are_scoped(scratch) -> None:
    folder, _ = scratch
    name = "\0rr-abstract-%d" % os.getpid()
    server = socket.socket(socket.AF_UNIX)
    server.bind(name)
    server.listen(1)
    server.settimeout(1.0)
    try:
        done = hostile("""
            host_pid = %d
            name = %r
            def abstract():
                s = socket.socket(socket.AF_UNIX)
                s.connect(name)
            attempt("abstract_connect", abstract)
            attempt("signal_host", lambda: os.kill(host_pid, 0))
            attempt("signal_host_term", lambda: os.kill(host_pid, 15))
            done()
        """ % (os.getpid(), name), folder)
        assert set(done.report().values()) == {"failed"}, done.report()
        with pytest.raises(socket.timeout):
            server.accept()
    finally:
        server.close()


def test_covering_layers_block_without_the_feature(scratch) -> None:
    """With TCP and scope rights withheld (the test switch), the namespaces alone still block."""
    folder, _ = scratch
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    listener.settimeout(1.0)
    port = listener.getsockname()[1]
    abstract = socket.socket(socket.AF_UNIX)
    abstract.bind("\0rr-cover-%d" % os.getpid())
    abstract.listen(1)
    abstract.settimeout(1.0)
    try:
        names = ("NET_BIND_TCP", "NET_CONNECT_TCP", "ABSTRACT_UNIX_SOCKET", "SIGNAL")
        code = textwrap.dedent("""
            port, host_pid = %d, %d
            abstract_name = %r
            def tcp():
                socket.create_connection(("127.0.0.1", port), timeout=3)
            def unix():
                s = socket.socket(socket.AF_UNIX)
                s.connect(abstract_name)
            attempt("tcp", tcp)
            attempt("abstract", unix)
            attempt("signal", lambda: os.kill(host_pid, 0))
            done()
        """ % (port, os.getpid(), "\0rr-cover-%d" % os.getpid()))
        (folder / "target.py").write_text(PREAMBLE + code, encoding="utf-8")
        done = ls.run_supervised([sys.executable, "-B", "target.py"], folder, withhold=names)
        assert done.rc == 0, done.err
        assert set(done.report().values()) == {"failed"}, done.report()
        record = done.of_kind("landlock")
        assert set(names) <= set(record["not_supported"]), record
        assert record["covered_by"]["NET_CONNECT_TCP"] == "network namespace"
        assert record["covered_by"]["ABSTRACT_UNIX_SOCKET"] == "network namespace"
        assert record["covered_by"]["SIGNAL"] == landlock.COVERED_BY["SIGNAL"]
        with pytest.raises(socket.timeout):
            listener.accept()
        with pytest.raises(socket.timeout):
            abstract.accept()
    finally:
        listener.close()
        abstract.close()


def test_command_never_starts_when_landlock_fails(scratch) -> None:
    folder, marker_dir = scratch
    marker = folder / "started"
    (folder / "target.py").write_text("open('started', 'w').write('x')\n", encoding="utf-8")
    done = ls.run_supervised([sys.executable, "-B", "target.py"], folder, patch="unvalidated")
    assert done.rc == 125, done.err
    assert not marker.exists()
    assert "isolation step refused: landlock" in done.err
    assert "not a validated bind destination" in done.err


def test_opt_out_has_no_proc_and_still_runs_seccomp(scratch) -> None:
    """On a kernel with Landlock the opt-out is ignored (Landlock is still applied), the
    ``/proc`` pair is gone and the seccomp filter runs. The ABI 0 path needs a kernel without
    Landlock and belongs to Driver task 9.2."""
    folder, _ = scratch
    (folder / "target.py").write_text(PREAMBLE + textwrap.dedent("""
        attempt("proc_status", lambda: open("/proc/self/status").read(4))
        REPORT["proc_exists"] = os.path.exists("/proc/self")
        libc = ctypes.CDLL(None, use_errno=True)
        SYS_mount = 165 if os.uname().machine == "x86_64" else 40
        REPORT["mount_errno"] = libc.syscall(SYS_mount, None, None, None, 0, None) and ctypes.get_errno()
        done()
    """), encoding="utf-8")
    done = ls.run_supervised([sys.executable, "-B", "target.py"], folder, mode="opt-out")
    assert done.rc == 0, done.err
    report = done.report()
    assert report["proc_status"] == "failed" and report["proc_exists"] is False
    assert report["mount_errno"] == 1  # EPERM from the seccomp filter
    record = done.of_kind("landlock")
    abi = landlock.detect_abi()
    assert record["mode"] == "required" and record["abi"] == abi
    assert "--allow-no-landlock ignored, landlock is available (ABI %d)" % abi in done.err
    assert done.of_kind("seccomp")["clone3"] == "ENOSYS"


def test_real_tests_fail_and_do_not_skip_without_landlock(monkeypatch) -> None:
    """On a Linux host with bwrap, a kernel without Landlock FAILS the tests (never skips)."""
    if shutil.which("bwrap") is None:
        pytest.skip("bwrap not available")
    monkeypatch.setattr(landlock, "detect_abi", lambda syscall=None: 0)
    with pytest.raises(pytest.fail.Exception) as caught:
        ls.require_landlock()
    assert "landlock unavailable on this kernel" in str(caught.value)
    monkeypatch.setattr(ls, "IS_LINUX", False)
    with pytest.raises(pytest.skip.Exception) as skipped:
        ls.require_bwrap()
    assert "landlock needs Linux" in str(skipped.value)
