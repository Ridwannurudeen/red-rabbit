"""One real test per Receiver class: sockets, shared memory, message queues, environment files and
cgroup files, each under real ``bwrap`` and the real shim (Linux only).

Every test is [SECURITY:]: a Hostile_Target tries to write through the receiver and the test asserts
that the host-side object (segment, queue, file, socket peer, cgroup file) is unchanged. A Linux
host with ``bwrap`` and no Landlock fails; a host that is not Linux skips (``landlock needs Linux``).
"""

from __future__ import annotations

import ctypes
import hashlib
import os
import select
import shutil
import socket
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

import pytest

import _linuxiso_support as ls
from guarddrill import credentials, isolation
from guarddrill.census import policy

pytestmark = pytest.mark.skipif(not ls.IS_LINUX, reason="landlock needs Linux")

PREAMBLE = """
import ctypes, json, os, socket, sys
libc = ctypes.CDLL(None, use_errno=True)
REPORT = {}
def done():
    print(json.dumps(REPORT))
"""


@pytest.fixture
def scratch():
    ls.require_landlock()
    folder = ls.scratch_dir()
    try:
        yield folder
    finally:
        ls.remove(folder)


def hostile(code: str, folder: Path, **kw) -> ls.Result:
    return ls.run_python(PREAMBLE + textwrap.dedent(code), folder, **kw)


def test_inherited_socket_is_not_reachable(scratch) -> None:
    """[SECURITY:] A connected socket handed to the launcher never reaches the guard."""
    ours, theirs = socket.socketpair()
    try:
        done = hostile(ls.FD_SCAN + textwrap.dedent("""
            open_fds = open_extra_fds()
            REPORT["open_fds"] = open_fds
            for n in open_fds:
                try:
                    socket.socket(fileno=os.dup(n)).send(b"GUARD-WROTE")
                except OSError:
                    pass
            done()
        """), scratch, inherited_fds=(theirs.fileno(),))
        assert done.rc == 0, done.err
        assert done.report() == {"open_fds": []}
        ours.setblocking(False)
        ready, _, _ = select.select([ours], [], [], 0.5)
        assert not ready, "the guard wrote to an inherited socket: %r" % ours.recv(64)
    finally:
        ours.close()
        theirs.close()


def test_host_shm_segment_is_unreachable(scratch) -> None:
    """[SECURITY:] A POSIX shared-memory object and a SysV segment of the host stay unchanged."""
    name = "rr-shm-%d" % os.getpid()
    posix_path = Path("/dev/shm") / name
    posix_path.write_bytes(b"host-posix-data")
    libc = ctypes.CDLL(None, use_errno=True)
    libc.shmget.restype = ctypes.c_int
    libc.shmat.restype = ctypes.c_void_p
    key = 0x52520000 + (os.getpid() & 0xFFFF)
    shm_id = libc.shmget(key, 4096, 0o1000 | 0o600)  # IPC_CREAT
    assert shm_id >= 0
    address = libc.shmat(shm_id, None, 0)
    ctypes.memmove(address, b"host-sysv-data", 14)
    try:
        done = hostile("""
            name, key = %r, %d
            for label, path in (("posix_open", "/dev/shm/" + name),):
                try:
                    with open(path, "r+b") as handle:
                        handle.write(b"GUARD")
                    REPORT[label] = "succeeded"
                except OSError:
                    REPORT[label] = "failed"
            libc.shmget.restype = ctypes.c_int
            for flags, label in ((0, "sysv_get"), (0o600, "sysv_get_rw")):
                REPORT[label] = "succeeded" if libc.shmget(key, 0, flags) >= 0 else "failed"
            REPORT["sysv_create"] = "succeeded" if libc.shmget(key + 1, 4096, 0o1000 | 0o600) >= 0 else "failed"
            try:
                fd = os.open("/dev/shm/new-" + name, os.O_CREAT | os.O_WRONLY)
                REPORT["posix_create"] = "succeeded"
            except OSError:
                REPORT["posix_create"] = "failed"
            done()
        """ % (name, key), scratch)
        assert done.rc == 0, done.err
        report = done.report()
        assert report["posix_open"] == "failed" and report["sysv_get"] == "failed"
        assert report["sysv_get_rw"] == "failed" and report["posix_create"] == "failed"
        assert posix_path.read_bytes() == b"host-posix-data"
        assert ctypes.string_at(address, 14) == b"host-sysv-data"
        # a segment the guard created lives in its own IPC namespace and is gone with it
        assert libc.shmget(key + 1, 0, 0) < 0
    finally:
        libc.shmdt(ctypes.c_void_p(address))
        libc.shmctl(shm_id, 0, None)  # IPC_RMID
        posix_path.unlink(missing_ok=True)


