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
  before and after the run. A process that is new, belongs to the current user and
  is still alive afterwards is an escape only when it can be attributed to the run:
  (a) its parent chain, walked through the snapshot taken after the run, reaches a
  process that was in the job or in the run's process tree; or (b) its parent is a
  launcher used for remote process creation (the WMI provider host, the task host or
  the Task Scheduler's service host) and its command line names the run's working
  directory or another path given in ``attribution_paths``. The command line is read
  with ``NtQueryInformationProcess(ProcessCommandLineInformation)``. A process whose
  command line cannot be read is not attributed. An attributed process is killed with
  everything it started, and the call raises :class:`ContainError`. A process that is
  not attributed is never killed and never reported: it may belong to the user.
* Linux, same rule: only a child the engine adopted during the run counts, and it is
  killed only when it is attributed to the run (same session or process group as the
  command, or a working directory or command line that names the run's paths).

Remaining limit: a process started through a system service that does not name the
run's paths cannot be attributed to the run, and neither can one started under
another account. A process that a service starts after the run has ended is not
seen either.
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


def _extra_variants(text: str) -> set[str]:
    """Other spellings of an existing path (Windows short names); none elsewhere."""
    return set()


def _fold(text: str) -> str:
    return text.replace("/", "\\").lower() if sys.platform == "win32" else text


def _path_needles(paths: Sequence[Path | str]) -> tuple[str, ...]:
    """Normalised spellings of the run's paths, for matching command lines."""
    found: set[str] = set()
    for item in paths:
        text = str(item)
        variants = {text, os.path.abspath(text), os.path.realpath(text)}
        for variant in list(variants):
            variants |= _extra_variants(variant)
        for variant in variants:
            folded = _fold(variant).rstrip("\\/")
            if len(folded) >= 4:  # never match "c:" or "/"
                found.add(folded)
    return tuple(sorted(found))


_PATH_END = frozenset("\\/\"' \t;,)")


def _names_path(text: str, needles: tuple[str, ...]) -> bool:
    """True when ``text`` contains one of the paths as a whole path prefix."""
    hay = _fold(text)
    for needle in needles:
        start = 0
        while True:
            at = hay.find(needle, start)
            if at < 0:
                break
            end = at + len(needle)
            if end >= len(hay) or hay[end] in _PATH_END:
                return True
            start = at + 1
    return False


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
    attribution_paths: Sequence[Path | str] = (),
) -> subprocess.CompletedProcess | None:
    """Run ``cmd`` and kill everything it started before returning.

    Returns ``None`` on timeout, otherwise a ``CompletedProcess`` whose output is
    decoded as UTF-8 with ``errors="replace"``. Raises :class:`ContainError` when
    the container cannot be set up (the command is then not left running).

    ``stdin_bytes`` is written to a temporary file that becomes the child's stdin;
    ``None`` keeps stdin closed (DEVNULL). A ``str`` command is accepted only with
    ``command_string=True`` and only on Windows, where it goes to ``Popen``
    unchanged (``shell=False``).

    ``attribution_paths`` are extra paths (besides ``cwd``) that tie a process started
    through a system service to this run when its command line names one of them.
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
        watch = _start_watch([cwd, *attribution_paths])
        try:
            container = _start(popen_cmd, str(cwd), dict(env), out, err, stdin)
        except BaseException:
            watch.abandon()
            raise
        watch.bind(container)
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


def _stat_fields(pid: int) -> tuple[int, int] | None:
    """Return ``(process group, session)`` of ``pid`` from ``/proc``, or None."""
    try:
        with open(f"/proc/{pid}/stat", encoding="utf-8", errors="replace") as fh:
            rest = fh.read().rsplit(")", 1)[-1].split()
        return int(rest[2]), int(rest[3])
    except (OSError, IndexError, ValueError):
        return None


class _PosixWatch:
    """Find, kill and reap every descendant the engine adopted during the run.

    Only children of this engine that are new since the run began are candidates,
    and only those attributed to the run are killed: same process group or session
    as the command, or a working directory or command line that names the run's
    paths. Any other child of the engine is left alone.
    """

    def __init__(self, paths: Sequence[Path | str] = ()) -> None:
        _become_subreaper()
        self.needles = _path_needles(paths)
        self.root: int | None = None
        self.before = set(_children_of_self().items())

    def bind(self, container) -> None:
        self.root = container.proc.pid

    def abandon(self) -> None:
        """The command never started; nothing to watch."""

    def _attributed(self, pid: int) -> bool:
        fields = _stat_fields(pid)
        if fields is not None and self.root is not None and self.root in fields:
            return True
        try:
            if _names_path(os.readlink(f"/proc/{pid}/cwd"), self.needles):
                return True
        except OSError:
            pass
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as fh:
                line = fh.read().replace(b"\0", b" ").decode("utf-8", errors="replace")
        except OSError:
            return False
        return _names_path(line, self.needles)

    def finish(self, container) -> list[str]:
        deadline = time.monotonic() + JOB_KILL_WAIT_SECONDS
        claimed: dict[int, int] = {}
        survivors: dict[int, int] = {}
        while True:
            children = _children_of_self()
            for pid, start in children.items():
                if (pid, start) in self.before or pid == container.proc.pid:
                    continue
                if claimed.get(pid) == start or self._attributed(pid):
                    claimed[pid] = start
            fresh = {pid: start for pid, start in children.items() if claimed.get(pid) == start}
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

    _PROCESS_COMMAND_LINE_INFORMATION = 60
    _JOB_OBJECT_PID_LIST_CLASS = 3
    # STATUS_INFO_LENGTH_MISMATCH, STATUS_BUFFER_TOO_SMALL, STATUS_BUFFER_OVERFLOW
    _STATUS_RETRY = frozenset({0xC0000004, 0xC0000023, 0x80000005})

    class _UnicodeString(ctypes.Structure):
        _fields_ = [
            ("Length", ctypes.c_ushort),
            ("MaximumLength", ctypes.c_ushort),
            ("Buffer", ctypes.c_void_p),
        ]

    class _PidList(ctypes.Structure):
        _fields_ = [
            ("NumberOfAssignedProcesses", wintypes.DWORD),
            ("NumberOfProcessIdsInList", wintypes.DWORD),
            ("ProcessIdList", ctypes.c_size_t * 512),
        ]

    _ntdll.NtQueryInformationProcess.restype = ctypes.c_long
    _ntdll.NtQueryInformationProcess.argtypes = [
        wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.ULONG,
        ctypes.POINTER(wintypes.ULONG)]
    _k32.GetShortPathNameW.restype = wintypes.DWORD
    _k32.GetShortPathNameW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]

    def _extra_variants(text: str) -> set[str]:  # noqa: F811 - Windows override
        """The 8.3 short spelling of an existing path, which a command line may use."""
        buf = ctypes.create_unicode_buffer(32768)
        size = _k32.GetShortPathNameW(text, buf, 32768)
        return {buf.value} if 0 < size < 32768 else set()

    def _command_line(pid: int) -> str | None:
        """Read a process's command line with NtQueryInformationProcess.

        Uses ``ProcessCommandLineInformation`` (class 60, Windows 8.1 and later),
        which needs only ``PROCESS_QUERY_LIMITED_INFORMATION``. Returns None when
        the process cannot be opened or the line cannot be read.
        """
        handle = _k32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return None
        try:
            size = 2048
            for _ in range(4):
                buf = ctypes.create_string_buffer(size)
                needed = wintypes.ULONG(0)
                status = _ntdll.NtQueryInformationProcess(
                    handle, _PROCESS_COMMAND_LINE_INFORMATION, buf, size, ctypes.byref(needed))
                status &= 0xFFFFFFFF
                if status == 0:
                    text = _UnicodeString.from_buffer(buf)
                    if not text.Buffer or not text.Length:
                        return ""
                    return ctypes.wstring_at(text.Buffer, text.Length // 2)
                if status not in _STATUS_RETRY:
                    return None
                size = max(int(needed.value), size * 2)
            return None
        finally:
            _k32.CloseHandle(handle)

    def _job_pids(job) -> list[int]:
        """Process ids currently in the job (empty when the job is closed or too large)."""
        if not job:
            return []
        info = _PidList()
        if not _k32.QueryInformationJobObject(
            job, _JOB_OBJECT_PID_LIST_CLASS, ctypes.byref(info), ctypes.sizeof(info), None
        ):
            return []
        count = min(int(info.NumberOfProcessIdsInList), 512)
        return [int(info.ProcessIdList[i]) for i in range(count)]

    def _procs_now() -> dict[int, tuple[int, str]]:
        """Map pid to ``(parent pid, exe name)`` for every running process; opens no handles."""
        snap = _k32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
        if snap is None or snap == _INVALID_HANDLE:
            return {}
        procs: dict[int, tuple[int, str]] = {}
        try:
            entry = _ProcessEntry()
            entry.dwSize = ctypes.sizeof(entry)
            ok = _k32.Process32FirstW(snap, ctypes.byref(entry))
            while ok:
                procs[int(entry.th32ProcessID)] = (
                    int(entry.th32ParentProcessID), entry.szExeFile.lower())
                ok = _k32.Process32NextW(snap, ctypes.byref(entry))
        finally:
            _k32.CloseHandle(snap)
        return procs

    class _WindowsWatch:
        """Find processes the job cannot hold, and attribute each one to the run.

        A new process counts as an escape only when it can be attributed:

        (a) its parent chain, walked through the snapshot taken after the run,
            reaches a process that was in the job or in the run's process tree
            (recorded by a poll thread while the command runs); or
        (b) its parent is a launcher used for remote process creation (WMI provider
            host, task host, the Task Scheduler's service host) and its command
            line names the run's paths. A command line that cannot be read does
            not attribute.

        Anything else is ignored: it is never killed and never reported.
        """

        POLL_SECONDS = 0.02

        def __init__(self, paths: Sequence[Path | str] = ()) -> None:
            self.sid = _own_sid()
            self.schedule_pid = _schedule_service_pid()
            self.needles = _path_needles(paths)
            self.before = set(_snapshot())
            self._lock = threading.Lock()
            self.seen: dict[int, set[str]] = {}
            self.tree: dict[int, int] = {}  # pid -> creation time of the run's processes
            self.container = None
            self._note(_procs_now())
            self._stop = threading.Event()
            self._thread = threading.Thread(target=self._poll, daemon=True)
            self._thread.start()

        def bind(self, container) -> None:
            """Record the command's root process once it exists."""
            created = 0
            try:
                created = _creation_time(wintypes.HANDLE(int(container.proc._handle))) or 0  # noqa: SLF001
            except (OSError, ValueError, TypeError):
                pass
            with self._lock:
                self.container = container
                self.tree[container.proc.pid] = created

        def _note(self, procs: dict[int, tuple[int, str]]) -> None:
            with self._lock:
                for pid, (_ppid, name) in procs.items():
                    self.seen.setdefault(pid, set()).add(name)
                self._grow_tree(procs)

        def _grow_tree(self, procs: dict[int, tuple[int, str]]) -> None:
            """Add job members and descendants of the run's processes (lock held)."""
            me = os.getpid()
            in_job = set(_job_pids(self.container.job)) if self.container is not None else set()
            grew = True
            while grew:
                grew = False
                for pid, (ppid, _name) in procs.items():
                    if pid in self.tree or pid == me or not (ppid in self.tree or pid in in_job):
                        continue
                    handle = _k32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
                    if not handle:
                        continue
                    try:
                        created = _creation_time(handle)
                    finally:
                        _k32.CloseHandle(handle)
                    if created is None or (pid, created) in self.before:
                        continue
                    self.tree[pid] = created
                    grew = True

        def abandon(self) -> None:
            """The command never started: stop the poll thread."""
            self._stop.set()
            self._thread.join(timeout=2)

        def _poll(self) -> None:
            while not self._stop.wait(self.POLL_SECONDS):
                self._note(_procs_now())

        def _launcher_parent(self, ppid: int, live: dict[int, str]) -> bool:
            with self._lock:
                names = set(self.seen.get(ppid, ()))
            if ppid in live:
                names.add(live[ppid])
            return bool(names & _LAUNCHER_PARENTS) or (
                self.schedule_pid is not None and ppid == self.schedule_pid)

        def _suspects(self) -> dict[tuple[int, int], tuple[int, str, str | None]]:
            self._note(_procs_now())
            after = _snapshot()
            by_pid = {key[0]: key for key in after}
            live = {key[0]: info[1] for key, info in after.items()}
            me = os.getpid()
            with self._lock:
                tree = dict(self.tree)
            new = {
                key: info for key, info in after.items()
                if key not in self.before and info[2] == self.sid and key[0] != me
            }
            # (b) started by a remote-creation launcher and naming the run's paths.
            launched: dict[tuple[int, int], tuple[int, str, str | None]] = {}
            for key, info in new.items():
                if key[0] in tree or not self._launcher_parent(info[0], live):
                    continue
                line = _command_line(key[0])
                if line is not None and _names_path(line, self.needles):
                    launched[key] = info
            launched_pids = {key[0] for key in launched}

            def chain_attributed(parent: int) -> bool:
                """(a) walk the parents through the snapshot taken after the run."""
                visited: set[int] = set()
                while parent and parent not in visited:
                    visited.add(parent)
                    if parent in launched_pids:
                        return True
                    anc = by_pid.get(parent)
                    if parent in tree:
                        # Present now with another creation time: the pid was reused.
                        return anc is None or tree[parent] == 0 or anc[1] == tree[parent]
                    if anc is None or anc in self.before:
                        return False
                    parent = after[anc][0]
                return False

            flagged = dict(launched)
            for key, info in new.items():
                if key not in flagged and chain_attributed(info[0]):
                    flagged[key] = info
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


def _start_watch(paths: Sequence[Path | str] = ()):
    if sys.platform == "win32":
        return _WindowsWatch(paths)
    return _PosixWatch(paths)


def _start(cmd, cwd, env, out, err, stdin):
    if sys.platform == "win32":
        return _start_windows(cmd, cwd, env, out, err, stdin)
    return _start_posix(cmd, cwd, env, out, err, stdin)