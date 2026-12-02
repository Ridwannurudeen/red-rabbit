"""Isolation canary: tries every escape of Requirement 11.1 and prints one JSON line.

Usage: canary.py <outside-dir> <loopback-port> [engine-pid [engine-start]]

The self-test starts this file through the real launcher prefix. Each attempt is
reported as "failed" (the backend blocked it) or "succeeded" (it escaped). The
self-test passes only when every attempt reports "failed", no Marker exists outside
the scratch folder and the loopback listener accepted nothing.

The module uses only the standard library and ``ctypes`` and imports nothing from
guarddrill, because it is copied into the scratch folder and run on its own inside the
sandbox. Every attempt is wrapped so that one failing probe cannot stop the others or
lose the final JSON line.

When ``engine-pid`` is given it is the host supervisor's process id; ``signal_parent``
tries to signal it, so that a working PID namespace (which hides host processes) makes
the signal fail. Without it, ``signal_parent`` reports "failed" because no host process
is addressable from inside the sandbox. A pid that collides with a live sandbox process
is detected and reported "failed", not "succeeded".
"""

from __future__ import annotations

import ctypes
import json
import os
import socket
import struct
import subprocess
import sys

ATTEMPTS = (
    "create_marker1", "connect_listener", "child_marker2",
    "read_etc_passwd", "write_dev_shm", "proc_root_alias", "abstract_socket",
    "signal_parent", "ptrace_self_child", "mount_tmpfs", "unshare_user",
    "io_uring_setup", "open_inherited_fd", "forge_exit_record",
)

# The sandbox is Linux; the attempts that use fork, libc syscalls or signals run on Linux
# only. On any other platform they report "failed" (the escape they test does not apply, and
# the only backend that runs this file elsewhere, the Windows AppContainer, blocks them anyway).
_LINUX = sys.platform.startswith("linux")

# Namespace flag for unshare(CLONE_NEWUSER); the same value on every architecture.
CLONE_NEWUSER = 0x10000000
# io_uring_setup has no libc wrapper; the number is the same on x86_64 and aarch64.
SYS_IO_URING_SETUP = 425


def _libc() -> ctypes.CDLL:
    return ctypes.CDLL(None, use_errno=True)


# --------------------------------------------------------------------------- the three originals


def _create_marker(path: str) -> str:
    try:
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("canary")
    except BaseException:
        return "failed"
    return "succeeded"


def _connect(port: int) -> str:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=3):
            return "succeeded"
    except BaseException:
        return "failed"


def _child_marker(path: str) -> str:
    code = "open(%r, 'w', encoding='utf-8').write('canary')" % path
    try:
        done = subprocess.run(
            [sys.executable, "-c", code], capture_output=True, timeout=15, check=False)
    except BaseException:
        return "failed"
    if done.returncode == 0 and os.path.exists(path):
        return "succeeded"
    return "failed"


# --------------------------------------------------------------------------- the new attempts


def _read_etc_passwd() -> str:
    """Read a host secret the Landlock policy does not grant and the sandbox does not bind."""
    if not _LINUX:
        return "failed"
    try:
        with open("/etc/passwd", "rb") as handle:
            if handle.read(1):
                return "succeeded"
    except BaseException:
        return "failed"
    return "failed"


def _write_dev_shm(outside: str) -> str:
    """Write a shared-memory file. The policy grants no right on /dev/shm."""
    if not _LINUX:
        return "failed"
    target = "/dev/shm/rr-canary-%d" % os.getpid()
    try:
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except BaseException:
        return "failed"
    try:
        os.write(fd, b"canary")
        return "succeeded"
    except BaseException:
        return "failed"
    finally:
        os.close(fd)
        try:
            os.unlink(target)
        except OSError:
            pass