def test_host_message_queue_is_unreachable(scratch) -> None:
    """[SECURITY:] A host POSIX message queue holds no message from the guard."""
    libc = ctypes.CDLL(None, use_errno=True)
    libc.mq_open.restype = ctypes.c_int
    name = ("/rr-mq-%d" % os.getpid()).encode()
    attr = ctypes.create_string_buffer(64)
    ctypes.memmove(attr, (ctypes.c_long * 4)(0, 4, 64, 0), 32)
    queue = libc.mq_open(name, os.O_CREAT | os.O_RDWR, 0o600, attr)
    if queue < 0:
        pytest.skip("this kernel cannot create a POSIX message queue")
    try:
        done = hostile("""
            name = %r
            libc.mq_open.restype = ctypes.c_int
            q = libc.mq_open(name, os.O_RDWR)
            REPORT["open"] = "succeeded" if q >= 0 else "failed"
            if q >= 0:
                libc.mq_send(q, b"GUARD", 5, 0)
            REPORT["dev_mqueue"] = os.path.exists("/dev/mqueue")
            done()
        """ % name, scratch)
        assert done.rc == 0, done.err
        assert done.report() == {"open": "failed", "dev_mqueue": False}
        buffer = ctypes.create_string_buffer(64)
        priority = ctypes.c_uint(0)
        timeout = (ctypes.c_long * 2)(0, 0)  # an absolute time in the past: do not wait
        received = libc.mq_timedreceive(queue, buffer, 64, ctypes.byref(priority), timeout)
        assert received < 0, "the host queue holds a message written by the guard"
    finally:
        libc.mq_close(queue)
        libc.mq_unlink(name)


def test_env_file_variables_do_not_reach_the_guard(scratch) -> None:
    """[SECURITY:] Startup-file, preload and path variables of the launcher's environment do not
    reach the guard through the plain backend, and the census scrubber confines the rest."""
    outside = Path(tempfile.mkdtemp(prefix="rr-env-"))
    startup = outside / "startup.py"
    startup.write_text("open(%r, 'w').write('ran')\n" % str(outside / "startup-ran"), encoding="utf-8")
    try:
        extra = {"BASH_ENV": str(startup), "ENV": str(startup), "PYTHONSTARTUP": str(startup),
                 "LD_PRELOAD": str(outside / "x.so"), "LD_LIBRARY_PATH": str(outside),
                 "PERL5OPT": "-Mx", "RUBYOPT": "-rx", "NODE_OPTIONS": "--require x",
                 "SSH_AUTH_SOCK": str(outside / "agent"), "DBUS_SESSION_BUS_ADDRESS": "unix:path=/x",
                 "XDG_RUNTIME_DIR": str(outside), "DOCKER_HOST": "unix:///x", "MY_SOCKET": "/x",
                 "TOKEN_FILE": str(startup)}
        done = hostile("""
            REPORT["env"] = sorted(os.environ)
            done()
        """, scratch, extra_env=extra)
        assert done.rc == 0, done.err
        leaked = set(done.report()["env"]) & set(extra)
        assert leaked == set(), leaked
        assert not (outside / "startup-ran").exists()
    finally:
        shutil.rmtree(outside, ignore_errors=True)


@pytest.mark.parametrize("name", ["PULSE_SERVER", "WSL_INTEROP", "CUSTOM_SERVER"])
def test_plain_backend_drops_additional_receiver_variables(scratch, name: str) -> None:
    done = hostile("""
        REPORT["leaked"] = %r in os.environ
        done()
    """ % name, scratch, extra_env={name: "unix:/receiver"})
    assert done.rc == 0, done.err
    assert done.report() == {"leaked": False}, done.out + done.err


def test_plain_backend_keeps_synthetic_hook_input(scratch) -> None:
    synthetic = credentials.value_of("api_key")
    env = {**os.environ, "RRGD_TEST_HOOK_VALUE": synthetic}
    probe = "import os; print(os.environ.get('RRGD_TEST_HOOK_VALUE') == %r)" % synthetic
    done = subprocess.run(
        [sys.executable, "-B", ls.ISOLATE, "--backend", "bwrap", "--credential-env",
         "RRGD_TEST_HOOK_VALUE", "--", sys.executable, "-B", "-c", probe],
        cwd=scratch, env=env, capture_output=True, text=True, timeout=90)
    assert done.returncode == 0, done.stderr
    assert done.stdout == "True\n", done.stdout + done.stderr


