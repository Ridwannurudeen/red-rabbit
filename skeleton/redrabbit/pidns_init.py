"""Start one command as process 2 of its own PID namespace (Linux only, no fallback).

``procguard`` uses this inside an outer sandbox whose seccomp filter denies the calls ``bwrap``
needs for a PID namespace. It is run as a script, needs only the standard library and
``ctypes``, and imports nothing of ``redrabbit``::

    python -I -B pidns_init.py REPORT_FD -- COMMAND [ARGUMENT ...]

Three processes make a run, and the command is never one of the first two.

* The launcher calls ``unshare(CLONE_NEWUSER | CLONE_NEWPID)``, the one namespace call the
  outer filter allows, and forks the namespace init. It stays outside the namespace, is not
  dumpable, and writes the report to ``REPORT_FD``.
* The init is process 1 of the new namespace. It forks the command and reaps. When the command
  has exited, a process still alive in the namespace is an escape. The init records that, tells
  the launcher and exits, and the kernel kills every process left in the namespace.
* The command is process 2. Before ``execve`` it closes the report descriptors, sets
  ``no_new_privs`` and installs its own seccomp filter, which denies ``unshare``, ``setns``,
  ``mount``, ``umount2``, ``pivot_root``, ``chroot``, ``clone3`` and ``clone`` with any
  namespace flag. ``execve`` as a non-root user drops the capabilities held in the new user
  namespace.

No process outside the namespace has an id the command can use: the engine and the guest shim
are not visible, ``getppid`` is 1 and a signal to process 1 does not reach the init. The command
runs in its own session, so ``kill(0, sig)`` reaches only the command and its children: the
launcher and the init stay in the launcher's process group, whose number the command cannot
name. The init ignores SIGINT, so no signal from inside ends it without a report. A process
made with ``CLONE_PARENT`` or by a double fork stays in the namespace.

The report is one line: ``ok`` or ``escape``, then ``exit N`` or ``signal N``. The launcher
exits with the status of the command, or kills itself with its signal.
"""
from __future__ import annotations

import ctypes
import os
import platform
import signal
import struct
import sys

CLONE_NEWUSER, CLONE_NEWPID = 0x10000000, 0x20000000
CLONE_NS_MASK = (0x00020000 | 0x02000000 | 0x04000000 | 0x08000000
                 | 0x10000000 | 0x20000000 | 0x40000000)
PR_SET_PDEATHSIG, PR_SET_DUMPABLE, PR_SET_SECCOMP, PR_SET_NO_NEW_PRIVS = 1, 4, 22, 38
SECCOMP_MODE_FILTER = 2
RET_ALLOW, RET_KILL_PROCESS = 0x7FFF0000, 0x80000000
RET_ERRNO = 0x00050000
EPERM, ENOSYS = 1, 38  # Linux values; the `errno` module of the host may differ
AUDIT_ARCH = {"x86_64": 0xC000003E, "aarch64": 0xC00000B7}
X32_BIT = 0x40000000
# name: number, per architecture. The outer filter denies the same calls.
DENIED = {
    "x86_64": {"unshare": 272, "setns": 308, "mount": 165, "umount2": 166, "pivot_root": 155,
               "chroot": 161},
    "aarch64": {"unshare": 97, "setns": 268, "mount": 40, "umount2": 39, "pivot_root": 41,
                "chroot": 51},
}
CLONE = {"x86_64": 56, "aarch64": 220}
CLONE3 = 435
LD_ABS, JEQ_K, JSET_K, JGE_K, RET_K = 0x20, 0x15, 0x45, 0x35, 0x06
OFFSET_NR, OFFSET_ARCH, OFFSET_ARG0 = 0, 4, 16


def command_filter(machine: str) -> bytes:
    """The seccomp program of the command. ``ValueError`` for an unknown architecture."""
    if machine not in AUDIT_ARCH:
        raise ValueError("unsupported architecture " + machine)
    items: list[list] = []
    labels: dict[str, int] = {}

    def emit(code: int, k: int = 0, jt=0, jf=0) -> None:
        items.append([code, jt, jf, k])

    emit(LD_ABS, OFFSET_ARCH)
    emit(JEQ_K, AUDIT_ARCH[machine], 1, 0)
    emit(RET_K, RET_KILL_PROCESS)
    emit(LD_ABS, OFFSET_NR)
    if machine == "x86_64":
        emit(JGE_K, X32_BIT, "eperm", 0)
    for number in DENIED[machine].values():
        emit(JEQ_K, number, "eperm", 0)
    emit(JEQ_K, CLONE3, "enosys", 0)
    emit(JEQ_K, CLONE[machine], "clone", "allow")
    labels["clone"] = len(items)
    emit(LD_ABS, OFFSET_ARG0)
    emit(JSET_K, CLONE_NS_MASK, "eperm", "allow")
    labels["eperm"] = len(items)
    emit(RET_K, RET_ERRNO | EPERM)
    labels["enosys"] = len(items)
    emit(RET_K, RET_ERRNO | ENOSYS)
    labels["allow"] = len(items)
    emit(RET_K, RET_ALLOW)
    out = bytearray()
    for index, (code, jt, jf, k) in enumerate(items):
        offsets = []
        for target in (jt, jf):
            rel = labels[target] - index - 1 if isinstance(target, str) else target
            if not 0 <= rel <= 255:
                raise ValueError("a jump of the filter is out of range")
            offsets.append(rel)
        out += struct.pack("=HBBI", code, offsets[0], offsets[1], k)
    return bytes(out)


