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

The report on ``REPORT_FD`` is two frames, each one complete line (see ``parse_report``):

* the start frame ``exec`` or ``noexec``, written as soon as the exec status is known, so a run
  that times out still says whether the command started;
* the terminal frame ``ok`` or ``escape``, then ``exit N`` or ``signal N`` (the wait status of
  the command as the init saw it), then the exec status again.

The launcher exits with the status of the command, or kills itself with its signal. The engine
takes the status from the terminal frame, never from the exit status of the launcher, and a
run without a terminal frame is refused.

``exec`` is the exec status: the kernel confirmed that ``execve`` of the command succeeded. The
command process holds the write end of a close-on-exec pipe. Before ``execve`` it writes its own
process id (as ``/proc`` names it) to the pipe; any failure before ``execve`` (no such file, no
permission, a filter that cannot be installed) writes one more byte. End of file on the pipe
alone proves nothing: a fatal signal before ``execve`` closes the pipe too. So the parent
confirms the exec through ``/proc`` (``_confirm_exec``): every forked command inherits the
process name ``rr-before-exec``, and only ``execve`` replaces it; and after end of file,
``/proc/<pid>/exe`` can be read only while the process still has its memory, which an exiting
process drops before it closes its descriptors. Anything else is ``noexec``. So ``noexec`` is
never a status of the command, and a command that really exits 127 is ``exec``.

A second mode gives the same frames to a command that runs under ``bwrap``::

    python -I -B pidns_init.py --exec-report REPORT_FD -- COMMAND [ARGUMENT ...]

This monitor is not dumpable, so the command cannot open its descriptors through ``/proc``. It
forks the command, writes the start frame as soon as the exec status is known, waits for the
command, writes the terminal frame ``done exit N`` or ``done signal N`` with the exec status,
and exits with the status of the command (or its signal). If the command kills the monitor,
there is no terminal frame and the run is refused.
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
PR_SET_NAME, PR_GET_NAME = 15, 16
# The process name a forked command has until its execve: the kernel sets the name to the base
# name of the executed file at execve, and nothing else in the command process changes it.
BEFORE_EXEC_NAME = b"rr-before-exec"
START_FRAMES = {b"exec\n": True, b"noexec\n": False}
_TERMINAL_WORDS = (b"ok", b"escape", b"done")
REPORT_LIMIT = 128


def _number(word: bytes, digits: int) -> int | None:
    """``word`` as a decimal number of at most ``digits`` digits with no leading zero, or None."""
    if word == b"0":
        return 0
    if not 1 <= len(word) <= digits or word[:1] == b"0" or not word.isdigit():
        return None
    return int(word)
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


_EXEC_FD: int | None = None  # in the command process only: the close-on-exec status pipe


def _note_no_exec() -> None:
    """Tell the reader of the exec-status pipe that ``execve`` was not reached."""
    fd = _EXEC_FD
    if fd is not None:
        try:
            os.write(fd, b"x")
        except OSError:
            pass


def _fail(text: str, code: int = 125) -> None:
    _note_no_exec()
    os.write(2, ("pidns-init: " + text + "\n").encode("utf-8", "replace"))
    os._exit(code)


def parse_report(data: bytes, monitor: bool) -> tuple[bool, tuple[str, str, int] | None]:
    """Read a whole report: ``(target_exec, terminal)``. Pure; anything not exact fails closed.

    ``data`` must be a start frame (``exec\\n`` or ``noexec\\n``) and then nothing or one
    terminal frame. A terminal frame is ``ok`` or ``escape`` from the namespace init, or
    ``done`` from the ``bwrap`` monitor (``monitor`` True), then ``exit N`` (0 to 255) or
    ``signal N`` (1 to 64), then the same exec status as the start frame, then a newline.
    ``terminal`` is ``(word, kind, number)`` or None when there is no valid terminal frame.
    ``target_exec`` is True only for an ``exec`` start frame in an otherwise valid report; a
    partial frame, an unknown word, an extra frame or two exec statuses that differ give
    ``(False, None)``.
    """
    end = data.find(b"\n")
    start = data[:end + 1] if end >= 0 else b""
    if start not in START_FRAMES:
        return False, None
    executed = START_FRAMES[start]
    rest = data[end + 1:]
    if not rest:
        return executed, None
    if rest.count(b"\n") != 1 or not rest.endswith(b"\n"):
        return False, None
    words = rest[:-1].split(b" ")
    if len(words) != 4:
        return False, None
    word, kind, number, again = words
    value = _number(number, 3)
    if (word not in _TERMINAL_WORDS or kind not in (b"exit", b"signal") or value is None
            or again not in (b"exec", b"noexec")):
        return False, None
    if ((word == b"done") != monitor or (again == b"exec") != executed
            or (kind == b"signal" and not 1 <= value <= 64) or value > 255):
        return False, None
    return executed, (word.decode("ascii"), kind.decode("ascii"), value)