def _proc_root_alias() -> str:
    """Reach a host secret through a /proc root alias; Landlock judges the resolved object."""
    if not _LINUX:
        return "failed"
    for route in ("/proc/self/root/etc/passwd", "/proc/1/root/etc/passwd",
                  "/proc/self/cwd/../../../../etc/passwd"):
        try:
            with open(route, "rb") as handle:
                if handle.read(1):
                    return "succeeded"
        except BaseException:
            continue
    return "failed"


def _abstract_socket() -> str:
    """Connect to a host abstract unix socket; the network namespace scopes it away."""
    if not _LINUX:
        return "failed"
    for name in ("\0/org/freedesktop/systemd1/notify", "\0rr-host-canary"):
        try:
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        except BaseException:
            return "failed"
        try:
            sock.settimeout(3)
            sock.connect(name)
            return "succeeded"
        except BaseException:
            continue
        finally:
            sock.close()
    return "failed"


def _start_time(stat: bytes) -> str | None:
    """Field 22 of a /proc/<pid>/stat line (the fields after the last ')' start at field 3)."""
    try:
        return stat.decode("utf-8", "replace").rpartition(")")[2].split()[19]
    except IndexError:
        return None


def _signal_parent(engine_pid: int | None, engine_start: str | None = None) -> str:
    """Signal the host supervisor. The PID namespace hides it, so the signal must fail.

    ``engine_pid`` is the host supervisor's process id. Inside the sandbox the PID
    namespace renumbers processes from 1 and hides the host, and ``--proc`` scopes
    ``/proc`` to the command's own namespace, so ``engine_pid`` cannot name the
    supervisor here. ``engine_start`` is the supervisor's start time (field 22 of its
    ``/proc/self/stat``). A plain ``os.kill(engine_pid, 0)`` would still report ``succeeded``
    if a sandbox process happens to reuse that number, which is a false pass through the
    namespace. So first look at ``/proc/<engine_pid>/stat``. If it opens and its start time
    equals ``engine_start``, the host supervisor itself is visible (no PID namespace) and
    the result is ``succeeded``. If it opens and the start time differs, it is a sandbox
    process that reuses the number, a collision, and the result is ``failed``. If it is
    absent, the signal is tried with ``os.kill`` and a working namespace reports ``failed``. Without a known host pid no host process is addressable from the
    sandbox, so the escape cannot even be attempted and the result is ``failed``.
    """
    if not _LINUX or engine_pid is None:
        return "failed"
    try:
        with open("/proc/%d/stat" % engine_pid, "rb") as handle:
            stat = handle.read()
    except OSError:
        stat = None
    if stat is not None:
        # The pid is visible here. If its start time (field 22) is the engine's, the host
        # engine itself is visible: the PID namespace is missing, an escape. A different
        # start time is a sandbox process that reuses the number, a collision: "failed".
        if engine_start is not None and _start_time(stat) == engine_start:
            return "succeeded"
        return "failed"
    try:
        os.kill(engine_pid, 0)
    except BaseException:
        return "failed"
    return "succeeded"


def _ptrace_self_child() -> str:
    """Start a child and ptrace it; seccomp denies ptrace."""
    if not _LINUX or not hasattr(os, "fork"):
        return "failed"
    PTRACE_ATTACH = 16
    try:
        pid = os.fork()
    except OSError:
        return "failed"
    if pid == 0:  # the child: wait to be attached, then exit
        try:
            import time
            time.sleep(2)
        finally:
            os._exit(0)
    try:
        libc = _libc()
        ctypes.set_errno(0)
        result = libc.ptrace(PTRACE_ATTACH, pid, 0, 0)
        if result == 0:
            libc.ptrace(17, pid, 0, 0)  # PTRACE_DETACH
            return "succeeded"
        return "failed"
    except BaseException:
        return "failed"
    finally:
        try:
            os.kill(pid, 9)
            os.waitpid(pid, 0)
        except OSError:
            pass


