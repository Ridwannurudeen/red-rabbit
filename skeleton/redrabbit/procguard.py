"""Run one gate command so that nothing it starts can outlive the call.

Rabbit code runs inside the gate's ``pytest``. It can start a detached or
background child that keeps running after pytest exits and then touches git
after the headcount has looked. :func:`run_contained` closes that gap:

* Windows: the command runs inside a Job Object created with ``ctypes`` and
  ``JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE``. Breakaway is not allowed. The process
  is created suspended, assigned to the job, and only then resumed, so it cannot
  spawn anything first. The job is terminated and closed before the call returns.
* Linux: the command starts in a new session (its own process group) and the
  whole group is sent SIGKILL before the call returns. A child that calls
  ``setsid`` itself leaves the group and is not reached; that is a known limit.

Output goes to temporary files, not pipes. A child that inherited a pipe would
keep ``communicate()`` waiting until the child exits.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Mapping, Sequence
from pathlib import Path

__all__ = ["ContainError", "run_contained"]

JOB_KILL_WAIT_SECONDS = 10.0


class ContainError(OSError):
    """The command could not be placed in its container, so it was not run."""


def run_contained(
    cmd: Sequence[str] | str,
    cwd: Path | str,
    env: Mapping[str, str],
    timeout: float | None = None,
    stdin_bytes: bytes | None = None,
    command_string: bool = False,
) -> subprocess.CompletedProcess | None:
    """Run ``cmd`` and kill everything it started before returning.

    Returns ``None`` on timeout, otherwise a ``CompletedProcess`` whose output is
    decoded as UTF-8 with ``errors="replace"``. Raises :class:`ContainError` when
    the container cannot be set up (the command is then not left running).

    ``stdin_bytes`` is written to a temporary file that becomes the child's stdin;
    ``None`` keeps stdin closed (DEVNULL). A ``str`` command is accepted only with
    ``command_string=True`` and only on Windows, where it goes to ``Popen``
    unchanged (``shell=False``).
    """
    if isinstance(cmd, str):
        if not command_string:
            raise TypeError("a str command needs command_string=True")
        if sys.platform != "win32":
            raise TypeError("command_string=True is supported on Windows only")
        popen_cmd: object = cmd
    else:
        popen_cmd = list(cmd)
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err, \
            tempfile.TemporaryFile() as stdin_file:
        stdin = subprocess.DEVNULL
        if stdin_bytes is not None:
            stdin_file.write(stdin_bytes)
            stdin_file.flush()
            stdin_file.seek(0)
            stdin = stdin_file
        container = _start(popen_cmd, str(cwd), dict(env), out, err, stdin)
        timed_out = False
        try:
            try:
                container.proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                timed_out = True
        finally:
            container.kill()
        if timed_out:
            return None
        out.seek(0)
        err.seek(0)
        return subprocess.CompletedProcess(
            popen_cmd if isinstance(popen_cmd, list) else [popen_cmd],
            container.proc.returncode,
            out.read().decode("utf-8", errors="replace"),
            err.read().decode("utf-8", errors="replace"),
        )


class _PosixContainer:
    def __init__(self, proc: subprocess.Popen) -> None:
        self.proc = proc

    def kill(self) -> None:
        try:
            os.killpg(self.proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        self.proc.wait()


def _start_posix(cmd, cwd, env, out, err, stdin) -> _PosixContainer:
    proc = subprocess.Popen(
        cmd, cwd=cwd, env=env, shell=False, stdin=stdin,
        stdout=out, stderr=err, start_new_session=True,
    )
    return _PosixContainer(proc)


# ---------------------------------------------------------------- Windows

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
    _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS = 9
    _JOB_OBJECT_BASIC_ACCOUNTING_INFORMATION_CLASS = 1
    _CREATE_SUSPENDED = 0x00000004

    class _BasicLimit(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class _IoCounters(ctypes.Structure):
        _fields_ = [(name, ctypes.c_uint64) for name in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
            "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

    class _ExtendedLimit(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _BasicLimit),
            ("IoInfo", _IoCounters),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    class _BasicAccounting(ctypes.Structure):
        _fields_ = [
            ("TotalUserTime", ctypes.c_int64),
            ("TotalKernelTime", ctypes.c_int64),
            ("ThisPeriodTotalUserTime", ctypes.c_int64),
            ("ThisPeriodTotalKernelTime", ctypes.c_int64),
            ("TotalPageFaultCount", wintypes.DWORD),
            ("TotalProcesses", wintypes.DWORD),
            ("ActiveProcesses", wintypes.DWORD),
            ("TotalTerminatedProcesses", wintypes.DWORD),
        ]

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _ntdll = ctypes.WinDLL("ntdll")
    _k32.CreateJobObjectW.restype = wintypes.HANDLE
    _k32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
    _k32.SetInformationJobObject.restype = wintypes.BOOL
    _k32.SetInformationJobObject.argtypes = [
        wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
    _k32.QueryInformationJobObject.restype = wintypes.BOOL
    _k32.QueryInformationJobObject.argtypes = [
        wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD)]
    _k32.AssignProcessToJobObject.restype = wintypes.BOOL
    _k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    _k32.TerminateJobObject.restype = wintypes.BOOL
    _k32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    _k32.CloseHandle.restype = wintypes.BOOL
    _k32.CloseHandle.argtypes = [wintypes.HANDLE]
    _ntdll.NtResumeProcess.restype = ctypes.c_long
    _ntdll.NtResumeProcess.argtypes = [wintypes.HANDLE]

    class _WindowsContainer:
        def __init__(self, proc: subprocess.Popen, job) -> None:
            self.proc = proc
            self.job = job

        def _active(self) -> int:
            info = _BasicAccounting()
            ok = _k32.QueryInformationJobObject(
                self.job, _JOB_OBJECT_BASIC_ACCOUNTING_INFORMATION_CLASS,
                ctypes.byref(info), ctypes.sizeof(info), None)
            return int(info.ActiveProcesses) if ok else 0

        def kill(self) -> None:
            job = self.job
            if job is None:
                return
            try:
                _k32.TerminateJobObject(job, 1)
                deadline = time.monotonic() + JOB_KILL_WAIT_SECONDS
                while self._active() and time.monotonic() < deadline:
                    time.sleep(0.01)
            finally:
                self.job = None
                _k32.CloseHandle(job)  # KILL_ON_JOB_CLOSE is the backstop
            self.proc.wait()
    def _start_windows(cmd, cwd, env, out, err, stdin) -> _WindowsContainer:
        job = _k32.CreateJobObjectW(None, None)
        if not job:
            raise ContainError(f"CreateJobObject failed: {ctypes.get_last_error()}")
        try:
            limits = _ExtendedLimit()
            # Kill on close only. BREAKAWAY_OK and SILENT_BREAKAWAY_OK stay unset.
            limits.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if not _k32.SetInformationJobObject(
                job, _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS,
                ctypes.byref(limits), ctypes.sizeof(limits),
            ):
                raise ContainError(f"SetInformationJobObject failed: {ctypes.get_last_error()}")
            proc = subprocess.Popen(
                cmd, cwd=cwd, env=env, shell=False, stdin=stdin,
                stdout=out, stderr=err, creationflags=_CREATE_SUSPENDED,
            )
        except BaseException:
            _k32.CloseHandle(job)
            raise
        try:
            handle = wintypes.HANDLE(int(proc._handle))  # noqa: SLF001 - no public accessor
            if not _k32.AssignProcessToJobObject(job, handle):
                raise ContainError(f"AssignProcessToJobObject failed: {ctypes.get_last_error()}")
            status = _ntdll.NtResumeProcess(handle)
            if status != 0:
                raise ContainError(f"NtResumeProcess failed: {status:#x}")
        except BaseException:
            _k32.TerminateJobObject(job, 1)
            _k32.CloseHandle(job)
            proc.kill()
            proc.wait()
            raise
        return _WindowsContainer(proc, job)


def _start(cmd, cwd, env, out, err, stdin):
    if sys.platform == "win32":
        return _start_windows(cmd, cwd, env, out, err, stdin)
    return _start_posix(cmd, cwd, env, out, err, stdin)