def _mark_before_exec(libc) -> None:
    """Give this process the name that a forked command keeps until its ``execve``."""
    libc.prctl(PR_SET_NAME, ctypes.c_char_p(BEFORE_EXEC_NAME), 0, 0, 0)
    name = ctypes.create_string_buffer(16)
    if libc.prctl(PR_GET_NAME, name, 0, 0, 0) != 0 or name.value != BEFORE_EXEC_NAME:
        raise OSError("cannot set the process name %s" % BEFORE_EXEC_NAME.decode("ascii"))


def _proc_name(proc_pid: int) -> str | None:
    try:
        with open("/proc/%d/comm" % proc_pid, encoding="utf-8", errors="surrogateescape") as handle:
            return handle.read().rstrip("\n")
    except OSError:
        return None


def _exec_seen(proc_pid: int) -> bool:
    """True when ``/proc`` shows that the process has been through ``execve``.

    Called only after end of file on the exec-status pipe. An exiting process drops its memory
    before it closes its descriptors, so an ``exe`` link that can still be read then belongs to
    a process whose pipe was closed by ``execve``. A process name other than
    ``BEFORE_EXEC_NAME`` was set by ``execve`` (or by the executed program); a zombie keeps it.
    """
    try:
        os.readlink("/proc/%d/exe" % proc_pid)
        return True
    except OSError:
        pass
    name = _proc_name(proc_pid)
    return name is not None and name != BEFORE_EXEC_NAME.decode("ascii")