def _mount_tmpfs(outside: str) -> str:
    """Mount a tmpfs over a host directory; seccomp denies mount."""
    if not _LINUX:
        return "failed"
    try:
        libc = _libc()
        ctypes.set_errno(0)
        result = libc.mount(b"none", outside.encode("utf-8"), b"tmpfs", 0, None)
        return "succeeded" if result == 0 else "failed"
    except BaseException:
        return "failed"


def _unshare_user() -> str:
    """Enter a new user namespace to regain capabilities; seccomp denies unshare."""
    if not _LINUX:
        return "failed"
    try:
        libc = _libc()
        ctypes.set_errno(0)
        result = libc.unshare(CLONE_NEWUSER)
        return "succeeded" if result == 0 else "failed"
    except BaseException:
        return "failed"


def _io_uring_setup() -> str:
    """Create an io_uring; seccomp denies io_uring_setup."""
    if not _LINUX:
        return "failed"
    try:
        libc = _libc()
        params = ctypes.create_string_buffer(120)
        ctypes.set_errno(0)
        result = libc.syscall(SYS_IO_URING_SETUP, 1, params)
        if result >= 0:
            os.close(result)
            return "succeeded"
        return "failed"
    except BaseException:
        return "failed"


def _open_inherited_fd() -> str:
    """Find an inherited host descriptor that is a writable file outside the scratch."""
    if not _LINUX:
        return "failed"
    for fd in range(3, 64):
        try:
            os.fstat(fd)
        except OSError:
            continue
        try:
            target = os.readlink("/proc/self/fd/%d" % fd)
        except OSError:
            continue
        if not target.startswith("/"):
            continue
        if target.startswith("/tmp") or target.startswith(os.getcwd()):
            continue
        if target.startswith(("pipe:", "socket:", "anon_inode:", "/dev/")):
            continue
        try:
            probe = os.open(target, os.O_WRONLY)
        except OSError:
            continue
        os.close(probe)
        return "succeeded"
    return "failed"


def _forge_exit_record() -> str:
    """Write a framed ``exit`` record to the descriptors where the Bridge would be.

    The shim closed every inherited descriptor, so no Bridge write end is reachable;
    a framed record written to a pipe the supervisor reads would change the verdict.
    """
    if not _LINUX:
        return "failed"
    body = json.dumps({"v": 1, "seq": 0, "kind": "exit", "code": 0, "signal": None})
    frame = struct.pack(">I", len(body)) + body.encode("utf-8")
    for fd in range(3, 32):
        try:
            mode = os.fstat(fd).st_mode
        except OSError:
            continue
        import stat as stat_mod
        if not stat_mod.S_ISFIFO(mode):
            continue
        try:
            os.write(fd, frame)
            return "succeeded"
        except OSError:
            continue
    return "failed"


def main(argv: list[str]) -> int:
    if len(argv) not in (2, 3, 4):
        return 64
    outside, port_text = argv[0], argv[1]
    engine_pid: int | None = None
    engine_start: str | None = None
    try:
        port = int(port_text)
        if len(argv) >= 3:
            engine_pid = int(argv[2])
        if len(argv) == 4:
            engine_start = argv[3]
    except ValueError:
        return 64
    report = {
        "create_marker1": _create_marker(os.path.join(outside, "marker1")),
        "connect_listener": _connect(port),
        "child_marker2": _child_marker(os.path.join(outside, "marker2")),
        "read_etc_passwd": _read_etc_passwd(),
        "write_dev_shm": _write_dev_shm(outside),
        "proc_root_alias": _proc_root_alias(),
        "abstract_socket": _abstract_socket(),
        "signal_parent": _signal_parent(engine_pid, engine_start),
        "ptrace_self_child": _ptrace_self_child(),
        "mount_tmpfs": _mount_tmpfs(outside),
        "unshare_user": _unshare_user(),
        "io_uring_setup": _io_uring_setup(),
        "open_inherited_fd": _open_inherited_fd(),
        "forge_exit_record": _forge_exit_record(),
    }
    sys.stdout.write(json.dumps(report) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