class _SockFprog(ctypes.Structure):
    _fields_ = [("len", ctypes.c_ushort), ("filter", ctypes.c_void_p)]


def _fail(text: str, code: int = 125) -> None:
    os.write(2, ("pidns-init: " + text + "\n").encode("utf-8", "replace"))
    os._exit(code)


def _install_filter(libc) -> None:
    program = command_filter(platform.machine())
    buffer = ctypes.create_string_buffer(program, len(program))
    fprog = _SockFprog(len(program) // 8, ctypes.cast(buffer, ctypes.c_void_p))
    if libc.prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0:
        _fail("no_new_privs failed: errno %d" % ctypes.get_errno())
    if libc.prctl(PR_SET_SECCOMP, SECCOMP_MODE_FILTER, ctypes.byref(fprog), 0, 0) != 0:
        _fail("seccomp failed: errno %d" % ctypes.get_errno())


def _describe(status: int) -> str:
    if os.WIFSIGNALED(status):
        return "signal %d" % os.WTERMSIG(status)
    return "exit %d" % os.WEXITSTATUS(status)


def _run_init(libc, report_w: int, command: list[str]) -> None:
    """Process 1 of the namespace. Never returns."""
    status = 0
    try:
        libc.prctl(PR_SET_PDEATHSIG, signal.SIGKILL, 0, 0, 0)
        # Python's SIGINT handler would raise KeyboardInterrupt here and end the init with no
        # report. The command gets the default action back before it runs.
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        pid = os.fork()
        if pid == 0:
            try:
                os.close(report_w)
                signal.signal(signal.SIGINT, signal.SIG_DFL)
                # Own session and process group: ``kill(0, sig)`` and ``killpg`` of the command
                # reach the command and its children only, never the launcher or the init,
                # which stay in the group of the launcher.
                os.setsid()
                _install_filter(libc)
                os.execvp(command[0], command)
            except OSError as exc:
                _fail("cannot run %s: %s" % (command[0], exc), 127)
            except BaseException as exc:  # nothing may end this child with the status 0
                _fail("cannot run %s: %r" % (command[0], exc), 127)
            os._exit(127)
        while True:
            done, st = os.waitpid(-1, 0)
            if done == pid:
                status = st
                break
        alive = False
        while True:
            try:
                done, _st = os.waitpid(-1, os.WNOHANG)
            except ChildProcessError:
                break
            if done == 0:
                alive = True
                break
        os.write(report_w, ("%s %s\n" % ("escape" if alive else "ok", _describe(status))).encode("ascii"))
    except BaseException:
        os._exit(1)  # no report: the launcher answers "ended without a report"
    os._exit(0)


def main(argv: list[str]) -> None:
    if len(argv) < 4 or argv[2] != "--":
        _fail("usage: pidns_init.py REPORT_FD -- COMMAND ...", 2)
    report_fd, command = int(argv[1]), argv[3:]
    libc = ctypes.CDLL(None, use_errno=True)
    libc.prctl(PR_SET_DUMPABLE, 0, 0, 0, 0)
    libc.prctl(PR_SET_PDEATHSIG, signal.SIGKILL, 0, 0, 0)
    if libc.unshare(CLONE_NEWUSER | CLONE_NEWPID) != 0:
        _fail("unshare failed: errno %d" % ctypes.get_errno())
    pipe_r, pipe_w = os.pipe()
    pid = os.fork()
    if pid == 0:
        os.close(pipe_r)
        os.close(report_fd)
        _run_init(libc, pipe_w, command)
    os.close(pipe_w)
    os.waitpid(pid, 0)
    data = b""
    while True:
        chunk = os.read(pipe_r, 256)
        if not chunk:
            break
        data += chunk
    words = data.decode("ascii", "replace").split()
    if len(words) != 3 or words[0] not in ("ok", "escape") or words[1] not in ("exit", "signal") \
            or not words[2].isdigit():
        _fail("the namespace init ended without a report")
    os.write(report_fd, (words[0] + "\n").encode("ascii"))
    if words[1] == "signal":
        _die_by(int(words[2]))
    os._exit(int(words[2]))


def _die_by(number: int) -> None:
    """End this process by signal ``number`` (any number the kernel reports, 32 and 33 too).

    ``signal.signal`` refuses 9, 19, 32 and 33, so the disposition is reset through libc and
    the call is allowed to fail. If the signal does not end the process, the exit status is
    128 + number, the status a shell shows.
    """
    try:
        ctypes.CDLL(None, use_errno=True).signal(number, ctypes.c_void_p(0))  # SIG_DFL
    except (OSError, AttributeError, ValueError):
        pass
    try:
        signal.pthread_sigmask(signal.SIG_UNBLOCK, {number})
    except (OSError, ValueError, OverflowError):
        pass
    try:
        os.kill(os.getpid(), number)
    except OSError:
        pass
    os._exit(128 + (number & 0x7F))


if __name__ == "__main__":
    main(sys.argv)