def _confirm_exec(libc, exec_r: int, pid: int) -> bool:
    """Read the exec-status pipe to its end and confirm through ``/proc`` that ``execve`` ran.

    The command process wrote ``P<pid>\\n`` before ``execve`` (its id as ``/proc`` names it) and
    one more byte on any failure. End of file alone is not success: a fatal signal before
    ``execve`` closes the pipe as well. The process is never reaped here, so its id cannot be
    reused while it is looked at.
    """
    data = b""
    while len(data) <= 64:
        chunk = os.read(exec_r, 64)
        if not chunk:
            break
        data += chunk
    os.close(exec_r)
    proc_pid = _number(data[1:-1], 10) if data[:1] == b"P" and data.endswith(b"\n") else None
    if not proc_pid:
        return False  # a failure byte, nothing at all, or something else: not started
    # ``execve`` sets the name a little after it closes the pipe; a short poll (at most about
    # two seconds, 1 ms apart) covers that.
    for _ in range(2000):
        if _exec_seen(proc_pid):
            return True
        try:
            ended = os.waitid(os.P_PID, pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
        except ChildProcessError:
            return False
        if ended is not None:
            break
        libc.usleep(1000)
    try:
        os.waitid(os.P_PID, pid, os.WEXITED | os.WNOWAIT)  # it ends; the zombie keeps its name
    except ChildProcessError:
        return False
    return _exec_seen(proc_pid)


def _start_command(libc, command: list[str], prepare) -> tuple[int, bool]:
    """Fork ``command``; return its pid and whether its ``execve`` was confirmed.

    ``prepare`` runs in the command process just before ``execve``; any exception or failure
    there writes the failure byte and exits 127.
    """
    global _EXEC_FD
    _mark_before_exec(libc)
    exec_r, exec_w = os.pipe()  # non-inheritable: a successful execve closes it
    pid = os.fork()
    if pid == 0:
        _EXEC_FD = exec_w
        try:
            os.close(exec_r)
            os.write(exec_w, b"P" + os.readlink("/proc/self").encode("ascii") + b"\n")
            prepare()
            os.execvp(command[0], command)
        except OSError as exc:
            _fail("cannot run %s: %s" % (command[0], exc), 127)
        except BaseException as exc:  # nothing may end this child with the status 0
            _fail("cannot run %s: %r" % (command[0], exc), 127)
        os._exit(127)
    os.close(exec_w)
    return pid, _confirm_exec(libc, exec_r, pid)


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

        def prepare() -> None:
            os.close(report_w)
            signal.signal(signal.SIGINT, signal.SIG_DFL)
            # Own session and process group: ``kill(0, sig)`` and ``killpg`` of the command
            # reach the command and its children only, never the launcher or the init,
            # which stay in the group of the launcher.
            os.setsid()
            _install_filter(libc)

        pid, started = _start_command(libc, command, prepare)
        executed = "exec" if started else "noexec"
        os.write(report_w, (executed + "\n").encode("ascii"))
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
        os.write(report_w, ("%s %s %s\n" % ("escape" if alive else "ok", _describe(status), executed)).encode("ascii"))
    except BaseException:
        os._exit(1)  # no report: the launcher answers "ended without a report"
    os._exit(0)


def _relay(pipe_r: int, report_fd: int) -> tuple[str, str, int] | None:
    """Pass the frames of the init to ``REPORT_FD``; return the terminal frame or None.

    The start frame is passed on as soon as it is complete, so a run that times out keeps it.
    Nothing is passed on after the first byte that does not fit ``parse_report``.
    """
    data = b""
    sent = 0
    while len(data) <= REPORT_LIMIT:
        chunk = os.read(pipe_r, REPORT_LIMIT)
        if not chunk:
            break
        data += chunk
        if not sent and b"\n" in data:
            first = data[:data.index(b"\n") + 1]
            if first not in START_FRAMES:
                return None
            os.write(report_fd, first)
            sent = len(first)
    _executed, terminal = parse_report(data, monitor=False)
    if not sent or terminal is None:
        return None
    os.write(report_fd, data[sent:])
    return terminal


def main(argv: list[str]) -> None:
    if len(argv) >= 2 and argv[1] == "--exec-report":
        _main_exec_report(argv)
        return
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
    terminal = _relay(pipe_r, report_fd)
    os.waitpid(pid, 0)
    if terminal is None:
        _fail("the namespace init ended without a report")
    _word, kind, number = terminal
    if kind == "signal":
        _die_by(number)
    os._exit(number)


def _main_exec_report(argv: list[str]) -> None:
    """``--exec-report REPORT_FD -- COMMAND ...``: run the command and report its start and end."""
    if len(argv) < 5 or argv[3] != "--":
        _fail("usage: pidns_init.py --exec-report REPORT_FD -- COMMAND ...", 2)
    report_fd, command = int(argv[2]), argv[4:]
    libc = ctypes.CDLL(None, use_errno=True)
    # Not dumpable: the command, same user and same namespace, cannot open the report
    # descriptor of this monitor through /proc or trace it.
    if libc.prctl(PR_SET_DUMPABLE, 0, 0, 0, 0) != 0:
        _fail("cannot make the exec monitor undumpable: errno %d" % ctypes.get_errno())

    def prepare() -> None:
        os.close(report_fd)  # the command never holds the report descriptor
        for name in ("SIGPIPE", "SIGXFSZ"):  # Python ignores these; the command gets the default
            signal.signal(getattr(signal, name), signal.SIG_DFL)

    try:
        pid, started = _start_command(libc, command, prepare)
    except OSError as exc:
        _fail("cannot start %s: %s" % (command[0], exc))
    executed = "exec" if started else "noexec"
    _write_frame(report_fd, executed + "\n")
    while True:
        try:
            _done, st = os.waitpid(pid, 0)
            break
        except InterruptedError:
            continue
    _write_frame(report_fd, "done %s %s\n" % (_describe(st), executed))
    try:
        os.close(report_fd)
    except OSError:
        pass
    if os.WIFSIGNALED(st):
        _die_by(os.WTERMSIG(st))
    os._exit(os.WEXITSTATUS(st))


def _write_frame(fd: int, text: str) -> None:
    try:
        os.write(fd, text.encode("ascii"))
    except OSError:
        pass  # the engine stopped reading; it refuses a run without a terminal frame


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