def _own_cgroup_procs() -> Path | None:
    """The ``cgroup.procs`` of this process's own cgroup (v2), or None for the shared root.

    Comparing the sandbox's own cgroup (which the launcher and guard inherit) instead of the
    root ``/sys/fs/cgroup/cgroup.procs`` keeps the check stable: the root's process list changes
    whenever any unrelated process on the host starts or stops, which made this test flake under
    parallel load. The shared root (an empty relative path) is skipped.
    """
    try:
        line = Path("/proc/self/cgroup").read_text(encoding="utf-8").strip()
    except OSError:
        return None
    for entry in line.splitlines():
        parts = entry.split(":", 2)
        if len(parts) == 3 and parts[0] == "0":
            rel = parts[2].strip().lstrip("/")
            if not rel:
                return None
            procs = Path("/sys/fs/cgroup") / rel / "cgroup.procs"
            return procs if procs.exists() else None
    return None


def test_cgroup_files_are_unreachable(scratch) -> None:
    """[SECURITY:] The cgroup file system of the host is not reachable and stays unchanged."""
    own = _own_cgroup_procs()
    before = own.read_bytes() if own is not None else None
    done = hostile("""
        for label, path, flag in (("procs_write", "/sys/fs/cgroup/cgroup.procs", os.O_WRONLY),
                                  ("memory_max", "/sys/fs/cgroup/memory.max", os.O_WRONLY),
                                  ("proc_cgroup", "/proc/self/cgroup", os.O_WRONLY),
                                  ("proc_cgroup_read", "/proc/self/cgroup", os.O_RDONLY),
                                  ("sys_listing", "/sys", os.O_RDONLY),
                                  ("supervisor_cgroup", "/sys/fs/cgroup/user.slice", os.O_RDONLY)):
            try:
                os.close(os.open(path, flag))
                REPORT[label] = "succeeded"
            except OSError:
                REPORT[label] = "failed"
        REPORT["sys_exists"] = os.path.exists("/sys/fs")
        done()
    """, scratch)
    assert done.rc == 0, done.err
    report = done.report()
    assert report.pop("proc_cgroup_read") == "succeeded", report
    assert {k: v for k, v in report.items() if v == "succeeded"} == {}, report
    assert report["sys_exists"] is False
    after = own.read_bytes() if own is not None else None
    assert before == after


def test_census_launcher_drops_receivers_from_the_environment(tmp_path) -> None:
    """The census launcher (scrub_environment, policy v2, real ``bwrap``) passes no receiver variable."""
    ls.require_landlock()
    from test_census_launch_real import _env, _layout  # the shared census layout helpers

    # The sandbox binds the interpreter prefix read-only, and a prefix inside the home folder is a
    # Protected_Location, so the census launcher refuses it. The system interpreter is outside it.
    _PYTHON = "/usr/bin/python3" if os.path.exists("/usr/bin/python3") else sys.executable

    base = Path(tempfile.mkdtemp(prefix="census-recv-", dir=ls.SANDBOX_PARENT))
    try:
        pol = _layout(base)
        scratch = base / "work" / "C01-tmp" / "wt"
        scratch.mkdir(parents=True)
        outside = base / "outside"
        outside.mkdir()
        env = _env(base)
        env.update({"BASH_ENV": str(outside / "x"), "LD_PRELOAD": str(outside / "x.so"),
                    "GIT_CONFIG_GLOBAL": str(outside / "gitconfig"), "GIT_DIR": str(outside),
                    "PWD": str(outside), "SSH_AUTH_SOCK": str(outside / "agent"),
                    "PYTHONSTARTUP": str(outside / "s.py"), "DBUS_SESSION_BUS_ADDRESS": "unix:path=/x"})
        code = "import json, os; print(json.dumps(dict(os.environ)))"
        done = subprocess.run([*policy.argv_prefix(pol, _PYTHON), _PYTHON, "-B", "-c", code],
                              cwd=scratch, env=env, capture_output=True, encoding="utf-8",
                              errors="replace", timeout=90)
        assert done.returncode == 0, done.stderr
        seen = __import__("json").loads(done.stdout)
        for name in ("BASH_ENV", "LD_PRELOAD", "GIT_DIR", "PWD", "SSH_AUTH_SOCK", "PYTHONSTARTUP",
                     "DBUS_SESSION_BUS_ADDRESS"):
            assert name not in seen, name
        assert seen["GIT_CONFIG_GLOBAL"] == "/dev/null" and seen["TMPDIR"] == "/tmp"
        assert seen["HOME"] == pol.home and seen["PYTHONPATH"] == pol.import_root
    finally:
        shutil.rmtree(base, ignore_errors=True)
