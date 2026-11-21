"""Run one gate command so that nothing it starts can outlive the call.

Rabbit code runs inside the gate's ``pytest``. It can start a detached or
background child that keeps running after pytest exits and then touches git
after the headcount has looked. :func:`run_contained` closes that gap:

* Windows: the command runs inside a Job Object created with ``ctypes`` and
  ``JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE``. Breakaway is not allowed. The process
  is created suspended, assigned to the job, and only then resumed, so it cannot
  spawn anything first. The job is terminated and closed before the call returns.
* Linux: the command starts in a new session (its own process group) and the
  whole group is sent SIGKILL before the call returns. The engine is also a child
  subreaper (``prctl(PR_SET_CHILD_SUBREAPER)``), so a descendant that left the group
  with ``setsid`` or ``setpgid`` is adopted by the engine when its parent dies. After
  the run every adopted descendant is killed and reaped, and one that survives is a
  containment failure.
* Windows, second layer: a process snapshot (``CreateToolhelp32Snapshot``) is taken
  before and after the run. A process of the current user that was created during the
  run and is still alive afterwards, and whose parent is the WMI provider host, the
  service host of the Task Scheduler or the task host, was started outside the job.
  A poll thread records process names while the command runs, so a launcher that
  exits early is still known. Such a process is killed with everything it started,
  and the call raises :class:`ContainError`.

Remaining limit: a process started through a system service under another account
cannot be attributed to the run. A process that a service starts after the run has
ended is not seen either.

Every containment failure is also recorded in a ledger that the headcount reads
(:func:`take_escapes`).

Output goes to temporary files, not pipes. A child that inherited a pipe would
keep ``communicate()`` waiting until the child exits.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Mapping, Sequence
from pathlib import Path

__all__ = ["ContainError", "run_contained", "take_escapes"]

JOB_KILL_WAIT_SECONDS = 10.0


class ContainError(OSError):
    """The command could not be contained: it was not run, or something escaped the container."""


_ESCAPES: list[str] = []


def _record_escape(message: str) -> None:
    _ESCAPES.append(message)


def take_escapes() -> list[str]:
    """Return and clear the containment failures recorded since the last call."""
    taken = list(_ESCAPES)
    _ESCAPES.clear()
    return taken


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
        watch = _start_watch()
        try:
            container = _start(popen_cmd, str(cwd), dict(env), out, err, stdin)
        except BaseException:
            watch.abandon()
            raise
        timed_out = False
        try:
            try:
                container.proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                timed_out = True
        finally:
            container.kill()
        escaped = watch.finish(container)
        if escaped:
            message = "a process escaped the container: " + "; ".join(escaped)
            _record_escape(message)
            raise ContainError(message)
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


# ---------------------------------------------------------------- Linux watch

_PR_SET_CHILD_SUBREAPER = 36


def _become_subreaper() -> None:
    import ctypes

    try:
        libc = ctypes.CDLL(None, use_errno=True)
        rc = libc.prctl(_PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0)
        err = ctypes.get_errno()
    except (OSError, AttributeError) as exc:
        raise ContainError(f"cannot become a child subreaper: {exc}") from exc
    if rc != 0:
        raise ContainError(f"prctl(PR_SET_CHILD_SUBREAPER) failed: errno {err}")


def _children_of_self() -> dict[int, int]:
    """Map pid to start time for every process whose parent is this process."""
    me = os.getpid()
    found: dict[int, int] = {}
    try:
        names = os.listdir("/proc")
    except OSError:
        return found
    for name in names:
        if not name.isdigit():
            continue
        try:
            with open(f"/proc/{name}/stat", encoding="utf-8", errors="replace") as fh:
                raw = fh.read()
        except OSError:
            continue
        rest = raw.rsplit(")", 1)[-1].split()
        try:
            ppid, start = int(rest[1]), int(rest[19])
        except (IndexError, ValueError):
            continue
        if ppid == me:
            found[int(name)] = start
    return found


class _PosixWatch:
    """Find, kill and reap every descendant the engine adopted during the run."""

    def __init__(self) -> None:
        _become_subreaper()
        self.before = set(_children_of_self().items())

    def abandon(self) -> None:
        """The command never started; nothing to watch."""

    def finish(self, container) -> list[str]:
        deadline = time.monotonic() + JOB_KILL_WAIT_SECONDS
        survivors: dict[int, int] = {}
        while True:
            fresh = {
                pid: start for pid, start in _children_of_self().items()
                if (pid, start) not in self.before and pid != container.proc.pid
            }
            if not fresh:
                return []
            for pid in fresh:
                try:
                    os.kill(pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
                try:
                    os.waitpid(pid, os.WNOHANG)
                except ChildProcessError:
                    pass
            survivors = fresh
            if time.monotonic() >= deadline:
                break
            time.sleep(0.01)
        return [
            f"process {pid} was adopted by the engine and could not be killed"
            for pid in sorted(survivors)
        ]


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


    # ------------------------------------------------------------ process snapshot

    _TH32CS_SNAPPROCESS = 0x00000002
    _PROCESS_TERMINATE = 0x0001
    _PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    _TOKEN_QUERY = 0x0008
    _TOKEN_USER_CLASS = 1
    _INVALID_HANDLE = ctypes.c_void_p(-1).value

    class _ProcessEntry(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", ctypes.c_wchar * 260),
        ]

    _adv = ctypes.WinDLL("advapi32", use_last_error=True)
    _k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    _k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    _k32.Process32FirstW.restype = wintypes.BOOL
    _k32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_ProcessEntry)]
    _k32.Process32NextW.restype = wintypes.BOOL
    _k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_ProcessEntry)]
    _k32.OpenProcess.restype = wintypes.HANDLE
    _k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _k32.GetCurrentProcess.restype = wintypes.HANDLE
    _k32.GetCurrentProcess.argtypes = []
    _k32.GetProcessTimes.restype = wintypes.BOOL
    _k32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(ctypes.c_uint64)] * 4
    _k32.TerminateProcess.restype = wintypes.BOOL
    _k32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    _k32.WaitForSingleObject.restype = wintypes.DWORD
    _k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    _k32.LocalFree.restype = wintypes.HANDLE
    _k32.LocalFree.argtypes = [wintypes.HANDLE]
    _adv.OpenProcessToken.restype = wintypes.BOOL
    _adv.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    _adv.GetTokenInformation.restype = wintypes.BOOL
    _adv.GetTokenInformation.argtypes = [
        wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD)]
    _adv.ConvertSidToStringSidW.restype = wintypes.BOOL
    _adv.ConvertSidToStringSidW.argtypes = [wintypes.LPVOID, ctypes.POINTER(wintypes.LPWSTR)]

    # Parents that start a process outside the job: the WMI provider host and the
    # task host. The service host that runs the Schedule service is matched by pid
    # (see _schedule_service_pid), so other service hosts do not count.
    _LAUNCHER_PARENTS = frozenset({"wmiprvse.exe", "taskhostw.exe", "taskeng.exe"})

    class _ServiceStatusProcess(ctypes.Structure):
        _fields_ = [(name, wintypes.DWORD) for name in (
            "dwServiceType", "dwCurrentState", "dwControlsAccepted", "dwWin32ExitCode",
            "dwServiceSpecificExitCode", "dwCheckPoint", "dwWaitHint", "dwProcessId",
            "dwServiceFlags")]

    _adv.OpenSCManagerW.restype = wintypes.HANDLE
    _adv.OpenSCManagerW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD]
    _adv.OpenServiceW.restype = wintypes.HANDLE
    _adv.OpenServiceW.argtypes = [wintypes.HANDLE, wintypes.LPCWSTR, wintypes.DWORD]
    _adv.QueryServiceStatusEx.restype = wintypes.BOOL
    _adv.QueryServiceStatusEx.argtypes = [
        wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD)]
    _adv.CloseServiceHandle.restype = wintypes.BOOL
    _adv.CloseServiceHandle.argtypes = [wintypes.HANDLE]

    def _schedule_service_pid() -> int | None:
        """Return the pid of the service host running the Task Scheduler, if readable."""
        manager = _adv.OpenSCManagerW(None, None, 0x0001)  # SC_MANAGER_CONNECT
        if not manager:
            return None
        try:
            service = _adv.OpenServiceW(manager, "Schedule", 0x0004)  # SERVICE_QUERY_STATUS
            if not service:
                return None
            try:
                status = _ServiceStatusProcess()
                needed = wintypes.DWORD(0)
                if not _adv.QueryServiceStatusEx(
                    service, 0, ctypes.byref(status), ctypes.sizeof(status), ctypes.byref(needed)
                ):
                    return None
                return int(status.dwProcessId) or None
            finally:
                _adv.CloseServiceHandle(service)
        finally:
            _adv.CloseServiceHandle(manager)

    def _process_sid(handle) -> str | None:
        token = wintypes.HANDLE()
        if not _adv.OpenProcessToken(handle, _TOKEN_QUERY, ctypes.byref(token)):
            return None
        try:
            size = wintypes.DWORD(0)
            _adv.GetTokenInformation(token, _TOKEN_USER_CLASS, None, 0, ctypes.byref(size))
            if not size.value:
                return None
            buf = ctypes.create_string_buffer(size.value)
            if not _adv.GetTokenInformation(
                token, _TOKEN_USER_CLASS, buf, size, ctypes.byref(size)
            ):
                return None
            sid_ptr = ctypes.c_void_p.from_buffer(buf).value
            text = wintypes.LPWSTR()
            if not _adv.ConvertSidToStringSidW(sid_ptr, ctypes.byref(text)):
                return None
            try:
                return text.value
            finally:
                _k32.LocalFree(ctypes.cast(text, wintypes.HANDLE))
        finally:
            _k32.CloseHandle(token)

    def _creation_time(handle) -> int | None:
        created, exited, kernel, user = (ctypes.c_uint64() for _ in range(4))
        ok = _k32.GetProcessTimes(
            handle, ctypes.byref(created), ctypes.byref(exited),
            ctypes.byref(kernel), ctypes.byref(user))
        return int(created.value) if ok else None

    def _snapshot() -> dict[tuple[int, int], tuple[int, str, str | None]]:
        """Map ``(pid, creation time)`` to ``(parent pid, exe name, owner SID)``."""
        snap = _k32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
        if snap is None or snap == _INVALID_HANDLE:
            raise ContainError(f"CreateToolhelp32Snapshot failed: {ctypes.get_last_error()}")
        found: dict[tuple[int, int], tuple[int, str, str | None]] = {}
        try:
            entry = _ProcessEntry()
            entry.dwSize = ctypes.sizeof(entry)
            ok = _k32.Process32FirstW(snap, ctypes.byref(entry))
            while ok:
                pid = int(entry.th32ProcessID)
                handle = _k32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid) if pid else None
                if handle:
                    try:
                        created = _creation_time(handle)
                        sid = _process_sid(handle)
                    finally:
                        _k32.CloseHandle(handle)
                    if created is not None:
                        found[(pid, created)] = (
                            int(entry.th32ParentProcessID), entry.szExeFile.lower(), sid)
                ok = _k32.Process32NextW(snap, ctypes.byref(entry))
        finally:
            _k32.CloseHandle(snap)
        return found

    def _own_sid() -> str:
        sid = _process_sid(_k32.GetCurrentProcess())
        if not sid:
            raise ContainError("cannot read the current user's SID")
        return sid

    def _terminate(pid: int, created: int) -> None:
        """Kill ``pid`` only if it is still the process created at ``created`` (no pid reuse)."""
        access = _PROCESS_TERMINATE | _PROCESS_QUERY_LIMITED_INFORMATION | 0x00100000  # SYNCHRONIZE
        handle = _k32.OpenProcess(access, False, pid)
        if not handle:
            return
        try:
            if _creation_time(handle) != created:
                return
            _k32.TerminateProcess(handle, 1)
            _k32.WaitForSingleObject(handle, int(JOB_KILL_WAIT_SECONDS * 1000))
        finally:
            _k32.CloseHandle(handle)

    def _names_now() -> dict[int, str]:
        """Map pid to exe name for every running process; cheap, opens no handles."""
        snap = _k32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
        if snap is None or snap == _INVALID_HANDLE:
            return {}
        names: dict[int, str] = {}
        try:
            entry = _ProcessEntry()
            entry.dwSize = ctypes.sizeof(entry)
            ok = _k32.Process32FirstW(snap, ctypes.byref(entry))
            while ok:
                names[int(entry.th32ProcessID)] = entry.szExeFile.lower()
                ok = _k32.Process32NextW(snap, ctypes.byref(entry))
        finally:
            _k32.CloseHandle(snap)
        return names

    class _WindowsWatch:
        """Find processes the job cannot hold: ones a WMI or scheduler service started.

        A WMI provider host can exit before the run ends, so a background thread
        polls the process names while the command runs. That remembers what a
        short-lived parent was, which the final snapshot can no longer show.
        """

        POLL_SECONDS = 0.02

        def __init__(self) -> None:
            self.sid = _own_sid()
            self.schedule_pid = _schedule_service_pid()
            self.before = set(_snapshot())
            self.seen: dict[int, set[str]] = {}
            self._note(_names_now())
            self._stop = threading.Event()
            self._thread = threading.Thread(target=self._poll, daemon=True)
            self._thread.start()

        def _note(self, names: dict[int, str]) -> None:
            for pid, name in names.items():
                self.seen.setdefault(pid, set()).add(name)

        def abandon(self) -> None:
            """The command never started: stop the poll thread."""
            self._stop.set()
            self._thread.join(timeout=2)

        def _poll(self) -> None:
            while not self._stop.wait(self.POLL_SECONDS):
                self._note(_names_now())
        def _suspects(self) -> dict[tuple[int, int], tuple[int, str, str | None]]:
            self._note(_names_now())
            after = _snapshot()
            me = os.getpid()
            new = {
                key: info for key, info in after.items()
                if key not in self.before and info[2] == self.sid and key[0] != me
            }
            flagged = {}
            for key, info in new.items():
                names = self.seen.get(info[0], set())
                # Only a known launcher counts. A parent that was never seen is not
                # enough: short-lived shells elsewhere on the desktop look the same,
                # and killing them would harm the user's own work.
                if (names.intersection(_LAUNCHER_PARENTS)
                        or (self.schedule_pid is not None and info[0] == self.schedule_pid)):
                    flagged[key] = info
            # Everything those processes started is outside the job as well.
            grew = True
            while grew:
                grew = False
                pids = {key[0] for key in flagged}
                for key, info in new.items():
                    if key not in flagged and info[0] in pids:
                        flagged[key] = info
                        grew = True
            return flagged

        def finish(self, container) -> list[str]:
            try:
                suspects = self._suspects()
                if suspects:
                    time.sleep(0.5)  # let processes the job just killed finish dying
                    suspects = {k: v for k, v in self._suspects().items() if k in suspects}
            finally:
                self._stop.set()
                self._thread.join(timeout=2)
            problems = []
            for (pid, created), (ppid, name, _sid) in sorted(suspects.items()):
                _terminate(pid, created)
                problems.append(
                    f"process {pid} ({name}, parent {ppid}) started outside the job "
                    "while the command ran and was killed"
                )
            return problems

def _start_watch():
    if sys.platform == "win32":
        return _WindowsWatch()
    return _PosixWatch()


def _start(cmd, cwd, env, out, err, stdin):
    if sys.platform == "win32":
        return _start_windows(cmd, cwd, env, out, err, stdin)
    return _start_posix(cmd, cwd, env, out, err, stdin)